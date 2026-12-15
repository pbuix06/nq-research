"""Study H1 (PREREGISTRATION_H1.md): does the opening-range first break carry direction in NQ 2010-2021?

A study of its own, tagged `prereg-h1-v1`, decided after the first study stopped (DECISIONS
D-041). It reuses the first study's rule, definitions and controls, and none of its frozen
code is changed: everything here is new.

Verdict: a pass needs gates G1 (one-sided Newey-West t on mu_sym), G2 (both side means
above zero and mu_sym above the 95th percentile of sign-randomised draws) and G3 (eras,
calendar years, 15- and 60-minute ranges). Costs and the 11:00 placebo are reported only.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import yaml

from imom.backtest import build_trades, run as run_engine
from imom.core import INSTRUMENTS
from imom.data import SealGuard, load_bars, load_partitions, read_build
from imom.execution import BarFillModel
from imom.features import FeatureBook
from imom.features.session import RANGE_UNIT, session_frame, to_long
from imom.ledger import Ledger, git_state, record_trial
from imom.ledger.trials import tag_commit
from imom.market import load_calendar
from imom.stats import newey_west_lag, normal_sf, ols_hac, randomise_sides, stationary_bootstrap_ci
from imom.stats.controls import _side_means
from imom.strategy import OrbStrategy, sessions_from_calendar

from .common import DRAFT_MARK, Preflight, ReadoutRefused, as_date, eligible, partition_start
from .r3 import aligned, sides

TAG = "prereg-h1-v1"
DOCUMENT = "PREREGISTRATION_H1.md"
CONFIG = "configs/study_h1.yaml"
LABEL = "H1 opening-range first break (prereg-h1-v1)"
STUDY = "opening-range first break in NQ 2010-2021 (prereg-h1-v1)"
ROOT = "NQ"


def load_config(repo_root: str | Path) -> dict[str, Any]:
    return yaml.safe_load((Path(repo_root) / CONFIG).read_text(encoding="utf-8"))


def preflight(repo_root: str | Path, ledger: Ledger, *, rerun_reason: str | None = None,
              tag_lookup: Callable[[str | Path, str], str | None] = tag_commit) -> Preflight:
    root = Path(repo_root).resolve()
    tag = tag_lookup(root, TAG)
    if tag is None:
        raise ReadoutRefused(f"study H1 is not tagged: no tag {TAG}")
    if DRAFT_MARK in (root / DOCUMENT).read_text(encoding="utf-8"):
        raise ReadoutRefused(f"{DOCUMENT} is still marked as a draft: it has not been signed")
    config = load_config(root)
    if config.get("status") != "frozen":
        raise ReadoutRefused(f"{CONFIG} has status {config.get('status')!r}, not 'frozen'")
    try:
        ignore: tuple[str, ...] = (ledger.path.resolve().relative_to(root).as_posix(),)
    except ValueError:
        ignore = ()
    state = git_state(root, ignore=ignore)
    if state.commit is None or state.dirty:
        raise ReadoutRefused("uncommitted changes (the ledger aside): the study runs from committed code only")
    earlier = [row for row in ledger.find("trial") if row.get("hypothesis") == LABEL]
    if earlier and not rerun_reason:
        raise ReadoutRefused(
            f"H1 already ran as {earlier[-1]['trial_id']}. A second run is a new trial: give the reason with --rerun-reason")
    return Preflight(readout="H1", label=LABEL, tag_commit=tag, head_commit=state.commit, at_tag=state.commit == tag,
                     rerun_of=earlier[-1]["trial_id"] if earlier else None, rerun_reason=rerun_reason if earlier else None,
                     study=config)


def mu_sym_test(payoff: np.ndarray, direction: np.ndarray, lag: int | None = None) -> dict[str, Any]:
    """mu_sym with a Newey-West t: the trades in time order, regressed on a long and a short dummy."""
    traded = direction != 0
    y, d = payoff[traded].astype(float), direction[traded]
    design = np.column_stack([(d > 0).astype(float), (d < 0).astype(float)])
    lag = newey_west_lag(len(y)) if lag is None else lag
    fit = ols_hac(y, design, lag=lag)
    w = np.array([0.5, 0.5])
    mu, se = float(w @ fit.params), float(np.sqrt(w @ fit.cov @ w))
    return {"mu_sym": mu, "se": se, "t": mu / se, "p_one_sided": float(normal_sf(mu / se)), "lag": lag, "n_trades": int(len(y)),
            "mean_long": float(fit.params[0]), "mean_short": float(fit.params[1])}


def stability(payoff: np.ndarray, direction: np.ndarray, years: np.ndarray, *, eras: int, eras_positive_min: int,
              max_year_share: float) -> dict[str, Any]:
    """Gate G3's first two parts: eras of equal session counts, and no year above its share of the summed payoffs."""
    edges = np.linspace(0, len(payoff), eras + 1).round().astype(int)
    era_values = [sides(payoff[a:b], direction[a:b])["mu_sym"] for a, b in zip(edges[:-1], edges[1:], strict=True)]
    positive = sum(1 for v in era_values if v is not None and v > 0)
    traded = direction != 0
    total = float(payoff[traded].sum())
    by_year = {str(int(y)): float(payoff[traded & (years == y)].sum()) for y in np.unique(years)}
    shares = {y: v / total for y, v in by_year.items()} if total > 0 else None
    years_ok = shares is not None and max(shares.values()) <= max_year_share
    return {"era_mu_sym": era_values, "eras_positive": positive, "eras_ok": positive >= eras_positive_min,
            "summed_payoff": total, "year_sums": by_year, "year_shares": shares, "years_ok": bool(years_ok)}


