"""Readout R2: what do the study's two trades cost on the NQ quote year?

For every eligible session of the quote year, each rule goes through the engine three
times: bar fills without fees (the idealised trade), bar fills with fees, and quote
fills (model b) with fees. The cost of a round trip in index points is

    model b, fees        idealised gross minus model-b gross, plus fees   (the line's cost)
    model a, tick floor  half a tick a side, a tick more for a stop, plus fees
    model a, measured    half the measured spread of the half-hour, the same stop tick, plus fees

and no other treatment is reported (PREREGISTRATION.md section 6). No payoff is stored or
printed: only costs.

The two lines (section 9). R2 counts as a Pass if at least one passes (choice 23); the
trading claim of a rule whose line fails is withdrawn.
    opening range   mean cost under model b with fees below `share` times the development
                    gross mean of trial T0002
    close momentum  its mean payoff in R1's sample (RU, from R1's ledger row) times the
                    median range unit of the quote year, above its mean cost under model b
                    with fees
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from imom.backtest import build_trades, run as run_engine
from imom.core import INSTRUMENTS
from imom.costs import FeeSchedule, MeasuredSpread, TickFloor
from imom.data import SealGuard, load_bars, load_partitions, load_quotes, read_build
from imom.execution import BarFillModel, QuoteFillModel, SessionQuotes
from imom.features import FeatureBook
from imom.features.session import RANGE_UNIT, session_frame, to_long
from imom.ledger import Ledger
from imom.market import load_calendar
from imom.strategy import CloseMomentumStrategy, OrbStrategy, sessions_from_calendar

from .common import LABELS, ReadoutRefused, as_date, eligible, partition_start, preflight, record, runs_of

ROOT = "NQ"


def costs_per_trade(ideal: pl.DataFrame, b: pl.DataFrame, floor: pl.DataFrame, measured: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """One row per session that traded the same side under every treatment; and how many did not."""
    key = ["session_date", "side"]
    table = (
        ideal.select(*key, pl.col("gross_points").alias("ideal"))
        .join(b.select(*key, pl.col("gross_points").alias("b_gross"), pl.col("fee_points").alias("b_fees")), on=key, how="inner")
        .join(floor.select(*key, pl.col("cost_points").alias("cost_tick_floor")), on=key, how="inner")
        .join(measured.select(*key, pl.col("cost_points").alias("cost_measured")), on=key, how="inner")
        .with_columns((pl.col("ideal") - pl.col("b_gross") + pl.col("b_fees")).alias("cost_model_b"))
        .select("session_date", "side", "cost_model_b", "cost_tick_floor", "cost_measured")
        .sort("session_date")
    )
    sessions = set(ideal["session_date"]) | set(b["session_date"])
    return table, len(sessions) - table.height


def summary(costs: pl.DataFrame) -> dict[str, Any]:
    out: dict[str, Any] = {"n_trades": costs.height}
    for column in ("cost_model_b", "cost_tick_floor", "cost_measured"):
        v = costs[column].to_numpy()
        out[column.removeprefix("cost_")] = (
            {"mean": float(v.mean()), "median": float(np.median(v)), "p90": float(np.quantile(v, 0.9)), "max": float(v.max())} if len(v) else None
        )
    return out


def lines(orb: dict[str, Any], close: dict[str, Any], *, gross_mean_points: float, share: float, close_mean_ru: float | None,
          median_unit_points: float) -> dict[str, Any]:
    orb_cost = orb["model_b"]["mean"] if orb["model_b"] else None
    close_cost = close["model_b"]["mean"] if close["model_b"] else None
    orb_limit = share * gross_mean_points
    close_value = None if close_mean_ru is None else close_mean_ru * median_unit_points
    orb_pass = orb_cost is not None and orb_cost < orb_limit
    close_pass = close_cost is not None and close_value is not None and close_value > close_cost
    return {
        "opening_range": {"mean_cost_points": orb_cost, "limit_points": orb_limit, "gross_mean_points_dev": gross_mean_points,
                          "share": share, "verdict": "pass" if orb_pass else "fail"},
        "close_momentum": {"mean_cost_points": close_cost, "mean_payoff_ru_r1": close_mean_ru, "median_range_unit_points": median_unit_points,
                           "payoff_points_at_that_unit": close_value, "verdict": "pass" if close_pass else "fail"},
    }


def run(repo_root: str | Path, *, rerun_reason: str | None = None, **preflight_options: Any) -> dict[str, Any]:
    repo = Path(repo_root).resolve()
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(repo / "configs" / "partitions.yaml"), ledger)
    pf = preflight("R2", repo, ledger, rerun_reason=rerun_reason, **preflight_options)
    study = pf.study
    r2 = study["readouts"]["r2"]
    reference = [row for row in ledger.find("trial") if row.get("trial_id") == r2["gross_from_trial"]]
    if not reference:
        raise ReadoutRefused(f"trial {r2['gross_from_trial']} is not in the ledger")
    r1_rows = runs_of(ledger, LABELS["R1"])
    if not r1_rows:
        raise ReadoutRefused("R2 needs R1's ledger row (the close-momentum payoff of R1's sample): run R1 first")
    gross_mean_points = float(reference[0]["result"]["mean_points"])
    close_mean_ru = r1_rows[-1]["result"]["close_momentum"]["mean_ru"]

    data_root = repo / "data"
    q = study["samples"]["quotes"]
    start, end = as_date(q["start"]), as_date(q["end"])
    quotes_build = read_build(data_root / "curated" / "quotes_l1" / ROOT)
    partition_id, load_start = partition_start(guard, ROOT, start)
    bars = load_bars(ROOT, load_start, end, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open")
    calendar = load_calendar(repo / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_between(load_start, end, closed="both"))
    window = int(study["definitions"]["range_unit_window_sessions"])
    frame = session_frame(bars.select("ts_open", "instrument_id", "high", "low", "close"), calendar, window=window)
    feature = study["definitions"]["close_momentum"]["feature"]
    book = FeatureBook(to_long(frame, root=ROOT, features=(RANGE_UNIT, feature)))

    sessions = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet")
    chosen = eligible(sessions, start, end).filter(pl.col("session_date").cast(pl.String).is_in(sorted(quotes_build["files"])))
    infos = sessions_from_calendar(chosen)
    units = frame.filter(pl.col("session_date").is_in(chosen["session_date"].to_list()) & pl.col("range_unit").is_not_null())["range_unit"]
    median_unit = float(units.median())

    def load(day):
        return load_quotes(ROOT, day, day, purpose="dev", guard=guard, data_root=data_root).select(
            "ts_event", "price", "size", "bid_px", "ask_px").collect()

    instrument, fees = INSTRUMENTS[ROOT], FeeSchedule.load(repo / "configs" / "fees.yaml")
    cost_cfg = study["costs"]
    spread_summary = json.loads((data_root / "curated" / "cost_tables" / ROOT / "_build.json").read_text(encoding="utf-8"))["summary_full_sessions"]
    floor = TickFloor(half_spread_ticks=float(cost_cfg["tick_floor"]["half_spread_ticks"]), stop_extra_ticks=float(cost_cfg["tick_floor"]["stop_extra_ticks"]))
    measured = MeasuredSpread(spread_summary, column=cost_cfg["measured_spread"]["column"], stop_extra_ticks=float(cost_cfg["measured_spread"]["stop_extra_ticks"]))
    quotes = SessionQuotes(load, infos)
    orb_rule, close_rule = study["definitions"]["opening_range"], study["definitions"]["close_momentum"]

    def rule_costs(make, features):
        ideal = run_engine(make, BarFillModel(ROOT), bars, infos, features=features)
        with_fees = run_engine(make, BarFillModel(ROOT, fees), bars, infos, features=features)
        b = run_engine(make, QuoteFillModel(ROOT, quotes, fees), bars, infos, features=features)
        table = lambda runs, slip=None: build_trades(runs, run_id="R2", instrument=instrument, slippage=slip)  # noqa: E731
        return costs_per_trade(table(ideal), table(b), table(with_fees, floor), table(with_fees, measured))

    orb_costs, orb_unmatched = rule_costs(
        lambda: OrbStrategy(range_minutes=int(orb_rule["range_minutes"]), range_start_minutes=int(orb_rule["range_start_minutes"])), None)
    close_costs, close_unmatched = rule_costs(
        lambda: CloseMomentumStrategy(feature=feature, minutes_before_close=int(close_rule["minutes_before_close"])), book)

    orb, close = summary(orb_costs), summary(close_costs)
    orb["sessions_not_matched_across_treatments"], close["sessions_not_matched_across_treatments"] = orb_unmatched, close_unmatched
    verdicts = lines(orb, close, gross_mean_points=gross_mean_points, share=float(r2["opening_range_cost_share_of_gross_max"]),
                     close_mean_ru=close_mean_ru, median_unit_points=median_unit)
    result = {
        "n_sessions": len(infos), "first_session": infos[0].session_date.isoformat(), "last_session": infos[-1].session_date.isoformat(),
        "costs_points": {"opening_range": orb, "close_momentum": close},
        "lines": verdicts,
        # Choice 23: a Pass in the decision table if at least one line passes; the trading claim of a rule
        # whose line failed is withdrawn.
        "verdict": "pass" if any(v["verdict"] == "pass" for v in verdicts.values()) else "fail",
        "trading_claims_kept": [name for name, v in verdicts.items() if v["verdict"] == "pass"],
        "inputs": {"gross_from_trial": r2["gross_from_trial"], "close_momentum_from_trial": r1_rows[-1]["trial_id"]},
        "payoffs": "not computed or stored: costs only",
    }
    params = {"sample": {"root": ROOT, "start": start, "end": end, "partition": partition_id, "loaded_from": load_start},
              "window": window, "costs": cost_cfg, "readout": r2, "opening_range": orb_rule, "close_momentum": close_rule,
              "fees_checked_on": fees.checked_on}
    trial_id = record(pf, ledger, repo, params=params, data_manifest_hash=quotes_build["source_manifest_hash"], result=result)
    return {"trial_id": trial_id, "preflight": pf, "result": result}
