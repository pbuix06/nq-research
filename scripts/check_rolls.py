#!/usr/bin/env python3
"""Check the vendor's continuous series against per-contract data, 2022 to mid-2026.

    uv run python scripts/check_rolls.py

Both series lie in the development window, which is open. Two questions:
did every roll follow from the previous day's volume (no look-ahead), and is every
continuous bar identical to the contract's own bar?
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from imom.data import SealGuard, load_bars, load_contract_bars, load_partitions, read_build
from imom.ledger import Ledger
from imom.market import check_roll_switches, compare_series

REPO = Path(__file__).resolve().parents[1]


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    data_root = REPO / "data"
    for root in ("NQ",):
        folder = data_root / "curated" / "bars_1m_contracts" / root
        build = read_build(folder)
        start, end = date.fromisoformat(build["first_trade_date"]), date.fromisoformat(build["last_trade_date"])
        contracts = load_contract_bars(root, start, end, purpose="dev", guard=guard, data_root=data_root).collect()
        continuous = load_bars(root, start, end, purpose="dev", guard=guard, data_root=data_root).collect()

        rolls = check_roll_switches(continuous, contracts)
        same = compare_series(continuous, contracts)
        (folder / "_roll_check.json").write_text(json.dumps({"rolls": rolls, "series": same}, indent=2) + "\n", encoding="utf-8")

        print(f"{root}: {rolls['first_day']} to {rolls['last_day']}")
        print(f"  days following 'yesterday's volume leader': {rolls['n_days_on_rule']:,} of {rolls['n_days_compared']:,}")
        print(f"  days with two contracts in the continuous series: {rolls['n_days_with_two_contracts']}")
        print(f"  roll switches: {rolls['n_switches']}, decided by earlier data: {rolls['n_switches_knowable']}")
        for s in rolls["switches"]:
            print(f"    {s['utc_date']}  {s['from']} -> {s['to']}  previous day volume {s['previous_day_volume_from']:,} vs "
                  f"{s['previous_day_volume_to']:,}  knowable={s['knowable']}  days after first lead={s['days_after_first_lead']}")
        for d in rolls["days_off_rule"]:
            print(f"    off rule: {d['utc_date']} held {d['held']}, previous day's leader {d['previous_day_leader']}")
        print(f"  bars compared {same['n_bars_compared']:,}: identical {same['n_identical']:,}, "
              f"different {same['n_different']:,}, missing in the contract data {same['n_missing_in_contract_data']:,}")
        for label in ("examples_different", "examples_missing"):
            if same[label]:
                print(f"    {label}: {same[label]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
