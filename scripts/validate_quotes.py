#!/usr/bin/env python3
"""Run the integrity checks on the curated trade-and-quote records and write the report.

    uv run python scripts/validate_quotes.py

Cash hours of every stock-exchange session in the quotes' date range. Prints counts and
the sessions that miss a line; never a price series.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import polars as pl

from imom.data import SealGuard, load_partitions, validate_quotes
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
TICKS = {"NQ": 0.25}


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    for root, tick in TICKS.items():
        sessions = pl.read_parquet(REPO / "data" / "curated" / "sessions" / f"{root}.parquet")
        r = validate_quotes(root, tick=tick, guard=guard, data_root=REPO / "data", sessions=sessions, repo_root=REPO)
        t, s = r["totals"], r["shares"]
        early = sum(1 for x in r["sessions"] if x["is_early_close"])
        print(f"{root}: {r['n_sessions']} cash sessions checked, {r['first_session']} to {r['last_session']} "
              f"({early} early closes); {t['n_records']:,} records in cash hours")
        print(f"  sessions in range without a quote file: {r['sessions_without_quote_file'] or 'none'}")
        print(f"  bid at or below ask        {s['bid_below_or_at_ask']:.6%}   crossed {t['n_crossed']:,}, missing {t['n_missing_quote']:,}, locked {t['n_locked']:,}")
        print(f"  orders (same timestamp and side) {t['n_orders']:,}")
        print(f"    start within a tick of the quote {s['orders_starting_within_one_tick']:.6%}   further away {t['n_orders_far']:,}")
        print(f"    start exactly at the touch       {s['orders_starting_at_touch']:.4%}")
        print(f"  records at a worse price than the touch {t['n_beyond_touch']:,} ({1 - s['records_at_or_inside_touch']:.2%}): later fills of a sweep")
        print(f"    records within a tick of the quote {s['records_within_one_tick_of_quote']:.4%} (the spec's original line; see DECISIONS D-026)")
        print(f"  side stated                {s['side_stated']:.6%}   not stated {t['n_no_side']:,}")
        print(f"  prices off the tick grid   {t['n_off_tick']:,}")
        print(f"  buyer-initiated at the ask {s['buys_at_ask']:.4%}   seller-initiated at the bid {s['sells_at_bid']:.4%}")
        print(f"  volume, quotes over bars   {s['quote_volume_over_bar_volume']:.6f}   ({t['quote_volume']:,} against {t['bar_volume']:,} contracts)")
        print(f"  minutes: bars {t['n_minutes_bars']:,}, quotes {t['n_minutes_quotes']:,}; only in bars {t['n_minutes_only_in_bars']:,}, "
              f"only in quotes {t['n_minutes_only_in_quotes']:,}; volume differs {t['n_minutes_volume_differs']:,}, "
              f"high or low differs {t['n_minutes_range_differs']:,}")
        problems = r["sessions_with_problems"]
        print(f"  sessions missing a line: {len(problems)}  {dict(Counter(p for x in problems for p in x['problems']))}")
        for x in problems[:40]:
            print(f"    {x['session_date']}  {'; '.join(x['problems'])}")
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
