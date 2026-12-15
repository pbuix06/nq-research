"""Curated one-minute bars: tidy tables, rebuilt from immutable raw files by one function each.

Two tables, one Parquet file per root and per year of trade date:

`bars_1m`            the vendor's continuous front-contract series (one contract per minute)
`bars_1m_contracts`  every outright contract side by side, with its exchange symbol

Columns
    ts_open        Datetime[ns, UTC]  start of the one-minute bar (the vendor's ts_event;
                                      that convention is checked against quotes in experiment 3)
    trade_date     Date               exchange trade date by the clock, see `trade_date_expr`
    root           String             product root, e.g. "NQ"
    instrument_id  UInt32             the contract the bar belongs to
    open, high, low, close  Float64   unadjusted prices of that contract
    volume         UInt64             contracts traded in the minute
    symbol         String             exchange symbol such as NQH6 (`bars_1m_contracts` only)

Bars exist only for minutes with at least one trade. Nothing is filled, dropped or
adjusted here. Anything suspicious is reported by the validation suite, never fixed.
Calendar-spread instruments in a raw file are a different product; they are left out of
`bars_1m_contracts` and counted in its build report.

Building a table reads every raw bar, sealed or not. That is custody work: it changes
the layout of the data and computes no statistic from prices. Analysis code never calls
this module; it goes through `imom.data.store`, which enforces the seal.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.ledger import git_state

from .manifest import Manifest, sha256_file, verify_manifest

BARS_COLUMNS = ("ts_open", "trade_date", "root", "instrument_id", "open", "high", "low", "close", "volume")
CONTRACT_BARS_COLUMNS = (*BARS_COLUMNS, "symbol")
BUILD_NAME = "_build.json"
_NEW_YORK = "America/New_York"
_RAW_COLUMNS = ("ts_event", "instrument_id", "open", "high", "low", "close", "volume", "symbol", "rtype", "publisher_id")
_CONSTANTS = ("symbol", "rtype", "publisher_id")
_MONTH_CODES = "FGHJKMNQUVXZ"
_CSV_STAMP = "%Y-%m-%dT%H:%M:%S%.fZ"


class CurateError(Exception):
    """The raw data cannot be turned into a clean table, or a curated file has changed."""


def trade_date_expr(ts: pl.Expr) -> pl.Expr:
    """Exchange trade date from the clock.

    CME Globex opens at 18:00 New York for the next day's trade date, so a bar stamped
    18:00 or later local time belongs to the following calendar day (Sunday evening is
    Monday's session). On holidays one trade date can span two calendar days; the
    sessions table handles that later. On ordinary days this rule is exact.
    """
    local = ts.dt.convert_time_zone(_NEW_YORK)
    return pl.when(local.dt.hour() >= 18).then(local.dt.date().dt.offset_by("1d")).otherwise(local.dt.date())


def _bar_columns(ts: pl.Expr, root: str) -> list[pl.Expr]:
    return [
        ts.alias("ts_open"),
        trade_date_expr(ts).alias("trade_date"),
        pl.lit(root).alias("root"),
        pl.col("instrument_id").cast(pl.UInt32),
        pl.col("open").cast(pl.Float64),
        pl.col("high").cast(pl.Float64),
        pl.col("low").cast(pl.Float64),
        pl.col("close").cast(pl.Float64),
        pl.col("volume").cast(pl.UInt64),
    ]


def normalise_databento_ohlcv(raw: pl.DataFrame, *, root: str) -> tuple[pl.DataFrame, dict[str, list[Any]]]:
    """Turn a Databento OHLCV frame, as the legacy fetch script saved it, into `bars_1m` columns.

    Also returns the distinct values of the columns that must be constant in a clean
    file (symbol, record type, publisher), for the caller to check.
    """
    missing = [name for name in _RAW_COLUMNS if name not in raw.columns]
    if missing:
        raise CurateError(f"raw file lacks columns {missing}")
    stamp = raw.schema["ts_event"]
    if not isinstance(stamp, pl.Datetime) or stamp.time_zone != "UTC":
        raise CurateError(f"ts_event must be a UTC timestamp, found {stamp}")
    constants = {name: raw[name].unique().sort().to_list() for name in _CONSTANTS}
    ts = pl.col("ts_event").cast(pl.Datetime("ns", "UTC"))
    return raw.select(_bar_columns(ts, root)), constants


def normalise_databento_csv(raw: pl.DataFrame, *, root: str) -> tuple[pl.DataFrame, dict[str, list[Any]], dict[str, int]]:
    """Turn a Databento batch CSV of a parent symbol (all columns read as text) into
    `bars_1m_contracts` columns.

    Keeps outright contracts (ROOT + month code + year digit, e.g. NQH6). Calendar spreads
    (symbols with a hyphen) are left out and counted. Any other symbol is an error.
    Returns the bars, the constant columns' values, and the counts of what was left out.
    """
    missing = [name for name in _RAW_COLUMNS if name not in raw.columns]
    if missing:
        raise CurateError(f"raw file lacks columns {missing}")
    is_outright = pl.col("symbol").str.contains(f"^{root}[{_MONTH_CODES}][0-9]$")
    is_spread = pl.col("symbol").str.contains("-", literal=True)
    unknown = raw.filter(~is_outright & ~is_spread)["symbol"].unique().sort().to_list()
    if unknown:
        raise CurateError(f"symbols that are neither {root} outrights nor spreads: {unknown[:10]}")
    spreads = raw.filter(is_spread)
    left_out = {"spread_rows": spreads.height, "spread_symbols": spreads["symbol"].n_unique()}
    outrights = raw.filter(is_outright)
    constants = {name: outrights[name].unique().sort().to_list() for name in ("rtype", "publisher_id")}
    ts = pl.col("ts_event").str.to_datetime(_CSV_STAMP, time_unit="ns", time_zone="UTC")
    return outrights.select(*_bar_columns(ts, root), pl.col("symbol")), constants, left_out


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _basic_checks(bars: pl.DataFrame, rows_in: int, constants: dict[str, set[Any]]) -> None:
    """Fail loudly if rows were lost, a value is missing, a key repeats or a constant varies."""
    if bars.height != rows_in:
        raise CurateError(f"row count changed: {rows_in} raw rows, {bars.height} curated rows")
    nulls = sum(bars.null_count().row(0))
    if nulls:
        raise CurateError(f"{nulls} missing values in the raw bars")
    duplicate_keys = bars.select(pl.struct("instrument_id", "ts_open").is_duplicated().sum()).item()
    if duplicate_keys:
        raise CurateError(f"{duplicate_keys} rows share an (instrument_id, ts_open) key")
    varying = {name: sorted(map(str, values)) for name, values in constants.items() if len(values) != 1}
    if varying:
        raise CurateError(f"columns expected to be constant are not: {varying}")


def _write_table(
    bars: pl.DataFrame,
    *,
    folder: Path,
    table: str,
    root: str,
    manifest: Manifest,
    repo_root: str | Path | None,
    clock: Callable[[], datetime],
    extra: dict[str, Any],
) -> dict[str, Any]:
    """Write one Parquet file per year of trade date, then the build report."""
    folder.mkdir(parents=True, exist_ok=True)
    year = pl.col("trade_date").dt.year()
    files: dict[str, dict[str, Any]] = {}
    rows_by_year: dict[str, int] = {}
    for y in bars.select(year.unique().sort()).to_series().to_list():
        part = bars.filter(year == y)
        path = folder / f"{y}.parquet"
        part.write_parquet(path, compression="zstd")
        files[str(y)] = {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)}
        rows_by_year[str(y)] = part.height

    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": table,
        "root": root,
        "source_dataset_id": manifest.dataset_id,
        "source_manifest_hash": manifest.manifest_hash,
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "rows": bars.height,
        "rows_by_year": rows_by_year,
        "first_ts_open": bars["ts_open"].min().isoformat(),
        "last_ts_open": bars["ts_open"].max().isoformat(),
        "first_trade_date": bars["trade_date"].min().isoformat(),
        "last_trade_date": bars["trade_date"].max().isoformat(),
        "n_trade_dates": bars["trade_date"].n_unique(),
        "n_instruments": bars["instrument_id"].n_unique(),
        **extra,
        "files": files,
    }
    (folder / BUILD_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def build_bars_1m(
    source: Path,
    out_root: Path,
    *,
    root: str,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Rebuild `bars_1m` for one root from one raw dataset folder. Returns the build report.

    Fails loudly, and writes nothing, if the raw files no longer match their manifest,
    if rows would be lost or duplicated, or if a value is missing.
    """
    manifest = verify_manifest(source)
    frames: list[pl.DataFrame] = []
    constants: dict[str, set[Any]] = {name: set() for name in _CONSTANTS}
    for entry in manifest.files:
        if not entry.path.endswith(".parquet"):
            continue
        bars, found = normalise_databento_ohlcv(pl.read_parquet(source / entry.path), root=root)
        frames.append(bars)
        for name, values in found.items():
            constants[name].update(values)
    if not frames:
        raise CurateError(f"{source}: no Parquet files in the dataset")

    rows_in = sum(frame.height for frame in frames)
    bars = pl.concat(frames).sort("ts_open", "instrument_id")
    _basic_checks(bars, rows_in, constants)

    changes = (pl.col("instrument_id") != pl.col("instrument_id").shift(1)).fill_null(True)
    extra = {
        "n_contract_runs": bars.select(changes.sum()).item(),
        "n_minutes_with_two_contracts": bars.height - bars["ts_open"].n_unique(),
        "constants": {name: [str(v) for v in sorted(values)] for name, values in constants.items()},
    }
    return _write_table(
        bars,
        folder=Path(out_root) / "bars_1m" / root,
        table="bars_1m",
        root=root,
        manifest=manifest,
        repo_root=repo_root,
        clock=clock,
        extra=extra,
    )


def build_contract_bars(
    source: Path,
    out_root: Path,
    *,
    root: str,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Rebuild `bars_1m_contracts` for one root from a raw per-contract CSV dataset.

    Same guarantees as `build_bars_1m`, plus: every instrument id maps to exactly one
    symbol and back.
    """
    manifest = verify_manifest(source)
    frames: list[pl.DataFrame] = []
    constants: dict[str, set[Any]] = {"rtype": set(), "publisher_id": set()}
    left_out = {"spread_rows": 0, "spread_symbols": 0}
    for entry in manifest.files:
        if not entry.path.endswith((".csv", ".csv.zst")):
            continue
        bars, found, dropped = normalise_databento_csv(pl.read_csv(source / entry.path, infer_schema=False), root=root)
        frames.append(bars)
        for name, values in found.items():
            constants[name].update(values)
        for name, count in dropped.items():
            left_out[name] += count
    if not frames:
        raise CurateError(f"{source}: no CSV files in the dataset")

    rows_in = sum(frame.height for frame in frames)
    bars = pl.concat(frames).sort("ts_open", "instrument_id")
    _basic_checks(bars, rows_in, constants)
    pairs = bars.select("instrument_id", "symbol").unique()
    if pairs["instrument_id"].n_unique() != pairs.height or pairs["symbol"].n_unique() != pairs.height:
        raise CurateError("an instrument id maps to several symbols, or a symbol to several ids")

    contracts = (
        bars.group_by("symbol", "instrument_id")
        .agg(pl.col("trade_date").min().alias("first"), pl.col("trade_date").max().alias("last"), pl.len().alias("bars"))
        .sort("first", "symbol")
    )
    extra = {
        "constants": {name: [str(v) for v in sorted(values)] for name, values in constants.items()},
        "left_out": left_out,
        "contracts": [
            {"symbol": r["symbol"], "instrument_id": r["instrument_id"], "first_trade_date": r["first"].isoformat(),
             "last_trade_date": r["last"].isoformat(), "bars": r["bars"]}
            for r in contracts.iter_rows(named=True)
        ],
    }
    return _write_table(
        bars,
        folder=Path(out_root) / "bars_1m_contracts" / root,
        table="bars_1m_contracts",
        root=root,
        manifest=manifest,
        repo_root=repo_root,
        clock=clock,
        extra=extra,
    )


def read_build(folder: Path) -> dict[str, Any]:
    path = Path(folder) / BUILD_NAME
    if not path.exists():
        raise CurateError(f"{folder}: no curated table here; run scripts/build_curated.py")
    return json.loads(path.read_text(encoding="utf-8"))
