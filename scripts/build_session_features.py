#!/usr/bin/env python3
"""Build the session features for NQ on the development window.

    uv run python scripts/build_session_features.py

Before the pre-registration tag exists this builds the range unit only: a scale, in index
points. Session returns are refused until the tag is there. Prints counts and the size of
the range unit by year; never a return.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from imom.data import SealGuard, load_partitions
from imom.features import PREREGISTRATION_TAG, build_session_features
from imom.ledger import Ledger, tag_commit

REPO = Path(__file__).resolve().parents[1]
BUILDS = [("NQ", "nq_dev")]


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    tagged = tag_commit(REPO, PREREGISTRATION_TAG) is not None
    for root, partition in BUILDS:
        r = build_session_features(
            root, partition, guard=guard, data_root=REPO / "data",
            calendar_path=REPO / "configs" / "sessions_xnys.csv", repo_root=REPO, with_returns=tagged,
        )
        without = r["sessions_without_range_unit"]
        print(f"{root} {partition}: {r['n_sessions']:,} sessions, {r['first_session']} to {r['last_session']} "
              f"({r['n_early_closes']} early closes)")
        print(f"  counting towards the range unit: {r['n_counting_for_range']:,}; "
              f"full sessions that do not count: {r['full_sessions_not_counting'] or 'none'}")
        print(f"  no range unit yet for the first {len(without)} sessions ({without[0]} to {without[-1]}): "
              f"the {r['window']} sessions before them are outside this partition")
        for name, f in r["features"].items():
            print(f"  {name:<18} {f['rows']:>6,} rows, {f['first']} to {f['last']}")
        if not tagged:
            print(f"  session returns: not built, the tag {PREREGISTRATION_TAG} does not exist yet")
        table = pl.read_parquet(REPO / "data" / "curated" / "session_features" / root / r["file"]["path"])
        unit = table.filter(pl.col("feature") == "range_unit")
        late = unit.filter(pl.col("available_at") >= pl.col("session_date").cast(pl.Datetime("ns", "UTC")))
        print(f"  range units stamped on or after their own session date: {late.height} (must be 0)")
        by_year = unit.group_by(pl.col("session_date").dt.year().alias("year")).agg(
            pl.len().alias("n"), pl.col("value").min().alias("lo"), pl.col("value").median().alias("mid"), pl.col("value").max().alias("hi")
        ).sort("year")
        print("  range unit in index points, by year (lowest, median, highest):")
        for y in by_year.iter_rows(named=True):
            print(f"    {y['year']}  {y['n']:>4} sessions   {y['lo']:>7.2f}  {y['mid']:>7.2f}  {y['hi']:>7.2f}")
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
