#!/usr/bin/env python3
"""Print what a round trip costs under each cost model, from the fee table and the spread table.

    uv run python scripts/show_costs.py

Reads configs/fees.yaml and the summary inside data/curated/cost_tables/NQ/_build.json.
Arithmetic on costs only: no bar is read and no payoff is computed.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from imom.core import INSTRUMENTS
from imom.costs import FeeSchedule, MeasuredSpread, TickFloor, TradeCosts

REPO = Path(__file__).resolve().parents[1]
NEW_YORK = ZoneInfo("America/New_York")
COLUMNS = {"at orders": "spread_ticks", "by second": "spread_ticks_by_second"}  # the pre-registration picks one (D-029)
STOP_ALLOWANCE_TICKS = 1.0  # the spec's floor allowance for a stop entry; not measured yet


def ns(hour: int, minute: int) -> int:
    """A New York clock time on an ordinary summer day, as UTC nanoseconds."""
    return int(datetime(2026, 6, 22, hour, minute, tzinfo=NEW_YORK).timestamp()) * 10**9


def main() -> int:
    fees = FeeSchedule.load(REPO / "configs" / "fees.yaml")
    on = fees.checked_on
    print(f"Fees: {fees.broker}, checked {on}, status {fees.status}. Per contract and side, US dollars.")
    for root in ("NQ", "MNQ"):
        b, inst = fees.breakdown(root, on), INSTRUMENTS[root]
        print(f"  {root:<4} commission {b.commission:.2f} + exchange {b.exchange:.2f} + regulatory {b.regulatory:.2f} = {b.per_side:.2f} a side;"
              f"  round trip {2 * b.per_side:.2f} dollars = {2 * b.per_side / inst.multiplier:.3f} points = {2 * b.per_side / inst.tick_value:.2f} ticks")

    report = json.loads((REPO / "data" / "curated" / "cost_tables" / "NQ" / "_build.json").read_text(encoding="utf-8"))
    summary = report["summary_full_sessions"]
    models = {label: MeasuredSpread(summary, column=column, stop_extra_ticks=STOP_ALLOWANCE_TICKS) for label, column in COLUMNS.items()}
    for label, column in COLUMNS.items():
        same = 0
        for row in summary:
            hour, minute = (int(x) for x in row["bucket"].split(":"))
            same += abs(2 * models[label].ticks("market", ns(hour, minute) + 7 * 10**9) - row[column]) < 1e-12
        print(f"Measured model, spread {label}: reproduces the table's median in {same} of {len(summary)} half-hours")

    nq = INSTRUMENTS["NQ"]
    floor = TradeCosts(nq, fees, TickFloor())
    measured = {label: TradeCosts(nq, fees, model) for label, model in models.items()}
    close = ns(16, 0)
    print(f"\nNQ, one contract, round trip in index points (1 point = {nq.multiplier:.0f} dollars). Fees included.")
    print(f"Stops carry an allowance of {STOP_ALLOWANCE_TICKS:g} tick on top of half the spread: the spec's floor figure, not a measurement.")
    print("  Opening-range trade: stop entry in the half-hour shown, market exit at 16:00")
    print("    entry      spread, ticks          tick     measured    measured")
    print("    half-hour  at orders  by second   floor    at orders   by second")
    for row in summary:
        hour, minute = (int(x) for x in row["bucket"].split(":"))
        if (hour, minute) < (10, 0):
            continue  # the rule cannot enter before 10:00
        entry = ns(hour, minute)
        cells = [m.round_trip_points(entry="stop", entry_ts=entry, exit="market", exit_ts=close, on=on) for m in (floor, *measured.values())]
        print(f"    {row['bucket']}      {row['spread_ticks']:>6.2f}     {row['spread_ticks_by_second']:>6.2f}     {cells[0]:.3f}     {cells[1]:.3f}       {cells[2]:.3f}")
    entry = ns(15, 30)
    cells = [m.round_trip_points(entry="market", entry_ts=entry, exit="market", exit_ts=close, on=on) for m in (floor, *measured.values())]
    print("  Close-momentum trade: market entry at 15:30, market exit at 16:00")
    print(f"    tick floor {cells[0]:.3f}   measured, at orders {cells[1]:.3f}   measured, by second {cells[2]:.3f}")
    print("\nMNQ: fees as above. Its own spread has not been measured; NQ's spread is not assumed to carry over.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
