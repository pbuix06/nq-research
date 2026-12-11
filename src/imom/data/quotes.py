"""Curated trade-and-quote records (`quotes_l1`), rebuilt from the adopted legacy files.

One row per trade, with the best bid and ask as they stood just before it. One Parquet
file per root and per trade date.

Columns
    ts_event    Datetime[ns, UTC]  exchange time of the trade
    trade_date  Date               exchange trade date by the clock, see `trade_date_expr`
    root        String             product root, e.g. "NQ"
    row         UInt32             position of the record in its legacy file
    price       Float64            trade price
    size        UInt32             contracts traded
    side        String             who initiated: "B" buyer, "S" seller, "N" not stated
    bid_px, ask_px  Float64        best bid and ask just before the trade
    bid_sz, ask_sz  UInt32         contracts shown at those prices

What the source is, and what it lacks
    The source is not the vendor's own file. The legacy code asked Databento for the
    `tbbo` schema of NQ.v.0 one UTC weekday at a time and saved a cut-down table. So:
    - No instrument id. Which contract a record belongs to is not in the data; it is
      checked against the one-minute bars by `imom.data.validate_quotes`.
    - No sequence number. Records that share a timestamp may not be in exchange order,
      so nothing here may depend on the order inside one timestamp. `row` keeps the
      order of the legacy file and makes (trade_date, ts_event, row) a unique key.
    - No receive time, action or flags.
    - Seller-initiated trades are marked "S" where the vendor writes "A".
    - No file for Sundays, so the first hours of each Monday trade date are missing.
      The cash session, 09:30 to 16:00 New York, is not affected.

Nothing is filled, dropped or adjusted. A value the legacy code stored as not-a-number
becomes a null. Building reads every record, sealed or not: custody work, as in
`imom.data.curate`. Analysis code reads through `imom.data.store.load_quotes`.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.ledger import git_state

from .curate import BUILD_NAME, CurateError, trade_date_expr
from .manifest import sha256_file, verify_manifest

LEGACY_TBBO_COLUMNS = ("price", "size", "side", "bid_px", "ask_px", "bid_sz", "ask_sz", "ts")
QUOTE_COLUMNS = (
    "ts_event", "trade_date", "root", "row", "price", "size", "side", "bid_px", "ask_px", "bid_sz", "ask_sz",
)
SIDES = ("B", "S", "N")
_COUNTS = ("size", "bid_sz", "ask_sz")
_PRICES = ("price", "bid_px", "ask_px")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def normalise_legacy_tbbo(raw: pl.DataFrame, *, root: str, utc_date: date | None = None) -> pl.DataFrame:
    """One legacy trade-and-quote file as `quotes_l1` rows. Every row is kept.

    Raises CurateError if the file is not what the legacy code wrote: other columns, a
    missing timestamp, size or side, a negative count, an unknown side, timestamps out
    of order, or (when `utc_date` is given) a timestamp on another UTC day.
    """
    if sorted(raw.columns) != sorted(LEGACY_TBBO_COLUMNS):
        raise CurateError(f"not a legacy trade-and-quote file: columns {raw.columns}")
    problems = raw.select(
        pl.col("ts").null_count().alias("missing timestamps"),
        pl.col("side").null_count().alias("missing sides"),
        pl.sum_horizontal(pl.col(c).null_count() for c in _COUNTS).alias("missing sizes"),
        pl.sum_horizontal((pl.col(c) < 0).sum() for c in _COUNTS).alias("negative sizes"),
        (~pl.col("side").is_in(SIDES)).sum().alias("unknown sides"),
    ).row(0, named=True)
    bad = {name: count for name, count in problems.items() if count}
    if bad:
        raise CurateError(f"legacy trade-and-quote file is damaged: {bad}")

    ts = pl.col("ts").cast(pl.Datetime("ns", "UTC"))
    out = raw.with_row_index("row").select(
        ts.alias("ts_event"),
        trade_date_expr(ts).alias("trade_date"),
        pl.lit(root).alias("root"),
        pl.col("row").cast(pl.UInt32),
        pl.col("price").cast(pl.Float64).fill_nan(None),
        pl.col("size").cast(pl.UInt32),
        pl.col("side").cast(pl.String),
        pl.col("bid_px").cast(pl.Float64).fill_nan(None),
        pl.col("ask_px").cast(pl.Float64).fill_nan(None),
        pl.col("bid_sz").cast(pl.UInt32),
        pl.col("ask_sz").cast(pl.UInt32),
    )
    if out.height == 0:
        return out
    if not out["ts_event"].is_sorted():
        raise CurateError("legacy trade-and-quote file is not in time order")
    if utc_date is not None:
        days = out.select(pl.col("ts_event").dt.date().min().alias("lo"), pl.col("ts_event").dt.date().max().alias("hi")).row(0)
        if days != (utc_date, utc_date):
            raise CurateError(f"file for {utc_date} holds timestamps from {days[0]} to {days[1]} (UTC)")
    return out


def build_quotes_l1(
    source: Path,
    out_root: Path,
    *,
    root: str,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Rebuild `quotes_l1` for one root from one adopted dataset folder. Returns the build report.

    Each source file must be named after its UTC day, `YYYY-MM-DD.parquet`. Records from
    18:00 New York onwards belong to the next trade date and are written to that date's
    file. Fails loudly if the source no longer matches its manifest or rows would be lost.
    """
    manifest = verify_manifest(source)
    names = sorted(entry.path for entry in manifest.files if entry.path.endswith(".parquet"))
    if not names:
        raise CurateError(f"{source}: no Parquet files in the dataset")
    folder = Path(out_root) / "quotes_l1" / root
    folder.mkdir(parents=True, exist_ok=True)

    files: dict[str, dict[str, Any]] = {}
    totals = {"rows": 0, **{f"side_{s}": 0 for s in SIDES}, **{f"null_{c}": 0 for c in _PRICES}}
    span: dict[str, datetime] = {}
    pending: dict[date, list[pl.DataFrame]] = {}
    rows_in = 0
    empty_sources: list[str] = []

    def flush(day: date) -> None:
        part = pl.concat(pending.pop(day))
        if not part["ts_event"].is_sorted():
            raise CurateError(f"trade date {day}: records are not in time order across source files")
        path = folder / f"{day.isoformat()}.parquet"
        part.write_parquet(path, compression="zstd")
        files[day.isoformat()] = {
            "path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path), "rows": part.height,
        }
        totals["rows"] += part.height
        for s in SIDES:
            totals[f"side_{s}"] += int((part["side"] == s).sum())
        for c in _PRICES:
            totals[f"null_{c}"] += part[c].null_count()
        first, last = part["ts_event"].min(), part["ts_event"].max()
        span["first"] = min(span.get("first", first), first)
        span["last"] = max(span.get("last", last), last)

    for name in names:
        try:
            utc_day = date.fromisoformat(Path(name).stem)
        except ValueError as exc:
            raise CurateError(f"{name}: a source file must be named after its UTC day") from exc
        frame = normalise_legacy_tbbo(pl.read_parquet(source / name), root=root, utc_date=utc_day)
        rows_in += frame.height
        if frame.height == 0:
            empty_sources.append(name)
            continue
        for part in frame.partition_by("trade_date", maintain_order=True):
            pending.setdefault(part["trade_date"][0], []).append(part)
        # A trade date ends at 18:00 New York, before its UTC day does: nothing can still arrive for it.
        for day in sorted(d for d in pending if d <= utc_day):
            flush(day)
    for day in sorted(pending):
        flush(day)

    if totals["rows"] != rows_in:
        raise CurateError(f"row count changed: {rows_in} source rows, {totals['rows']} curated rows")
    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "quotes_l1",
        "root": root,
        "source_dataset_id": manifest.dataset_id,
        "source_manifest_hash": manifest.manifest_hash,
        "source_format": "legacy cut-down tbbo: no instrument id, sequence, receive time, action or flags",
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "n_source_files": len(names),
        "empty_source_files": empty_sources,
        "rows": totals["rows"],
        "rows_by_side": {s: totals[f"side_{s}"] for s in SIDES},
        "null_values": {c: totals[f"null_{c}"] for c in _PRICES},
        "first_ts_event": span["first"].isoformat() if span else None,
        "last_ts_event": span["last"].isoformat() if span else None,
        "first_trade_date": min(files) if files else None,
        "last_trade_date": max(files) if files else None,
        "n_trade_dates": len(files),
        "files": dict(sorted(files.items())),
    }
    (folder / BUILD_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
