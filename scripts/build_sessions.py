#!/usr/bin/env python3
"""Rebuild the sessions table from the curated bars and the frozen calendar.

    uv run python scripts/build_sessions.py

Reads timestamps and contract ids only. Prints counts and dates, never a price.
"""

from __future__ import annotations

from pathlib import Path

from imom.data import SealGuard, load_partitions
from imom.ledger import Ledger
from imom.market.build import build_sessions_table

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    for root in ("NQ",):
        r = build_sessions_table(
            root,
            guard=guard,
            data_root=REPO / "data",
            calendar_path=REPO / "configs" / "sessions_xnys.csv",
            repo_root=REPO,
        )
        share = r["n_full_complete"] / r["n_full"]
        print(f"{root}: {r['n_sessions']:,} cash sessions, {r['first_session']} to {r['last_session']}")
        print(f"  full days    {r['n_full']:,}, complete (390 bars) {r['n_full_complete']:,} = {share:.2%}")
        print(f"  early closes {r['n_early_close']}, complete (210 bars) {r['n_early_close_complete']}")
        print(f"  roll switches {r['n_roll_switches']}, {r['roll_switch_days_before_expiry']} days before expiry (min, max)")
        print(f"  sessions with bars from two contracts: {r['n_sessions_with_two_contracts']}")
        print(f"  incomplete full sessions ({len(r['incomplete_full_sessions'])}): {r['incomplete_full_sessions']}")
        print(f"  incomplete early closes ({len(r['incomplete_early_closes'])}): {r['incomplete_early_closes']}")
        print(f"  weekdays with cash-hours bars while the stock exchange was shut: {len(r['off_calendar_weekdays'])}")
        print(f"  code commit {r['code_commit']} (uncommitted changes: {r['code_dirty']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
