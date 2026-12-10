#!/usr/bin/env python3
"""One-off: bring the NQ one-minute bars already on disk under this repository's custody.

Source: ../futures-orderflow-trading/data/NQ/ohlcv1m/*.parquet, fetched on 2026-07-03 by that
folder's scripts/fetch_ohlcv_16y.py (GLBX.MDP3, ohlcv-1m, NQ.v.0 continuous, 2010-06-06 to
2026-06-24, a DataFrame saved as one Parquet file per UTC year).

The files are copied, never moved or changed. The copy gets a manifest with a SHA-256 per
file and an `adopt` row in the trial ledger.

    uv run python scripts/adopt_legacy_nq_bars.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from imom.data import FetchRequest, SealGuard, adopt_legacy, load_partitions
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
LEGACY = REPO.parent / "futures-orderflow-trading" / "data" / "NQ" / "ohlcv1m"
REQUEST = FetchRequest(
    dataset="GLBX.MDP3",
    schema="ohlcv-1m",
    symbols=("NQ.v.0",),
    stype_in="continuous",
    start=date(2010, 6, 6),
    end=date(2026, 6, 24),
)
ORIGIN = (
    "futures-orderflow-trading/data/NQ/ohlcv1m, written by that folder's scripts/fetch_ohlcv_16y.py "
    "(DataFrame saved as Parquet, one file per UTC year)"
)


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    files = sorted(LEGACY.glob("*.parquet"))
    manifest = adopt_legacy(
        REQUEST,
        files=files,
        origin=ORIGIN,
        vendor="databento",
        guard=guard,
        ledger=ledger,
        data_root=REPO / "data",
        repo_root=REPO,
    )
    size = sum(entry.bytes for entry in manifest.files)
    print(f"adopted {len(manifest.files)} files, {size / 1e6:.1f} MB")
    print(f"dataset   {manifest.dataset_id}")
    print(f"fetched   {manifest.fetched_at} (newest file modification time)")
    print(f"sealed    {manifest.sealed}, partitions {', '.join(manifest.partitions)}")
    print(f"manifest  {manifest.manifest_hash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
