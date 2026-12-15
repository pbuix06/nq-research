#!/usr/bin/env python3
"""One-off: bring the NQ trade-and-quote files already on disk under this repository's custody.

One dataset: Databento GLBX.MDP3 `tbbo` (every trade with the best bid and ask just before
it), NQ.v.0 (continuous, volume roll), 2025-06-23 to 2026-06-23, from
../futures-orderflow-trading/data/NQ/tbbo. One Parquet file per UTC weekday, 262 files,
about 1.1 GB.

These are not the vendor's files. The legacy code (futures-order-flow, src/ofts/data)
asked the vendor for one UTC day at a time and saved a cut-down table: eight columns,
the seller-initiated side renamed from "A" to "S", and the vendor's instrument id,
sequence number, receive time, action and flags dropped. What that costs is written down
in imom.data.quotes and DECISIONS D-026.

Files are copied, never moved or changed. The copy gets a manifest with a SHA-256 per
file and an `adopt` row in the trial ledger. A dataset already in custody is skipped.

    uv run python scripts/adopt_legacy_nq_quotes.py
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from imom.data import FetchRequest, RawDataExistsError, SealGuard, adopt_legacy, load_partitions
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
LEGACY = REPO.parent
QUOTES_DIR = LEGACY / "futures-orderflow-trading" / "data" / "NQ" / "tbbo"

REQUEST = FetchRequest("GLBX.MDP3", "tbbo", ("NQ.v.0",), "continuous", date(2025, 6, 23), date(2026, 6, 24))
ORIGIN = (
    "futures-orderflow-trading/data/NQ/tbbo (a byte-identical copy is in futures-order-flow/data/NQ/tbbo), "
    "written by futures-order-flow src/ofts/data/loaders.py fetch_to_cache: one vendor request per UTC weekday, "
    "then databento_client._normalize, which keeps price, size, side, bid_px, ask_px, bid_sz, ask_sz and ts "
    "(the vendor's ts_event), renames side A to S, and drops instrument_id, sequence, ts_recv, action and flags"
)


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    files = sorted(QUOTES_DIR.glob("*.parquet"))
    try:
        manifest = adopt_legacy(
            REQUEST, files=files, origin=ORIGIN, vendor="databento",
            guard=guard, ledger=ledger, data_root=REPO / "data", repo_root=REPO,
        )
    except RawDataExistsError:
        print(f"already in custody: {REQUEST.dataset_id}")
        return 0
    size = sum(entry.bytes for entry in manifest.files)
    print(f"adopted {len(manifest.files)} files, {size / 1e6:.1f} MB: {manifest.dataset_id}")
    print(f"  fetched  {manifest.fetched_at} (newest file modification time)")
    print(f"  sealed   {manifest.sealed}, partitions {', '.join(manifest.partitions)}")
    print(f"  manifest {manifest.manifest_hash}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
