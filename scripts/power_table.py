#!/usr/bin/env python3
"""Power and minimum detectable effect for the confirmatory tests, in range units (task D2).

    uv run python scripts/power_table.py

Three inputs (DECISIONS D-033):
  1. Sample sizes, counted from the sessions table and the calendar. No price is read.
  2. The spread of the opening-range payoff in range units on the development window:
     the rule through the engine on the sessions of trial T0002, no costs. Standard
     deviations and counts only. No mean payoff, no t and no p-value is computed, printed
     or stored.
  3. The effects to read power at. For H1: the t of trial T0002 over the root of its
     trade count, read from the ledger. For H2: the published R2 of the same regression
     (Baltussen, Da, Lammers and Martens 2021, Table 2, pooled equity index futures).

Writes data/derived/power/power_table.json.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from math import sqrt
from pathlib import Path

import polars as pl

from imom.backtest import build_trades, run
from imom.core import INSTRUMENTS
from imom.data import SealGuard, load_bars, load_partitions, read_build
from imom.execution import BarFillModel
from imom.features import FeatureBook
from imom.ledger import Ledger, git_state
from imom.market import build_sessions, count_sessions, load_calendar
from imom.stats import (
    holm_levels,
    mde_correlation,
    mde_one_sided,
    newey_west_lag,
    payoff_dispersion,
    power_correlation,
    power_one_sided,
    se_mean,
    se_mu_sym,
)
from imom.strategy import OrbStrategy, sessions_from_calendar

REPO = Path(__file__).resolve().parents[1]
ROOT = "NQ"
TRIAL = "T0002"
ALPHA, POWER, FAMILY = 0.05, 0.80, 3  # one-sided level, target power, hypotheses under Holm (H2b, H3, H1)
FORWARD_END = date(2027, 2, 26)  # "end-February 2027" in the spec
UNDERPOWERED = 0.6  # the spec's line: a test below this is flagged
# Adjusted R2 of r_LH on r_ROD, pooled equity index futures, 1974-2020, raw returns: Baltussen, Da, Lammers and
# Martens, "Hedging demand and market intraday momentum", JFE 142 (2021), Table 2 Panel A. A reading aid, not this
# study's instrument, years or units.
PUBLISHED_R2 = 0.0245


def flag(power: float) -> str:
    return f"{power:.2f}" + (" (below 0.6)" if power < UNDERPOWERED else "")


def trial_result(ledger: Ledger, trial_id: str) -> dict:
    for row in ledger.read():
        if row.get("record") == "trial" and row.get("trial_id") == trial_id:
            return row["result"]
    raise SystemExit(f"trial {trial_id} is not in the ledger")


def dev_dispersion(guard: SealGuard, data_root: Path, calendar: pl.DataFrame) -> tuple[dict, pl.DataFrame]:
    """The opening-range rule on the sessions of T0002 (as scripts/check_engine.py runs it); spread only."""
    contracts_build = read_build(data_root / "curated" / "bars_1m_contracts" / ROOT)
    start, end = date.fromisoformat(contracts_build["first_trade_date"]), date.fromisoformat(contracts_build["last_trade_date"])
    bars = load_bars(ROOT, start, end, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open")
    last_session = date.fromisoformat(contracts_build["last_ts_open"][:10])
    sessions = build_sessions(bars.select("ts_open", "instrument_id"), calendar, root=ROOT).filter(pl.col("session_date") <= last_session)
    eligible = sessions.filter(~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch"))
    infos = sessions_from_calendar(eligible)
    runs = run(OrbStrategy, BarFillModel(ROOT), bars, infos)
    units = pl.read_parquet(data_root / "curated" / "session_features" / ROOT / "nq_dev.parquet")
    trades = build_trades(
        runs, run_id="power", instrument=INSTRUMENTS[ROOT],
        features=FeatureBook(units), open_ns={s.session_date: s.open_ns for s in infos},
    ).sort("entry_ts")
    with_unit = trades.filter(pl.col("range_unit").is_not_null())
    lag = newey_west_lag(with_unit.height)
    lags = sorted({max(lag // 2, 1), lag, lag * 2})
    is_long = (with_unit["side"] == "long").to_numpy()
    in_ru = payoff_dispersion(with_unit["gross_ru"].to_numpy(), is_long, lags)
    in_points = payoff_dispersion(trades["gross_points"].to_numpy(), (trades["side"] == "long").to_numpy(), lags)
    out = {
        "sessions": len(infos), "trades": trades.height, "trades_with_range_unit": with_unit.height,
        "first_session": infos[0].session_date.isoformat(), "last_session": infos[-1].session_date.isoformat(),
        "newey_west_lag": lag,
        "ru": {"n": in_ru.n, "sd": in_ru.sd, "n_long": in_ru.n_long, "sd_long": in_ru.sd_long,
               "n_short": in_ru.n_short, "sd_short": in_ru.sd_short, "design": {str(k): v for k, v in in_ru.design.items()}},
        "points": {"n": in_points.n, "sd": in_points.sd, "design": {str(k): v for k, v in in_points.design.items()}},
        "median_range_unit_points": float(with_unit["range_unit"].median()),
        "range_unit_points_min_max": [float(with_unit["range_unit"].min()), float(with_unit["range_unit"].max())],
    }
    return out, sessions


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    data_root = REPO / "data"
    calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv")

    # ---- 1. sample sizes, from structure alone
    table = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet")
    presample = table.filter(pl.col("session_date") <= date(2021, 12, 31))
    dev = table.filter(pl.col("session_date") >= date(2022, 1, 1))
    forward = calendar.filter(pl.col("session_date").is_between(date(2026, 6, 24), FORWARD_END, closed="both")).with_columns(
        pl.lit(True).alias("is_complete"), pl.lit(False).alias("is_roll_switch")  # not known yet: an upper count
    )
    counts = {
        "H1": count_sessions(presample, date(2010, 6, 8), date(2021, 12, 31)),
        "H2a": count_sessions(presample, date(2010, 6, 8), date(2020, 12, 31)),
        "H2b, 2021 (pre-sample partition)": count_sessions(presample, date(2021, 1, 1), date(2021, 12, 31)),
        "H2b, 2022 on (development partition)": count_sessions(dev, date(2022, 1, 1), date(2026, 6, 23)),
        "H3, to 2021": count_sessions(presample, date(2010, 6, 8), date(2021, 12, 31)),
        "forward check, to 2027-02-26": count_sessions(forward, date(2026, 6, 24), FORWARD_END),
    }
    n_h2a = counts["H2a"]["pair"]
    n_h2b = counts["H2b, 2021 (pre-sample partition)"]["pair"] + counts["H2b, 2022 on (development partition)"]["pair"]
    n_h3 = counts["H3, to 2021"]["pair"] + counts["H2b, 2022 on (development partition)"]["pair"]
    n_forward = counts["forward check, to 2027-02-26"]["trade"]

    # ---- 2. dispersion on the development window (spread only)
    disp, _ = dev_dispersion(guard, data_root, calendar)
    ru, lag = disp["ru"], disp["newey_west_lag"]

    # ---- 3. the reference effect, from the ledger
    recorded = trial_result(ledger, TRIAL)
    d_october = recorded["mean_points"] / recorded["sd_points"]  # = t / sqrt(n) of the recorded run
    trigger_rate = recorded["n_trades"] / recorded["n_sessions"]
    share_long = ru["n_long"] / ru["n"]

    # ---- H1: mu_sym on the pre-sample window
    n_h1 = round(counts["H1"]["trade"] * trigger_rate)
    n_long, n_short = round(n_h1 * share_long), n_h1 - round(n_h1 * share_long)
    se_sym = se_mu_sym(ru["sd_long"], n_long, ru["sd_short"], n_short)
    se_pooled = se_mean(ru["sd"], n_h1)
    strictest = holm_levels(ALPHA, FAMILY)[0]
    effects = {"October effect in full": d_october, "half of it": d_october / 2,
               "5 points at the development scale": 5.0 / recorded["sd_points"]}
    h1 = {
        "n_sessions_that_can_trade": counts["H1"]["trade"], "trigger_rate_from_" + TRIAL: trigger_rate, "n_trades_expected": n_h1,
        "se_mu_sym_ru": se_sym, "se_pooled_mean_ru": se_pooled,
        "mde_ru": mde_one_sided(se_sym, ALPHA, POWER), "mde_ru_strictest_holm": mde_one_sided(se_sym, strictest, POWER),
        "mde_in_sd": mde_one_sided(se_sym, ALPHA, POWER) / ru["sd"],
        "mde_points_at_median_unit": mde_one_sided(se_sym, ALPHA, POWER) * disp["median_range_unit_points"],
        "power": {name: {"effect_in_sd": d, "effect_ru": d * ru["sd"],
                         "at_5pct": power_one_sided(d * ru["sd"], se_sym, ALPHA),
                         "at_strictest_holm": power_one_sided(d * ru["sd"], se_sym, strictest)} for name, d in effects.items()},
        "design_sensitivity": {k: mde_one_sided(se_sym * sqrt(v), ALPHA, POWER) for k, v in ru["design"].items()},
    }
    forward_se = se_mean(ru["sd"], max(round(n_forward * trigger_rate), 1))
    rho = sqrt(PUBLISHED_R2)
    published = {"published effect in full": rho, "half of it": rho / 2, "a quarter of it": rho / 4}

    def h2_power(n: int) -> dict:
        return {name: {"correlation": r, "at_5pct": power_correlation(r, n, ALPHA), "at_strictest_holm": power_correlation(r, n, strictest)}
                for name, r in published.items()}
    report = {
        "alpha_one_sided": ALPHA, "target_power": POWER, "holm_family": FAMILY, "strictest_holm_level": strictest,
        "counts": counts, "dispersion_development": disp,
        "reference_effect": {"trial": TRIAL, "mean_over_sd": d_october, "n_trades": recorded["n_trades"], "sd_points_recorded": recorded["sd_points"]},
        "H1": h1,
        "published_r2": PUBLISHED_R2,
        "H2a": {"n_pairs": n_h2a, "mde_correlation": mde_correlation(n_h2a, ALPHA, POWER), "power": h2_power(n_h2a)},
        "H2b": {"n_dates_nq": n_h2b, "mde_correlation": mde_correlation(n_h2b, ALPHA, POWER),
                "mde_correlation_strictest_holm": mde_correlation(n_h2b, strictest, POWER), "power": h2_power(n_h2b)},
        "H3": {"n_dates_nq": n_h3},
        "forward": {"n_sessions_upper": n_forward, "mde_ru": mde_one_sided(forward_se, ALPHA, POWER),
                    "mde_in_sd": mde_one_sided(forward_se, ALPHA, POWER) / ru["sd"],
                    "power_october_effect": power_one_sided(d_october * ru["sd"], forward_se, ALPHA)},
    }
    state = git_state(REPO)
    report.update(code_commit=state.commit, code_dirty=state.dirty, built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    folder = data_root / "derived" / "power"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "power_table.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    # ---- print
    print("Sample sizes from the sessions table (no prices read). trade = can run the opening-range rule in range units; pair = has r_rod and r_lh")
    print(f"  {'window':<40}{'calendar':>9}{'counting':>9}{'eligible':>9}{'has unit':>9}{'trade':>7}{'pair':>7}")
    for name, c in counts.items():
        print(f"  {name:<40}{c['calendar']:>9}{c['counting']:>9}{c['eligible']:>9}{c['has_unit']:>9}{c['trade']:>7}{c['pair']:>7}")
    print(f"Spread of the opening-range payoff on the development window ({disp['first_session']} to {disp['last_session']}; no costs; no mean computed):")
    print(f"  sessions {disp['sessions']:,}, trades {disp['trades']:,}, with a range unit {disp['trades_with_range_unit']:,} (long {ru['n_long']}, short {ru['n_short']})")
    print(f"  standard deviation in range units: all {ru['sd']:.4f}, long {ru['sd_long']:.4f}, short {ru['sd_short']:.4f}")
    print(f"  in points, all {disp['points']['n']:,} trades: {disp['points']['sd']:.2f} (recorded by {TRIAL}: {recorded['sd_points']:.2f})")
    print(f"  Newey-West variance over plain variance, range units: " + ", ".join(f"lag {k}: {v:.3f}" for k, v in ru["design"].items())
          + f" (pre-registered lag for this sample: {lag})")
    lo, hi = disp["range_unit_points_min_max"]
    print(f"  range unit of those sessions, points: median {disp['median_range_unit_points']:.2f}, lowest {lo:.2f}, highest {hi:.2f}")
    print(f"Reference effect from the ledger ({TRIAL}): mean over standard deviation {d_october:.4f} (its t over the root of {recorded['n_trades']:,})")
    print(f"H1  {h1['n_sessions_that_can_trade']:,} sessions x trigger rate {trigger_rate:.4f} = {n_h1:,} trades expected")
    print(f"    minimum detectable mu_sym, {POWER:.0%} power, one-sided {ALPHA:.0%}: {h1['mde_ru']:.4f} RU = {h1['mde_in_sd']:.4f} standard deviations"
          f" = {h1['mde_points_at_median_unit']:.1f} points at the median unit; at the strictest Holm level {h1['mde_ru_strictest_holm']:.4f} RU")
    for name, p in h1["power"].items():
        print(f"    power, {name:<34} ({p['effect_in_sd']:.4f} sd = {p['effect_ru']:.4f} RU): {flag(p['at_5pct'])} at 5%, {flag(p['at_strictest_holm'])} at the strictest Holm level")
    print("    minimum detectable mu_sym if the variance is scaled by the Newey-West ratio: "
          + ", ".join(f"lag {k}: {v:.4f} RU" for k, v in h1["design_sensitivity"].items()))
    print(f"Published effect (pooled equity index futures, 1974-2020): R2 {PUBLISHED_R2:.2%}, a correlation of {rho:.3f}")
    print(f"H2a {n_h2a:,} pairs: minimum detectable correlation {report['H2a']['mde_correlation']:.4f} (R2 {report['H2a']['mde_correlation'] ** 2:.2%}). Outside the Holm family.")
    for name, p in report["H2a"]["power"].items():
        print(f"    power, {name:<34} (correlation {p['correlation']:.3f}): {flag(p['at_5pct'])} at 5%")
    print(f"H2b {n_h2b:,} dates (NQ's count): minimum detectable correlation {report['H2b']['mde_correlation']:.4f} (R2 {report['H2b']['mde_correlation'] ** 2:.2%});"
          f" at the strictest Holm level {report['H2b']['mde_correlation_strictest_holm']:.4f}")
    for name, p in report["H2b"]["power"].items():
        print(f"    power, {name:<34} (correlation {p['correlation']:.3f}): {flag(p['at_5pct'])} at 5%, {flag(p['at_strictest_holm'])} at the strictest Holm level")
    print(f"H3  {n_h3:,} dates (NQ's count); no figure: the test is on an interaction with a flow measure that is not built yet")
    print(f"Forward check: at most {n_forward} sessions to {FORWARD_END}: minimum detectable {report['forward']['mde_in_sd']:.3f} standard deviations"
          f" = {report['forward']['mde_ru']:.4f} RU; power at the October effect {flag(report['forward']['power_october_effect'])}")
    print(f"  code commit {state.commit} (uncommitted changes: {state.dirty})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