def ranges_check(main_mu: float | None, others: dict[str, float | None], *, min_ratio: float) -> dict[str, Any]:
    """Gate G3's third part: every other range length keeps the sign and at least `min_ratio` of the size."""
    ok = {name: bool(main_mu is not None and main_mu > 0 and v is not None and v > 0 and v >= min_ratio * main_mu)
          for name, v in others.items()}
    return {"mu_sym": others, "ok": ok, "all_ok": all(ok.values())}


def net_of_costs(payoff: np.ndarray, direction: np.ndarray, units_points: np.ndarray, *, cost_points: float,
                 unit_at_measurement: float) -> dict[str, Any]:
    """mu_sym net of a round-trip cost, scaled with volatility and fixed in points. Reported, not a gate."""
    traded = direction != 0
    cost_ru = cost_points / unit_at_measurement
    gross = sides(payoff, direction)["mu_sym"]
    fixed = np.where(traded, payoff - cost_points / np.where(traded, units_points, 1.0), 0.0)
    return {
        "cost_points": cost_points, "unit_at_measurement_points": unit_at_measurement, "cost_ru_volatility_scaled": cost_ru,
        "mu_sym_net_volatility_scaled": None if gross is None else gross - cost_ru,
        "mu_sym_net_fixed_points": sides(fixed, direction)["mu_sym"],
        "median_range_unit_points": float(np.median(units_points[traded])) if traded.any() else None,
    }


