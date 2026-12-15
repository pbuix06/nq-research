#!/usr/bin/env python3
"""Measure the quoted spread and the cost of crossing it, per cash session and half-hour.

    uv run python scripts/build_cost_tables.py

Writes data/curated/cost_tables/NQ/spread_by_half_hour.parquet and a report, and prints
the summary across full sessions. A measurement of the market on the development window;
no trading rule is run and no payoff is computed.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl

from imom.costs import build_cost_table
from imom.data import SealGuard, load_partitions
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
TICKS = {"NQ": 0.25}


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    for root, tick in TICKS.items():
        sessions = pl.read_parquet(REPO / "data" / "curated" / "sessions" / f"{root}.parquet")
        r = build_cost_table(root, tick=tick, guard=guard, data_root=REPO / "data", sessions=sessions, repo_root=REPO)
        print(f"{root}: {r['n_sessions']} cash sessions, {r['first_session']} to {r['last_session']}; "
              f"summary over the {r['n_full_sessions']} full ones. One tick = {tick} points.")
        print("  Spread in ticks. 'at orders': the quote before each order. 'by second': one look per clock second.")
        print("  Median and 90th percentile are across sessions. 'paid': ticks from the midpoint, per contract traded.")
        print("  half-hour  sessions  orders   at orders       by second              1 tick  3+ ticks  sweeps   paid  size at")
        print("                       /session median   p90    median   p90    max    wide    wide                    touch")
        for b in r["summary_full_sessions"]:
            print(f"  {b['bucket']}     {b['n_sessions']:>6}  {b['orders_per_session']:>8,.0f}  "
                  f"{b['spread_ticks']:>5.2f}  {b['spread_ticks_p90']:>5.2f}   "
                  f"{b['spread_ticks_by_second']:>5.2f}  {b['spread_ticks_by_second_p90']:>5.2f}  {b['spread_ticks_by_second_max']:>5.2f}  "
                  f"{b['share_orders_spread_1tick']:>6.1%}  {b['share_orders_spread_3plus']:>6.1%}  "
                  f"{b['share_orders_through_touch']:>6.1%}  {b['paid_ticks_vw']:>5.2f}  {b['touch_size']:>5.1f}")
        p = r["pooled_full_sessions"]
        print(f"  all day, pooled over {p['n_orders']:,} orders: spread {p['spread_ticks_at_orders']:.3f} ticks at orders, "
              f"{p['spread_ticks_by_second']:.3f} by second; one tick wide {p['share_orders_spread_1tick']:.1%}, "
              f"three or more {p['share_orders_spread_3plus']:.1%}; sweeping orders {p['share_orders_through_touch']:.1%}")
        print(f"  table sha256 {r['file']['sha256']}")
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
