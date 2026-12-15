"""Readout R3: is the October opening-range result more than drift and chance? (H1, not evidence)

On the development window, which is used up for breakouts: the rule with the 09:30
range and with the 11:00 range, in range units, bar fills, no costs. Reported: mu_sym and
its side means for both, a sign randomisation for each, the difference of the two with a
joint coin (its p-value is a little too eager, D-034), a stationary-bootstrap interval for
the opening rule's mu_sym, and a table by year.

Pass needs both: mu_sym of the 09:30 range above the 95th percentile of its sign-randomised
draws, and above mu_sym of the 11:00 range. Otherwise H1 is withdrawn before unsealing.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from imom.backtest import build_trades, run as run_engine
from imom.core import INSTRUMENTS
from imom.data import SealGuard, load_bars, load_partitions, read_build
from imom.execution import BarFillModel
from imom.features import FeatureBook
from imom.features.session import RANGE_UNIT, session_frame, to_long
from imom.ledger import Ledger
from imom.market import load_calendar
from imom.stats import randomise_sides, stationary_bootstrap_ci
from imom.stats.controls import _side_means
from imom.strategy import OrbStrategy, sessions_from_calendar

from .common import as_date, eligible, partition_start, preflight, record

ROOT = "NQ"


def aligned(trades: pl.DataFrame, days: list) -> tuple[np.ndarray, np.ndarray]:
    """(payoff in RU, direction) per session in `days`; direction 0 where the rule did not trade."""
    by_day = {row["session_date"]: row for row in trades.iter_rows(named=True)}
    payoff, direction = np.zeros(len(days)), np.zeros(len(days), dtype=np.int8)
    for i, day in enumerate(days):
        row = by_day.get(day)
        if row is not None and row["gross_ru"] is not None:
            payoff[i] = row["gross_ru"]
            direction[i] = 1 if row["side"] == "long" else -1
    return payoff, direction


def sides(payoff: np.ndarray, direction: np.ndarray) -> dict[str, Any]:
    long, short = direction > 0, direction < 0
    out = {
        "n_trades": int((direction != 0).sum()), "n_long": int(long.sum()), "n_short": int(short.sum()),
        "mean_long": float(payoff[long].mean()) if long.any() else None,
        "mean_short": float(payoff[short].mean()) if short.any() else None,
    }
    out["mu_sym"] = 0.5 * (out["mean_long"] + out["mean_short"]) if long.any() and short.any() else None
    return out


def placebo(
    open_payoff: np.ndarray, open_dir: np.ndarray, late_payoff: np.ndarray, late_dir: np.ndarray, years: np.ndarray,
    *, draws: int, seed: int, percentile: float, bootstrap_seed: int, bootstrap_block: float, bootstrap_resamples: int,
) -> dict[str, Any]:
    if percentile != 95:
        raise ValueError("the randomisation reports its 95th percentile only; the pre-registration fixes 95")
    opening, shifted = sides(open_payoff, open_dir), sides(late_payoff, late_dir)
    r_open = randomise_sides([open_payoff], [open_dir], n_draws=draws, seed=seed)
    r_late = randomise_sides([late_payoff], [late_dir], n_draws=draws, seed=seed)
    r_diff = randomise_sides([open_payoff, late_payoff], [open_dir, late_dir], (1.0, -1.0), n_draws=draws, seed=seed)

    def mu_sym_of(idx: np.ndarray) -> np.ndarray:
        rows = np.atleast_2d(idx.astype(int))
        values = _side_means(open_payoff[rows], open_dir[rows])  # NaN for a resample with one side empty
        return values[0] if idx.ndim == 1 else values

    interval = stationary_bootstrap_ci(np.arange(len(open_payoff), dtype=float), seed=bootstrap_seed, stat=mu_sym_of,
                                       mean_block=bootstrap_block, n_resamples=bootstrap_resamples)
    threshold = r_open.draw_q95  # the 95th percentile of the sign-randomised draws
    by_year = {
        str(int(y)): {"opening": sides(open_payoff[years == y], open_dir[years == y]),
                      "shifted": sides(late_payoff[years == y], late_dir[years == y])}
        for y in np.unique(years)
    }
    beats_chance = r_open.observed > threshold
    beats_shifted = opening["mu_sym"] is not None and shifted["mu_sym"] is not None and opening["mu_sym"] > shifted["mu_sym"]

    def randomisation(r) -> dict[str, Any]:
        return {"observed": r.observed, "p_value": r.p_value, "draws": r.n_draws, "draws_left_one_side_empty": r.n_invalid,
                "draw_mean": r.draw_mean, "draw_sd": r.draw_sd, "draw_q95": r.draw_q95, "seed": seed}

    return {
        "n_sessions": int(len(open_payoff)),
        "opening_range": {**opening, "sign_randomisation": randomisation(r_open),
                          "mu_sym_bootstrap_ci": {"lo": interval.lo, "hi": interval.hi, "level": interval.level,
                                                  "resamples": interval.n_resamples, "mean_block": interval.mean_block,
                                                  "seed": interval.seed}},
        "shifted_range": {**shifted, "sign_randomisation": randomisation(r_late)},
        "difference": {"observed": r_diff.observed, "p_value_eager": r_diff.p_value, "draws": r_diff.n_draws, "seed": seed},
        "by_year": by_year,
        "lines": {"percentile": percentile, "beats_chance": bool(beats_chance), "beats_shifted": bool(beats_shifted)},
        "verdict": "pass" if beats_chance and beats_shifted else "fail",
        "costs": "zero: bar fills (model a), no spread, no fees",
    }


def run(repo_root: str | Path, *, rerun_reason: str | None = None, **preflight_options: Any) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(repo / "configs" / "partitions.yaml"), ledger)
    pf = preflight("R3", repo, ledger, rerun_reason=rerun_reason, **preflight_options)
    study = pf.study
    s = study["samples"]["development"]
    start, end = as_date(s["start"]), as_date(s["end"])
    partition_id, load_start = partition_start(guard, ROOT, start)

    data_root = repo / "data"
    bars = load_bars(ROOT, load_start, end, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open")
    calendar = load_calendar(repo / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_between(load_start, end, closed="both"))
    window = int(study["definitions"]["range_unit_window_sessions"])
    frame = session_frame(bars.select("ts_open", "instrument_id", "high", "low", "close"), calendar, window=window)
    book = FeatureBook(to_long(frame, root=ROOT, features=(RANGE_UNIT,)))
    with_unit = set(frame.filter(pl.col("range_unit").is_not_null())["session_date"].to_list())
    sessions = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet")
    chosen = eligible(sessions, start, end).filter(pl.col("session_date").is_in(list(with_unit)))
    infos = sessions_from_calendar(chosen)
    days = [i.session_date for i in infos]

    opening_rule, shifted_rule = study["definitions"]["opening_range"], study["controls"]["shifted_range"]
    instrument, open_ns = INSTRUMENTS[ROOT], {i.session_date: i.open_ns for i in infos}
    series = {}
    for name, rule in (("opening", opening_rule), ("shifted", shifted_rule)):
        runs = run_engine(partial(OrbStrategy, range_minutes=int(rule["range_minutes"]), range_start_minutes=int(rule["range_start_minutes"])),
                          BarFillModel(ROOT), bars, infos)
        trades = build_trades(runs, run_id=f"R3-{name}", instrument=instrument, features=book, open_ns=open_ns)
        series[name] = aligned(trades, days)

    sign, boot, r3 = study["controls"]["sign_randomisation"], study["inference"]["bootstrap"], study["readouts"]["r3"]
    result = placebo(
        *series["opening"], *series["shifted"], np.array([d.year for d in days]),
        draws=int(sign["draws"]), seed=int(sign["seed"]), percentile=float(r3["randomisation_percentile"]),
        bootstrap_seed=int(boot["seed"]), bootstrap_block=float(boot["mean_block_sessions"]), bootstrap_resamples=int(boot["resamples"]),
    )
    result.update(first_session=days[0].isoformat(), last_session=days[-1].isoformat())
    params = {"sample": {"root": ROOT, "start": start, "end": end, "partition": partition_id, "loaded_from": load_start},
              "window": window, "opening_range": opening_rule, "shifted_range": shifted_rule, "sign_randomisation": sign,
              "bootstrap": boot, "readout": r3}
    bars_build = read_build(data_root / "curated" / "bars_1m" / ROOT)
    trial_id = record(pf, ledger, repo, params=params, data_manifest_hash=bars_build["source_manifest_hash"], result=result)
    return {"trial_id": trial_id, "preflight": pf, "result": result}
