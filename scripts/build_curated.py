#!/usr/bin/env python3
"""Rebuild the curated one-minute bars from the adopted raw dataset.

    uv run python scripts/build_curated.py

Raw files are re-hashed against their manifest first. The output is structural only:
counts and dates, never a price.
"""

from __future__ import annotations

from pathlib import Path

from imom.data import build_bars_1m

REPO = Path(__file__).resolve().parents[1]
DATASETS = {"NQ": "GLBX.MDP3_ohlcv-1m_NQ.v.0_continuous_20100606_20260624"}


def main() -> int:
    for root, dataset_id in DATASETS.items():
        found = sorted((REPO / "data").glob(f"*/*/{dataset_id}"))
        if len(found) != 1:
            raise SystemExit(f"expected exactly one copy of {dataset_id} under data/, found {len(found)}")
        report = build_bars_1m(found[0], REPO / "data" / "curated", root=root, repo_root=REPO)
        print(f"{root}: {report['rows']:,} bars from {found[0].relative_to(REPO)}")
        print(f"  first bar {report['first_ts_open']}   last bar {report['last_ts_open']}")
        print(f"  trade dates {report['first_trade_date']} to {report['last_trade_date']}: {report['n_trade_dates']:,} days")
        print(f"  contracts {report['n_instruments']} ids in {report['n_contract_runs']} runs; "
              f"minutes with two contracts {report['n_minutes_with_two_contracts']}")
        print(f"  constants {report['constants']}")
        print(f"  code commit {report['code_commit']} (uncommitted changes: {report['code_dirty']})")
        print("  rows by year: " + ", ".join(f"{y} {n:,}" for y, n in report["rows_by_year"].items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
