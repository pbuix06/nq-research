#!/usr/bin/env python3
"""Cross-check the session-loop engine against the vectorised reference on the development window.

    uv run python scripts/check_engine.py

The opening-range rule goes through the engine on the series and sessions of trial T0002
and is compared with `orb_reference`, session by session. This tests the code, not the
market: the output is agreement counts and the largest difference. No mean, no t and no
payoff is printed, and no trade table is written (DECISIONS D-030).
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from pathlib import Path

import polars as pl

from imom.backtest import account, build_trades, check_accounting, run
from imom.core import INSTRUMENTS
from imom.costs import FeeSchedule, TickFloor
from imom.data import SealGuard, load_bars, load_partitions, read_build
from imom.execution import BarFillModel
from imom.features import FeatureBook
from imom.ledger import Ledger, git_state
from imom.market import build_sessions, load_calendar
from imom.strategy import OrbStrategy, first_break_trades, sessions_from_calendar

REPO = Path(__file__).resolve().parents[1]
ROOT = "NQ"
TRIAL = "T0002"


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    data_root = REPO / "data"
    calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv")
    # The same window and the same sessions as trial T0002 (scripts/reproduce_october.py, run "study").
    contracts_build = read_build(data_root / "curated" / "bars_1m_contracts" / ROOT)
    start, end = date.fromisoformat(contracts_build["first_trade_date"]), date.fromisoformat(contracts_build["last_trade_date"])
    bars = load_bars(ROOT, start, end, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open")
    last_session = date.fromisoformat(contracts_build["last_ts_open"][:10])
    sessions = build_sessions(bars.select("ts_open", "instrument_id"), calendar, root=ROOT).filter(pl.col("session_date") <= last_session)
    eligible = sessions.filter(~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch"))
    infos = sessions_from_calendar(eligible)

    reference = first_break_trades(bars, eligible)
    instrument, fees = INSTRUMENTS[ROOT], FeeSchedule.load(REPO / "configs" / "fees.yaml")
    runs = run(OrbStrategy, BarFillModel(ROOT, fees), bars, infos)
    units = pl.read_parquet(data_root / "curated" / "session_features" / ROOT / "nq_dev.parquet")
    trades = build_trades(
        runs, run_id="check-engine", instrument=instrument, slippage=TickFloor(),
        features=FeatureBook(units), open_ns={s.session_date: s.open_ns for s in infos},
    )
    check_accounting(trades, account(runs, instrument=instrument, slippage=TickFloor()))

    by_day = {row["session_date"]: row for row in trades.iter_rows(named=True)}
    outcomes: Counter[str] = Counter()
    agree = 0
    worst = {"entry price": 0.0, "exit price": 0.0, "payoff": 0.0}
    disagreements: list[str] = []
    for ref, result in zip(reference.iter_rows(named=True), runs, strict=True):
        day = ref["session_date"]
        assert day == result.session_date
        trade = by_day.get(day)
        mine = trade["side"] if trade else "void_both_sides" if result.voided else "no_break"
        outcomes[mine] += 1
        same = mine == ref["outcome"]
        if trade and same:
            worst["entry price"] = max(worst["entry price"], abs(trade["entry_px"] - ref["entry_px"]))
            worst["exit price"] = max(worst["exit price"], abs(trade["exit_px"] - ref["exit_px"]))
            worst["payoff"] = max(worst["payoff"], abs(trade["gross_points"] - ref["payoff_points"]))
            same = (
                trade["entry_ts"] == ref["entry_ts"]
                and trade["gapped"] == ref["opened_beyond_level"]
                and abs(trade["gross_points"] - ref["payoff_points"]) <= 1e-9
                and trade["entry_px"] == ref["entry_px"]
                and trade["exit_px"] == ref["exit_px"]
            )
        agree += same
        if not same:
            disagreements.append(day.isoformat())

    recorded = next(t for t in ledger.find("trial") if t["trial_id"] == TRIAL)["result"]
    state = git_state(REPO)
    print(f"{ROOT}, {eligible['session_date'].min()} to {eligible['session_date'].max()}: engine against the vectorised reference")
    print(f"  sessions compared      {len(runs):,}   (trial {TRIAL} recorded {recorded['n_sessions']:,})")
    print(f"  sessions that agree    {agree:,}   outcome, entry bar, entry price, exit price, payoff")
    print(f"  sessions that differ   {len(disagreements)}   {disagreements[:10]}")
    print("  largest difference     " + ", ".join(f"{name} {value:g}" for name, value in worst.items()))
    mine = {name: outcomes.get(name, 0) for name in ("long", "short", "no_break", "void_both_sides")}
    print(f"  outcomes, engine       {mine}")
    print(f"  outcomes, {TRIAL}        {recorded['outcomes']}   same: {mine == recorded['outcomes']}")
    print(f"  trades {trades.height:,}; forced exits {int(trades['forced_exit'].sum())}; "
          f"with a range unit {trades.height - trades['range_unit'].null_count():,}")
    print("  accounting identities  hold (net = gross - cost on every trade; trades add up to the fill-by-fill account)")
    print(f"  code commit {state.commit} (uncommitted changes: {state.dirty})")
    return 0 if agree == len(runs) and mine == recorded["outcomes"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
