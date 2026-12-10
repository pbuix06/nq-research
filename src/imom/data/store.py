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

    folder = Path(data_root) / "curated" / "bars_1m" / root
    build = read_build(folder)
    wanted = [build["files"][str(y)] for y in range(start.year, end.year + 1) if str(y) in build["files"]]
    if not wanted:
        raise CurateError(f"no curated {root} bars between {start} and {end}")
    paths = [folder / entry["path"] for entry in wanted]
    if verify:
        for path, entry in zip(paths, wanted, strict=True):
            if not path.exists() or sha256_file(path) != entry["sha256"]:
                raise CurateError(f"{path} is missing or has changed since it was built; rebuild the table")
    return pl.scan_parquet(paths).filter(pl.col("trade_date").is_between(start, end, closed="both"))
