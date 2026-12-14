"""Readout R1: does the published close effect appear in the NQ bars of 2010-2020? (H2a)

Regression of r_LH on r_ROD with Newey-West errors, the shuffled-predictor control, and a
stationary-bootstrap interval for the slope. Pass needs all three of: slope above zero,
its t at least `pass_t`, and the shuffle p-value at most `shuffle_p`. Anything else is a
fail (PREREGISTRATION.md section 9, choice 20).

Also computed, because readout R2 needs it: the mean payoff of the close-momentum rule
on the same sessions, in range units (sign of r_ROD times r_LH).

This is the only readout that opens sealed data. It writes the `unseal` row for
(the pre-sample partition, H2a) before loading, and loads nothing after the H2a end date.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from imom.data import SealGuard, load_bars, load_partitions, read_build
from imom.features.session import session_frame
from imom.ledger import Ledger
from imom.market import load_calendar
from imom.stats import newey_west_lag, normal_sf, ols_hac, shuffled_predictor, stationary_bootstrap_ci

from .common import as_date, partition_start, preflight, record

ROOT = "NQ"
HYPOTHESIS = "H2a"


def sample(bars: pl.DataFrame, calendar: pl.DataFrame, sessions: pl.DataFrame, *, start, end, window: int) -> pl.DataFrame:
    """One row per H2a observation: session_date, r_rod, r_lh (section 3 of the pre-registration).

    `bars` and `calendar` run from the first date of the partition, so that the range unit
    starts where the partition does. Observations are kept from `start` to `end`.
    """
    frame = session_frame(bars, calendar, window=window)
    rolls = sessions.select("session_date", "is_roll_switch")
    return (
        frame.join(rolls, on="session_date", how="left")
        .filter(
            pl.col("session_date").is_between(start, end, closed="both")
            & pl.col("counts_for_range") & ~pl.col("is_roll_switch").fill_null(True)
            & pl.col("range_unit").is_not_null() & pl.col("r_rod").is_not_null() & pl.col("r_lh").is_not_null()
        )
        .select("session_date", "r_rod", "r_lh")
        .sort("session_date")
    )


def positive_control(
    table: pl.DataFrame, *, pass_t: float, shuffle_p: float, draws: int, shuffle_seed: int,
    bootstrap_seed: int, bootstrap_block: float, bootstrap_resamples: int,
) -> dict[str, Any]:
    y, x = table["r_lh"].to_numpy().astype(float), table["r_rod"].to_numpy().astype(float)
    years = table["session_date"].dt.year().to_numpy()
    n = len(y)
    if n < 30:
        raise ValueError(f"only {n} observations")
    design = np.column_stack([np.ones(n), x])
    lag = newey_west_lag(n)
    fit = ols_hac(y, design, lag=lag)
    beta, se, t = float(fit.params[1]), float(fit.se[1]), float(fit.t[1])
    other_lags = {"half": max(lag // 2, 1), "double": 2 * lag}
    shuffle = shuffled_predictor(y, x, years, n_draws=draws, seed=shuffle_seed)

    def slope(idx: np.ndarray) -> np.ndarray:
        rows = idx.astype(int)
        xs, ys = x[rows], y[rows]
        xc = xs - xs.mean(axis=-1, keepdims=True)
        return (xc * (ys - ys.mean(axis=-1, keepdims=True))).sum(axis=-1) / (xc**2).sum(axis=-1)

    interval = stationary_bootstrap_ci(np.arange(n, dtype=float), seed=bootstrap_seed, stat=slope,
                                       mean_block=bootstrap_block, n_resamples=bootstrap_resamples)
    side = np.sign(x)
    traded = side != 0
    passed = beta > 0 and t >= pass_t and shuffle.p_value <= shuffle_p
    return {
        "n": n,
        "first_session": table["session_date"].min().isoformat(),
        "last_session": table["session_date"].max().isoformat(),
        "alpha": float(fit.params[0]),
        "beta": beta, "se": se, "t": t, "p_one_sided": float(normal_sf(t)), "newey_west_lag": lag,
        "t_other_lags": {name: float(ols_hac(y, design, lag=k).t[1]) for name, k in other_lags.items()},
        "r_squared": float(1 - (fit.resid @ fit.resid) / ((y - y.mean()) @ (y - y.mean()))),
        "beta_bootstrap_ci": {"lo": interval.lo, "hi": interval.hi, "level": interval.level, "resamples": interval.n_resamples,
                              "mean_block": interval.mean_block, "seed": interval.seed},
        "shuffled_predictor": {"p_value": shuffle.p_value, "t_hc3": shuffle.t, "draws": shuffle.n_draws, "seed": shuffle_seed,
                               "shuffled_slope_mean": shuffle.shuffled_slope_mean, "shuffled_slope_sd": shuffle.shuffled_slope_sd},
        "close_momentum": {"n_trades": int(traded.sum()), "mean_ru": float((side * y)[traded].mean()) if traded.any() else None},
        "lines": {"pass_t": pass_t, "shuffle_p": shuffle_p},
        "verdict": "pass" if passed else "fail",
        "costs": "none: returns, no trading",
    }


def run(repo_root: str | Path, *, rerun_reason: str | None = None, **preflight_options: Any) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(repo / "configs" / "partitions.yaml"), ledger)
    pf = preflight("R1", repo, ledger, rerun_reason=rerun_reason, **preflight_options)
    study = pf.study
    s = study["samples"][HYPOTHESIS]
    start, end = as_date(s["start"]), as_date(s["end"])
    partition_id, load_start = partition_start(guard, ROOT, start)
    already = {(row["partition"], row["hypothesis"]) for row in ledger.find("unseal")}
    if (partition_id, HYPOTHESIS) not in already:
        guard.unseal(partition_id=partition_id, hypothesis=HYPOTHESIS, prereg_commit=pf.tag_commit,
                     reason="readout R1, PREREGISTRATION.md section 9")

    data_root = repo / "data"
    bars = (load_bars(ROOT, load_start, end, purpose="confirm", guard=guard, data_root=data_root, hypothesis=HYPOTHESIS)
            .select("ts_open", "instrument_id", "high", "low", "close").collect())
    calendar = load_calendar(repo / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_between(load_start, end, closed="both"))
    sessions = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet")
    window = int(study["definitions"]["range_unit_window_sessions"])
    table = sample(bars, calendar, sessions, start=start, end=end, window=window)

    r1, shuffle, boot = study["readouts"]["r1"], study["controls"]["shuffled_predictor"], study["inference"]["bootstrap"]
    result = positive_control(
        table, pass_t=float(r1["pass_t"]), shuffle_p=float(r1["shuffle_p"]), draws=int(shuffle["draws"]),
        shuffle_seed=int(shuffle["seed"]), bootstrap_seed=int(boot["seed"]), bootstrap_block=float(boot["mean_block_sessions"]),
        bootstrap_resamples=int(boot["resamples"]),
    )
    params = {"sample": {"root": ROOT, "start": start, "end": end, "partition": partition_id, "loaded_from": load_start},
              "window": window, "readout": r1, "shuffled_predictor": shuffle, "bootstrap": boot}
    bars_build = read_build(data_root / "curated" / "bars_1m" / ROOT)
    trial_id = record(pf, ledger, repo, params=params, data_manifest_hash=bars_build["source_manifest_hash"], result=result)
    return {"trial_id": trial_id, "preflight": pf, "result": result}