def evaluate(series: dict[str, tuple[np.ndarray, np.ndarray]], years: np.ndarray, units_points: np.ndarray,
             config: dict[str, Any], *, cost_points: float, unit_at_measurement: float) -> dict[str, Any]:
    """Every number of the study from the aligned per-session series: 'main', 'r15', 'r60', 'shifted'."""
    gates, boot, alpha = config["gates"], config["inference"]["bootstrap"], float(config["inference"]["alpha_one_sided"])
    payoff, direction = series["main"]
    test = mu_sym_test(payoff, direction)
    lag = test["lag"]
    t_other = {"half": mu_sym_test(payoff, direction, max(lag // 2, 1))["t"], "double": mu_sym_test(payoff, direction, 2 * lag)["t"]}
    g2cfg = gates["g2"]
    if int(g2cfg["percentile"]) != 95:
        raise ValueError("the randomisation reports its 95th percentile only")
    rand = randomise_sides([payoff], [direction], n_draws=int(g2cfg["randomisation_draws"]), seed=int(g2cfg["randomisation_seed"]))

    def mu_sym_of(idx: np.ndarray) -> np.ndarray:
        rows = np.atleast_2d(idx.astype(int))
        values = _side_means(payoff[rows], direction[rows])
        return values[0] if idx.ndim == 1 else values

    interval = stationary_bootstrap_ci(np.arange(len(payoff), dtype=float), seed=int(boot["seed"]), stat=mu_sym_of,
                                       mean_block=float(boot["mean_block_sessions"]), n_resamples=int(boot["resamples"]))
    g3 = gates["g3"]
    stab = stability(payoff, direction, years, eras=int(g3["eras"]), eras_positive_min=int(g3["eras_positive_min"]),
                     max_year_share=float(g3["max_year_share"]))
    ranges = ranges_check(test["mu_sym"], {f"{m} minutes": sides(*series[f"r{m}"])["mu_sym"] for m in g3["ranges_minutes"]},
                          min_ratio=float(g3["min_ratio_to_main"]))
    shifted_rand = randomise_sides([series["shifted"][0]], [series["shifted"][1]], n_draws=int(g2cfg["randomisation_draws"]),
                                   seed=int(g2cfg["randomisation_seed"]))
    g1 = test["p_one_sided"] <= alpha
    g2 = test["mean_long"] > 0 and test["mean_short"] > 0 and rand.observed > rand.draw_q95
    g3_ok = stab["eras_ok"] and stab["years_ok"] and ranges["all_ok"]
    by_year = {str(int(y)): sides(payoff[years == y], direction[years == y]) for y in np.unique(years)}
    return {
        "n_sessions": int(len(payoff)),
        "test": {**test, "t_other_lags": t_other, "alpha_one_sided": alpha},
        "sides": sides(payoff, direction),
        "sign_randomisation": {"observed": rand.observed, "p_value": rand.p_value, "draw_q95": rand.draw_q95, "draws": rand.n_draws,
                               "draws_left_one_side_empty": rand.n_invalid, "seed": int(g2cfg["randomisation_seed"])},
        "mu_sym_bootstrap_ci": {"lo": interval.lo, "hi": interval.hi, "level": interval.level, "resamples": interval.n_resamples,
                                "mean_block": interval.mean_block, "seed": interval.seed},
        "stability": stab, "ranges": ranges, "by_year": by_year,
        "gates": {"G1": bool(g1), "G2": bool(g2), "G3": bool(g3_ok)},
        "verdict": "pass" if g1 and g2 and g3_ok else "fail",
        "reported": {
            "costs": net_of_costs(payoff, direction, units_points, cost_points=cost_points, unit_at_measurement=unit_at_measurement),
            "shifted_range": {**sides(*series["shifted"]), "sign_randomisation_p": shifted_rand.p_value, "draw_q95": shifted_rand.draw_q95},
        },
        "costs": "gates computed before costs: bar fills (model a), no spread, no fees",
    }


def run(repo_root: str | Path, *, rerun_reason: str | None = None, **preflight_options: Any) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(repo / "configs" / "partitions.yaml"), ledger)
    pf = preflight(repo, ledger, rerun_reason=rerun_reason, **preflight_options)
    config = pf.study
    cost_trial = config["reported"]["costs"]["from_trial"]
    rows = [r for r in ledger.find("trial") if r.get("trial_id") == cost_trial]
    if not rows:
        raise ReadoutRefused(f"trial {cost_trial} (the measured costs) is not in the ledger")
    cost = rows[0]["result"]
    cost_points = float(cost["costs_points"]["opening_range"]["model_b"]["mean"])
    unit_at_measurement = float(cost["lines"]["close_momentum"]["median_range_unit_points"])

    s = config["sample"]
    hypothesis, start, end = s["hypothesis"], as_date(s["start"]), as_date(s["end"])
    partition_id, load_start = partition_start(guard, ROOT, start)
    if (partition_id, hypothesis) not in {(r["partition"], r["hypothesis"]) for r in ledger.find("unseal")}:
        guard.unseal(partition_id=partition_id, hypothesis=hypothesis, prereg_commit=pf.tag_commit,
                     reason=f"study H1, {DOCUMENT} section 8")

    data_root = repo / "data"
    bars = (load_bars(ROOT, load_start, end, purpose="confirm", guard=guard, data_root=data_root, hypothesis=hypothesis)
            .collect().sort("ts_open"))
    calendar = load_calendar(repo / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_between(load_start, end, closed="both"))
    window = int(config["definitions"]["range_unit_window_sessions"])
    frame = session_frame(bars.select("ts_open", "instrument_id", "high", "low", "close"), calendar, window=window)
    book = FeatureBook(to_long(frame, root=ROOT, features=(RANGE_UNIT,)))
    units = dict(frame.filter(pl.col("range_unit").is_not_null()).select("session_date", "range_unit").iter_rows())
    sessions = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet")
    chosen = eligible(sessions, start, end).filter(pl.col("session_date").is_in(list(units)))
    infos = sessions_from_calendar(chosen)
    days = [i.session_date for i in infos]
    instrument, open_ns = INSTRUMENTS[ROOT], {i.session_date: i.open_ns for i in infos}

    rule = config["definitions"]["opening_range"]
    variants = {"main": (int(rule["range_minutes"]), int(rule["range_start_minutes"])),
                **{f"r{m}": (int(m), int(rule["range_start_minutes"])) for m in config["gates"]["g3"]["ranges_minutes"]},
                "shifted": (int(config["reported"]["shifted_range"]["range_minutes"]), int(config["reported"]["shifted_range"]["range_start_minutes"]))}
    series = {}
    for name, (minutes, start_minutes) in variants.items():
        runs = run_engine(partial(OrbStrategy, range_minutes=minutes, range_start_minutes=start_minutes), BarFillModel(ROOT), bars, infos)
        trades = build_trades(runs, run_id=f"H1-{name}", instrument=instrument, features=book, open_ns=open_ns)
        series[name] = aligned(trades, days)
    result = evaluate(series, np.array([d.year for d in days]), np.array([units[d] for d in days]), config,
                      cost_points=cost_points, unit_at_measurement=unit_at_measurement)
    result.update(first_session=days[0].isoformat(), last_session=days[-1].isoformat(), cost_from_trial=cost_trial,
                  preregistration_tag_commit=pf.tag_commit, run_at_tag_commit=pf.at_tag, rerun_of=pf.rerun_of,
                  rerun_reason=pf.rerun_reason, parameters=config)
    bars_build = read_build(data_root / "curated" / "bars_1m" / ROOT)
    trial_id = record_trial(ledger, repo_root=repo, study=STUDY, hypothesis=LABEL, kind="confirmatory",
                            config_hash=hashlib.sha256(json.dumps(config, sort_keys=True, default=str).encode()).hexdigest()[:16],
                            data_manifest_hash=bars_build["source_manifest_hash"], result=result)
    return {"trial_id": trial_id, "preflight": pf, "result": result}


def report(out: dict[str, Any]) -> list[str]:
    """What scripts/readout_h1.py prints. Read from the result; nothing is computed here."""
    pf, r = out["preflight"], out["result"]
    num = lambda v, d=4: "n/a" if v is None else f"{v:.{d}f}"  # noqa: E731
    t, sd, rand, ci, st, rg = r["test"], r["sides"], r["sign_randomisation"], r["mu_sym_bootstrap_ci"], r["stability"], r["ranges"]
    c, sh = r["reported"]["costs"], r["reported"]["shifted_range"]
    lines = [
        f"{pf.label}: ledger row {out['trial_id']} written before this output.",
        f"  tag {TAG} commit {pf.tag_commit[:12]}; run from {pf.head_commit[:12]}" + ("" if pf.at_tag else " (not the tagged commit: listed as a deviation)"),
        f"  sessions {r['first_session']} to {r['last_session']}: {r['n_sessions']:,}; {r['costs']}",
    ]
    if pf.rerun_of:
        lines.append(f"  a rerun of {pf.rerun_of}, reason: {pf.rerun_reason}")
    lines += [
        f"  trades {t['n_trades']:,} (long {sd['n_long']}, short {sd['n_short']}); long mean {num(t['mean_long'])}, short mean {num(t['mean_short'])} range units",
        f"  mu_sym {num(t['mu_sym'])} RU; Newey-West t {num(t['t'], 2)} at lag {t['lag']} (half {num(t['t_other_lags']['half'], 2)}, double {num(t['t_other_lags']['double'], 2)}); one-sided p {num(t['p_one_sided'])}",
        f"  bootstrap {ci['level']:.0%} interval for mu_sym: {num(ci['lo'])} to {num(ci['hi'])}",
        f"  G1 p <= {t['alpha_one_sided']:g}: {'yes' if r['gates']['G1'] else 'no'}",
        f"  G2 both sides above zero and above the 95th percentile of {rand['draws']:,} random-side draws ({num(rand['draw_q95'])}, p {num(rand['p_value'])}): {'yes' if r['gates']['G2'] else 'no'}",
        f"  G3 eras {', '.join(num(v) for v in st['era_mu_sym'])} ({st['eras_positive']} positive): {'yes' if st['eras_ok'] else 'no'}; "
        f"largest year share {num(max(st['year_shares'].values()) if st['year_shares'] else None, 2)}: {'yes' if st['years_ok'] else 'no'}; "
        + "; ".join(f"{name} {num(v)}: {'yes' if rg['ok'][name] else 'no'}" for name, v in rg["mu_sym"].items()),
        "  by year: " + ", ".join(f"{y} {num(v['mu_sym'], 3)} ({v['n_trades']})" for y, v in r["by_year"].items()),
        f"  reported, not gating: 11:00 range mu_sym {num(sh['mu_sym'])} (randomisation p {num(sh['sign_randomisation_p'])})",
        f"  reported, not gating: net of a {num(c['cost_points'], 3)}-point round trip, scaled with volatility ({num(c['cost_ru_volatility_scaled'])} RU) "
        f"{num(c['mu_sym_net_volatility_scaled'])}; fixed in points {num(c['mu_sym_net_fixed_points'])} (median range unit {num(c['median_range_unit_points'], 1)} points)",
        f"  VERDICT: {r['verdict'].upper()} (G1 {'pass' if r['gates']['G1'] else 'fail'}, G2 {'pass' if r['gates']['G2'] else 'fail'}, G3 {'pass' if r['gates']['G3'] else 'fail'})",
    ]
    return lines
