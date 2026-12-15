#!/usr/bin/env python3
"""Reproduce the opening-range numbers of the 2026-10-20 exploration, then run the same
rule on the study's own series.

Both runs use the development window (2022 to mid-2026). That window is used up for
breakouts, so neither number is evidence of anything. The point is to show that the new
code gives the old answer, and to see what the study's stricter definitions change.

    A  october  front contract by the October rule (highest volume in the same session);
                every full stock-exchange day with all 390 bars
    B  study    the vendor's NQ.v.0 series; the same days, minus the first session on
                each new contract

    uv run python scripts/reproduce_october.py --structure   # bars, sessions, rolls; no payoff, no ledger row
    uv run python scripts/reproduce_october.py               # payoffs; each run is recorded as a trial first

Recording needs a clean git tree. A run already in the ledger is not recomputed: its
stored result is printed instead.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

import polars as pl

from imom.data import SealGuard, load_bars, load_contract_bars, load_partitions, read_build
from imom.ledger import DirtyTreeError, Ledger, git_state, record_trial
from imom.market import build_sessions, front_by_session_volume, front_series, load_calendar
from imom.strategy import first_break_trades, summarise_trades

REPO = Path(__file__).resolve().parents[1]
ROOT = "NQ"
# What the note of 2026-10-20 reported (index points, before costs).
OCTOBER = {
    "front_series_bars": 1_576_854, "sessions": 1_152, "rolls": 18,
    "n_trades": 1104, "mean_points": 13.9, "t": 2.64, "win_rate": 0.55, "long_mean": 15.8, "short_mean": 11.8,
    "by_year_low": 7.7, "by_year_high": 24.9, "broke_high": 0.70, "broke_low": 0.67, "broke_both": 0.38, "median_width": 109,
}


def prepare() -> dict[str, dict]:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    data_root = REPO / "data"
    calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv")
    contracts_build = read_build(data_root / "curated" / "bars_1m_contracts" / ROOT)
    bars_build = read_build(data_root / "curated" / "bars_1m" / ROOT)
    start, end = date.fromisoformat(contracts_build["first_trade_date"]), date.fromisoformat(contracts_build["last_trade_date"])

    contracts = load_contract_bars(ROOT, start, end, purpose="dev", guard=guard, data_root=data_root).collect()
    front = front_by_session_volume(contracts)
    series = {
        "october": front_series(contracts, front),
        "study": load_bars(ROOT, start, end, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open"),
    }
    last_session = contracts["ts_open"].max().date()  # the last UTC day the per-contract file covers
    out = {}
    for name, bars in series.items():
        sessions = build_sessions(bars.select("ts_open", "instrument_id"), calendar, root=ROOT).filter(
            pl.col("session_date") <= last_session
        )
        usable = ~pl.col("is_early_close") & pl.col("is_complete")
        if name == "study":
            usable = usable & ~pl.col("is_roll_switch")
        config = {
            "rule": "opening-range first break, entry at the level, exit at the close, no stop",
            "range_minutes": 30,
            "series": "front by same-session volume, never backward (October rule)" if name == "october" else "vendor NQ.v.0",
            "sessions": "full NYSE days with all 390 bars" + ("" if name == "october" else ", roll-switch sessions excluded"),
            "window": [sessions["session_date"].min().isoformat(), sessions["session_date"].max().isoformat()],
        }
        out[name] = {
            "bars": bars,
            "eligible": sessions.filter(usable),
            "config": config,
            "config_hash": hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()[:16],
            "data_manifest_hash": (contracts_build if name == "october" else bars_build)["source_manifest_hash"],
            "structure": {
                "bars": bars.height,
                "trade_dates": bars["trade_date"].n_unique(),
                "contract_changes": int((bars["instrument_id"] != bars["instrument_id"].shift(1)).fill_null(False).sum()),
                "cash_sessions": sessions.height,
                "early_closes": int(sessions["is_early_close"].sum()),
                "incomplete_full_days": int((~sessions["is_early_close"] & ~sessions["is_complete"]).sum()),
                "roll_switch_sessions": int(sessions["is_roll_switch"].sum()),
                "eligible_sessions": sessions.filter(usable).height,
            },
        }
    return out


def print_structure(runs: dict[str, dict]) -> None:
    o = runs["october"]["structure"]
    print("October front series, rebuilt:")
    print(f"  bars          {o['bars']:>10,}   note said {OCTOBER['front_series_bars']:,}")
    print(f"  trade dates   {o['trade_dates']:>10,}   note said {OCTOBER['sessions']:,} sessions")
    print(f"  rolls         {o['contract_changes']:>10,}   note said {OCTOBER['rolls']}")
    for name, run in runs.items():
        s = run["structure"]
        print(f"{name}: cash sessions {s['cash_sessions']:,} = eligible {s['eligible_sessions']:,} + early closes {s['early_closes']} "
              f"+ incomplete {s['incomplete_full_days']}" + (f" + roll switches {s['roll_switch_sessions']}" if name == "study" else
              f" (roll-switch sessions kept: {s['roll_switch_sessions']})"))


def print_result(name: str, trial_id: str, r: dict) -> None:
    print(f"\n{name} [{trial_id}]: {r['n_trades']:,} trades in {r['n_sessions']:,} sessions  ({r['outcomes']})")
    print(f"  mean {r['mean_points']:+.2f} points   sd {r['sd_points']:.1f}   t {r['t_plain']:.2f} (Newey-West {r['t_newey_west']:.2f}, lag {r['newey_west_lag']})"
          f"   wins {r['win_rate']:.1%}")
    print(f"  long  {r['long']['n']:,} trades, mean {r['long']['mean_points']:+.2f}   short {r['short']['n']:,} trades, mean {r['short']['mean_points']:+.2f}"
          f"   mean of the two side means {r['mean_of_side_means']:+.2f}")
    print("  by year: " + ", ".join(f"{y} {v['mean_points']:+.1f} (n={v['n']})" for y, v in r["by_year"].items()))
    print(f"  broke high {r['share_broke_high']:.0%}, low {r['share_broke_low']:.0%}, both {r['share_broke_both']:.0%}"
          f"   median range width {r['median_range_width_points']:.1f}   entry bar opened beyond the level {r['share_opened_beyond_level']:.1%}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--structure", action="store_true", help="counts only: no payoff is computed, nothing is recorded")
    args = parser.parse_args()

    runs = prepare()
    print_structure(runs)
    if args.structure:
        return 0

    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    state = git_state(REPO, ignore=("TRIAL_LEDGER.jsonl",))
    if state.commit is None or state.dirty:
        # Checked before anything is computed: a number that cannot be recorded is not produced.
        raise SystemExit("uncommitted changes (or no git repository): commit first, then run again")
    results = {}
    for name, run in runs.items():
        done = [t for t in ledger.find("trial") if t["config_hash"] == run["config_hash"] and t["data_manifest_hash"] == run["data_manifest_hash"]]
        if done:
            results[name] = (done[-1]["trial_id"] + ", stored", done[-1]["result"])
            continue
        summary = summarise_trades(first_break_trades(run["bars"], run["eligible"], range_minutes=30))
        result = {**summary, "config": run["config"], "note": "development window, used up for breakouts: not evidence"}
        try:
            trial_id = record_trial(
                ledger, repo_root=REPO, study="imom", hypothesis=f"H1 development run ({name})", kind="exploratory",
                config_hash=run["config_hash"], data_manifest_hash=run["data_manifest_hash"], result=result,
            )
        except DirtyTreeError as exc:
            raise SystemExit(f"not recorded, so not shown: {exc}") from exc
        results[name] = (trial_id, result)

    for name, (trial_id, result) in results.items():
        print_result(name, trial_id, result)

    a = results["october"][1]
    years = [v["mean_points"] for v in a["by_year"].values()]
    print("\nReproduction of the October note (run A against the note):")
    print(f"  trades      {a['n_trades']:>8,}   note {OCTOBER['n_trades']:,}   within 1%: {abs(a['n_trades'] / OCTOBER['n_trades'] - 1) <= 0.01}")
    print(f"  mean        {a['mean_points']:>8.2f}   note {OCTOBER['mean_points']}   within 0.5 points: {abs(a['mean_points'] - OCTOBER['mean_points']) <= 0.5}")
    print(f"  t           {a['t_plain']:>8.2f}   note {OCTOBER['t']}")
    print(f"  win rate    {a['win_rate']:>8.1%}   note {OCTOBER['win_rate']:.0%}")
    print(f"  long/short  {a['long']['mean_points']:.1f} / {a['short']['mean_points']:.1f}   note {OCTOBER['long_mean']} / {OCTOBER['short_mean']}")
    print(f"  by year     {min(years):.1f} to {max(years):.1f}   note {OCTOBER['by_year_low']} to {OCTOBER['by_year_high']}")
    print(f"  breaks      {a['share_broke_high']:.0%} / {a['share_broke_low']:.0%} / {a['share_broke_both']:.0%}   note 70% / 67% / 38%")
    print(f"  range width {a['median_range_width_points']:.0f}   note {OCTOBER['median_width']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
