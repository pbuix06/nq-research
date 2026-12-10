#!/usr/bin/env python3
"""One-off: bring the NQ one-minute bars already on disk under this repository's custody.

Two datasets, both Databento GLBX.MDP3 `ohlcv-1m`:

1. NQ.v.0 (continuous, volume roll), 2010-06-06 to 2026-06-24, from
   ../futures-orderflow-trading/data/NQ/ohlcv1m (one Parquet file per UTC year).
2. NQ.FUT (every contract and spread), 2022-01-01 to 2026-06-17, from
   ../order-flow/data/raw/databento/glbx_mdp3/NQ/ohlcv_1m/2022-01-01_2026-06-17
   (the vendor's batch download: one compressed CSV plus its side files).

Files are copied, never moved or changed. Each copy gets a manifest with a SHA-256 per
file and an `adopt` row in the trial ledger. A dataset already in custody is skipped.

    uv run python scripts/adopt_legacy_nq_bars.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from imom.data import FetchRequest, RawDataExistsError, SealGuard, adopt_legacy, load_partitions
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
LEGACY = REPO.parent
CONTINUOUS_DIR = LEGACY / "futures-orderflow-trading" / "data" / "NQ" / "ohlcv1m"
CONTRACTS_DIR = LEGACY / "order-flow" / "data" / "raw" / "databento" / "glbx_mdp3" / "NQ" / "ohlcv_1m" / "2022-01-01_2026-06-17"

ADOPTIONS = [
    {
        "request": FetchRequest("GLBX.MDP3", "ohlcv-1m", ("NQ.v.0",), "continuous", date(2010, 6, 6), date(2026, 6, 24)),
        "files": sorted(CONTINUOUS_DIR.glob("*.parquet")),
        "origin": (
            "futures-orderflow-trading/data/NQ/ohlcv1m, written by that folder's scripts/fetch_ohlcv_16y.py "
            "(DataFrame saved as Parquet, one file per UTC year)"
        ),
    },
    {
        "request": FetchRequest("GLBX.MDP3", "ohlcv-1m", ("NQ.FUT",), "parent", date(2022, 1, 1), date(2026, 6, 17)),
        # The uncompressed CSV next to these is the same data and is not copied.
        "files": [
            CONTRACTS_DIR / "glbx-mdp3-20220101-20260616.ohlcv-1m.csv.zst",
            CONTRACTS_DIR / "condition.json",
            CONTRACTS_DIR / "metadata.json",
            CONTRACTS_DIR / "manifest.json",
        ],
        "origin": (
            "order-flow/data/raw/databento/glbx_mdp3/NQ/ohlcv_1m/2022-01-01_2026-06-17, "
            "Databento batch job GLBX-20260617-K9LKE4N4KN (CSV, zstd), with the vendor's side files"
        ),
    },
]


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    for item in ADOPTIONS:
        request = item["request"]
        try:
            manifest = adopt_legacy(
                request, files=item["files"], origin=item["origin"], vendor="databento",
                guard=guard, ledger=ledger, data_root=REPO / "data", repo_root=REPO,
            )
        except RawDataExistsError:
            print(f"already in custody: {request.dataset_id}")
            continue
        size = sum(entry.bytes for entry in manifest.files)
        print(f"adopted {len(manifest.files)} files, {size / 1e6:.1f} MB: {manifest.dataset_id}")
        print(f"  fetched  {manifest.fetched_at} (newest file modification time)")
        print(f"  sealed   {manifest.sealed}, partitions {', '.join(manifest.partitions)}")
        print(f"  manifest {manifest.manifest_hash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
