#!/usr/bin/env python3
"""Run the integrity checks on the curated bars and write the validation report.

    uv run python scripts/validate_bars.py

Prints counts, and for the spike screen the times of flagged bars. Never a return series.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from imom.data import CHECKS, SealGuard, load_partitions, validate_bars
from imom.ledger import Ledger
from imom.market import load_calendar

REPO = Path(__file__).resolve().parents[1]
TICKS = {"NQ": 0.25}


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv")
    for root, tick in TICKS.items():
        r = validate_bars(root, tick=tick, guard=guard, data_root=REPO / "data", calendar=calendar, repo_root=REPO)
        total = r["checks_total"]
        print(f"{root}: {total['rows']:,} bars checked, tick {tick}")
        for name in CHECKS:
            years = {y: c[name] for y, c in r["checks_by_year"].items() if c[name]}
            print(f"  {name:<22}{total[name]:>8,}  {years if years else ''}")
        flagged = r["flagged"]
        cash = [f for f in flagged if f["in_cash_session"]]
        suspects = [f for f in cash if f["reverts"]]
        print(f"  spike screen (>{r['screen']['threshold']:g}x the median of the previous {r['screen']['window']} moves):")
        print(f"    flagged {len(flagged):,} bars; in cash sessions {len(cash):,}; of those, reverting within a minute {len(suspects):,}")
        print(f"    all flags by year: {dict(sorted(Counter(f['ts_open'][:4] for f in flagged).items()))}")
        print(f"    cash-session flags by kind: {dict(Counter(f['kind'] for f in cash))}")
        for f in suspects[:40]:
            print(f"      {f['ts_open']}  {f['kind']}  {f['ratio']:g}x")
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
