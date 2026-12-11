"""The one door through which analysis code reads market data.

Every call states its purpose and passes the seal guard before a single file is opened.
Requests are in trade dates, the unit the partitions are declared in.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import polars as pl

from .curate import CurateError, read_build
from .manifest import sha256_file
from .seal import Purpose, SealGuard

STRUCTURE_COLUMNS = ("ts_open", "trade_date", "root", "instrument_id")


def load_bars(
    root: str,
    start: date,
    end: date,
    *,
    purpose: Purpose,
    guard: SealGuard,
    data_root: str | Path,
    hypothesis: str | None = None,
    verify: bool = True,
) -> pl.LazyFrame:
    """One-minute bars for `root` with trade dates from `start` to `end`, both included.

    Raises SealedDataError unless the guard allows this purpose on every date asked for.
    With `verify`, each file is re-hashed against the build report first, so a curated
    file that changed since it was built is refused.
    """
    if purpose == "integrity":
        raise ValueError("integrity checks run inside imom.data.validate and never hand out prices")
    guard.authorize(root=root, start=start, end=end, purpose=purpose, hypothesis=hypothesis)

    paths = _bar_files(root, start, end, data_root=data_root, verify=verify)
    return pl.scan_parquet(paths).filter(pl.col("trade_date").is_between(start, end, closed="both"))


def load_contract_bars(
    root: str,
    start: date,
    end: date,
    *,
    purpose: Purpose,
    guard: SealGuard,
    data_root: str | Path,
    hypothesis: str | None = None,
    verify: bool = True,
) -> pl.LazyFrame:
    """Like `load_bars`, for the per-contract table: every outright contract, with its symbol."""
    if purpose == "integrity":
        raise ValueError("integrity checks run inside imom.data.validate and never hand out prices")
    guard.authorize(root=root, start=start, end=end, purpose=purpose, hypothesis=hypothesis)
    paths = _bar_files(root, start, end, data_root=data_root, verify=verify, table="bars_1m_contracts")
    return pl.scan_parquet(paths).filter(pl.col("trade_date").is_between(start, end, closed="both"))


def load_bar_structure(
    root: str,
    start: date,
    end: date,
    *,
    guard: SealGuard,
    data_root: str | Path,
    verify: bool = True,
) -> pl.LazyFrame:
    """Timestamps and contract ids only: no price, no volume.

    This is what integrity checks and the sessions table are built from. It is allowed on
    sealed data because nothing in it can be turned into a return.
    """
    guard.authorize(root=root, start=start, end=end, purpose="integrity")
    paths = _bar_files(root, start, end, data_root=data_root, verify=verify)
    return (
        pl.scan_parquet(paths)
        .filter(pl.col("trade_date").is_between(start, end, closed="both"))
        .select(STRUCTURE_COLUMNS)
    )


def load_quotes(
    root: str,
    start: date,
    end: date,
    *,
    purpose: Purpose,
    guard: SealGuard,
    data_root: str | Path,
    hypothesis: str | None = None,
    verify: bool = True,
) -> pl.LazyFrame:
    """Trades with the best bid and ask before each, for trade dates `start` to `end`, both included.

    The table has one file per trade date, so a request never opens a file of a date it
    was not allowed to see. Same seal and same hash check as `load_bars`.
    """
    if purpose == "integrity":
        raise ValueError("integrity checks never hand out prices; quote checks run on open data with purpose 'dev'")
    guard.authorize(root=root, start=start, end=end, purpose=purpose, hypothesis=hypothesis)

    folder = Path(data_root) / "curated" / "quotes_l1" / root
    build = read_build(folder)
    wanted = [entry for day, entry in sorted(build["files"].items()) if start.isoformat() <= day <= end.isoformat()]
    if not wanted:
        raise CurateError(f"no curated {root} quotes between {start} and {end}")
    paths = [folder / entry["path"] for entry in wanted]
    if verify:
        for path, entry in zip(paths, wanted, strict=True):
            if not path.exists() or sha256_file(path) != entry["sha256"]:
                raise CurateError(f"{path} is missing or has changed since it was built; rebuild the table")
    return pl.scan_parquet(paths).filter(pl.col("trade_date").is_between(start, end, closed="both"))


def _bar_files(
    root: str, start: date, end: date, *, data_root: str | Path, verify: bool, table: str = "bars_1m"
) -> list[Path]:
    folder = Path(data_root) / "curated" / table / root
    build = read_build(folder)
    wanted = [build["files"][str(y)] for y in range(start.year, end.year + 1) if str(y) in build["files"]]
    if not wanted:
        raise CurateError(f"no curated {root} bars between {start} and {end}")
    paths = [folder / entry["path"] for entry in wanted]
    if verify:
        for path, entry in zip(paths, wanted, strict=True):
            if not path.exists() or sha256_file(path) != entry["sha256"]:
                raise CurateError(f"{path} is missing or has changed since it was built; rebuild the table")
    return paths
