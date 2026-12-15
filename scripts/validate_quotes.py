#!/usr/bin/env python3
"""Run the integrity checks on the curated trade-and-quote records and write the report.

    uv run python scripts/validate_quotes.py

Cash hours of every stock-exchange session in the quotes' date range. Prints counts and
the sessions that miss a line; never a price series.

Then the bars are compared with the records minute by minute, to see whether the bars cut
the minute where the exchange's clock does (`imom.data.minute_cut`; docs/DATA_QUALITY.md).
Writes `_validation.json` and `_minute_cut.json` beside the quotes.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import polars as pl

from imom.data import SealGuard, load_partitions, measure_minute_cut, validate_quotes
from imom.ledger import Ledger

REPO = Path(__file__).resolve().parents[1]
TICKS = {"NQ": 0.25}


def cut_lines(label: str, c: dict) -> list[str]:
    lead = c["lead_ms"]
    out = [
        f"    {label}: {c['n_minutes']:,} minutes compared; volume differs in {c['n_volume_differs']:,}",
        f"      pairs of neighbouring minutes, k contracts more in the records in the first and k fewer in the second: {c['n_pairs_later']:,}; "
        f"the reverse: {c['n_pairs_earlier']:,}; minutes in no pair: {c['n_unpaired']:,}",
        f"      pairs where the k contracts are exactly the first minute's last records: {c['n_pairs_exact']:,}",
    ]
    if lead["n"]:
        out.append(
            f"      those records are stamped before the minute's end by: median {lead['median']:.3f} ms, 90th {lead['p90']:.3f}, "
            f"99th {lead['p99']:.3f}, longest {lead['max']:.3f}; under 1 ms {lead['share_under_1_ms']:.1%}, under 5 ms {lead['share_under_5_ms']:.1%}"
        )
    out += [
        f"      last trade differs from the bar's close in {c['n_last_differs']:,} minutes: {c['n_last_differs_in_pairs']:,} in pairs, "
        f"{c['n_last_explained']:,} where the close is the last price before the moved records",
        f"      highest or lowest trade differs from the bar's in {c['n_range_differs']:,} minutes: {c['n_range_differs_in_pairs']:,} in pairs",
    ]
    return out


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
        cut = measure_minute_cut(root, guard=guard, data_root=REPO / "data", sessions=sessions, repo_root=REPO)
        print(f"  bars against records, minute by minute, {cut['n_sessions']} sessions (do the bars cut the minute where the exchange's clock does?)")
        for text in cut_lines("cash hours", cut["cash_hours"]) + cut_lines(f"with {cut['pad_minutes']} minutes either side", cut["padded"]):
            print(text)
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
