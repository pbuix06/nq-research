#!/usr/bin/env python3
"""Rebuild the curated trade-and-quote table from the adopted legacy files.

    uv run python scripts/build_quotes.py

Writes data/curated/quotes_l1/NQ/<trade date>.parquet and a build report. Prints counts only.
"""

from __future__ import annotations

from pathlib import Path

from imom.data import build_quotes_l1

REPO = Path(__file__).resolve().parents[1]
DATASET = "GLBX.MDP3_tbbo_NQ.v.0_continuous_20250623_20260624"


def main() -> int:
    found = sorted((REPO / "data").glob(f"*/*/{DATASET}"))
    if len(found) != 1:
        print(f"expected one copy of {DATASET} under data/, found {len(found)}; run scripts/adopt_legacy_nq_quotes.py")
        return 1
    report = build_quotes_l1(found[0], REPO / "data" / "curated", root="NQ", repo_root=REPO)
    sides = report["rows_by_side"]
    print(f"quotes_l1 NQ: {report['rows']:,} records from {report['n_source_files']} source files")
    print(f"  trade dates  {report['n_trade_dates']}  ({report['first_trade_date']} to {report['last_trade_date']})")
    print(f"  first record {report['first_ts_event']}")
    print(f"  last record  {report['last_ts_event']}")
    print(f"  initiated by buyer {sides['B']:,}, seller {sides['S']:,}, not stated {sides['N']:,}")
    print(f"  missing values {report['null_values']}; empty source files {len(report['empty_source_files'])}")
    print(f"  source manifest {report['source_manifest_hash']}")
    print(f"  code commit {report['code_commit']} (uncommitted changes: {report['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
