"""Curated one-minute bars: one tidy table, rebuilt from immutable raw files by one function.

Table `bars_1m`, one Parquet file per root and per year of trade date:

    ts_open        Datetime[ns, UTC]  start of the one-minute bar (the vendor's ts_event;
                                      that convention is checked against quotes in experiment 3)
    trade_date     Date               exchange trade date by the clock, see `trade_date_expr`
    root           String             product root, e.g. "NQ"
    instrument_id  UInt32             the contract the bar belongs to
    open, high, low, close  Float64   unadjusted prices of that contract
    volume         UInt64             contracts traded in the minute

Bars exist only for minutes with at least one trade. Nothing is filled, dropped or
adjusted here. Anything suspicious is reported by the validation suite, never fixed.

Building the table reads every raw bar, sealed or not. That is custody work: it changes
the layout of the data and computes no statistic from prices. Analysis code never calls
this module; it goes through `imom.data.store.load_bars`, which enforces the seal.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.ledger import git_state

from .manifest import sha256_file, verify_manifest

BARS_COLUMNS = ("ts_open", "trade_date", "root", "instrument_id", "open", "high", "low", "close", "volume")
BUILD_NAME = "_build.json"
_NEW_YORK = "America/New_York"
_RAW_COLUMNS = ("ts_event", "instrument_id", "open", "high", "low", "close", "volume", "symbol", "rtype", "publisher_id")
_CONSTANTS = ("symbol", "rtype", "publisher_id")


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
    bars = raw.select(
        ts.alias("ts_open"),
        trade_date_expr(ts).alias("trade_date"),
        pl.lit(root).alias("root"),
        pl.col("instrument_id").cast(pl.UInt32),
        pl.col("open").cast(pl.Float64),
        pl.col("high").cast(pl.Float64),
        pl.col("low").cast(pl.Float64),
        pl.col("close").cast(pl.Float64),
        pl.col("volume").cast(pl.UInt64),
    )
    return bars, constants


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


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

    folder = Path(out_root) / "bars_1m" / root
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
    changes = (pl.col("instrument_id") != pl.col("instrument_id").shift(1)).fill_null(True)
    report: dict[str, Any] = {
        "table": "bars_1m",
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
        "n_contract_runs": bars.select(changes.sum()).item(),
        "n_minutes_with_two_contracts": bars.height - bars["ts_open"].n_unique(),
        "constants": {name: [str(v) for v in sorted(values)] for name, values in constants.items()},
        "files": files,
    }
    (folder / BUILD_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def read_build(folder: Path) -> dict[str, Any]:
    path = Path(folder) / BUILD_NAME
    if not path.exists():
        raise CurateError(f"{folder}: no curated table here; run scripts/build_curated.py")
    return json.loads(path.read_text(encoding="utf-8"))
