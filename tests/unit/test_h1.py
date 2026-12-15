"""Study H1 (PREREGISTRATION_H1.md): its arithmetic, its refusals, and a whole run on a synthetic repository
tagged prereg-h1-v1. No market data."""

import shutil
from datetime import date

import numpy as np
import polars as pl
import pytest
import statsmodels.api as sm
import yaml
from conftest import raw_frame
from test_readouts import CALENDAR, REPO, git, session_prices

from imom.data import build_bars_1m
from imom.features.session import session_frame
from imom.ledger import Ledger
from imom.market import build_sessions
from imom.readouts import ReadoutRefused
from imom.readouts import h1 as H1
from imom.readouts.r3 import sides
from imom.strategy import first_break_trades

CONFIG = yaml.safe_load((REPO / "configs" / "study_h1.yaml").read_text())


def series_with(effect, n=600, seed=1):
    rng = np.random.default_rng(seed)
    direction = (rng.integers(0, 2, n) * 2 - 1).astype(np.int8)
    direction[::10] = 0  # one session in ten has no trade
    payoff = np.where(direction != 0, effect + 0.6 * rng.standard_normal(n), 0.0)
    return payoff, direction


# ------------------------------------------------------------------ arithmetic

def test_mu_sym_t_equals_statsmodels_on_the_two_dummy_regression():
    payoff, direction = series_with(0.05)
    got = H1.mu_sym_test(payoff, direction)
    traded = direction != 0
    y, d = payoff[traded], direction[traded]
    design = np.column_stack([(d > 0), (d < 0)]).astype(float)
    ref = sm.OLS(y, design).fit(cov_type="HAC", cov_kwds={"maxlags": got["lag"], "use_correction": False})
    w = np.array([0.5, 0.5])
    se = float(np.sqrt(w @ ref.cov_params() @ w))
    assert got["mu_sym"] == pytest.approx(sides(payoff, direction)["mu_sym"], abs=1e-12)
    assert got["mu_sym"] == pytest.approx(float(w @ ref.params), abs=1e-12)
    assert got["t"] == pytest.approx(float(w @ ref.params) / se, rel=1e-9)
    assert got["n_trades"] == int(traded.sum()) and got["lag"] == int(np.floor(4 * (traded.sum() / 100) ** (2 / 9)))


def test_stability_by_hand():
    #            session:  1    2    3     4    5     6
    payoff = np.array([0.4, 0.2, -0.1, 0.3, -0.3, 0.1])
    direction = np.array([1, -1, 1, -1, 1, -1], dtype=np.int8)
    years = np.array([2010, 2010, 2011, 2011, 2012, 2012])
    got = H1.stability(payoff, direction, years, eras=3, eras_positive_min=2, max_year_share=0.5)
    # Eras of two sessions: mu_sym 0.3, 0.1, -0.1.
    assert got["era_mu_sym"] == pytest.approx([0.3, 0.1, -0.1]) and got["eras_positive"] == 2 and got["eras_ok"] is True
    # Sums 0.6, 0.2, -0.2 of a total 0.6: 2010 holds 100% of the total, so the year rule fails.
    assert got["summed_payoff"] == pytest.approx(0.6) and got["year_shares"]["2010"] == pytest.approx(1.0) and got["years_ok"] is False
    # A non-positive total fails the year rule outright.
    assert H1.stability(-payoff, direction, years, eras=3, eras_positive_min=2, max_year_share=0.5)["years_ok"] is False


def test_ranges_and_costs_by_hand():
    got = H1.ranges_check(0.06, {"15 minutes": 0.031, "60 minutes": 0.029}, min_ratio=0.5)
    assert got["ok"] == {"15 minutes": True, "60 minutes": False} and got["all_ok"] is False
    assert H1.ranges_check(-0.01, {"15 minutes": 0.05}, min_ratio=0.5)["all_ok"] is False
    payoff = np.array([0.10, 0.06, 0.0, 0.02])
    direction = np.array([1, -1, 0, 1], dtype=np.int8)
    units = np.array([50.0, 100.0, 80.0, 200.0])
    got = H1.net_of_costs(payoff, direction, units, cost_points=4.0, unit_at_measurement=200.0)
    # Gross: longs 0.10, 0.02 (mean 0.06); short 0.06; mu_sym 0.06. Volatility-scaled cost 4 / 200 = 0.02.
    assert got["cost_ru_volatility_scaled"] == pytest.approx(0.02) and got["mu_sym_net_volatility_scaled"] == pytest.approx(0.04)
    # Fixed in points: 4/50, 4/100, 4/200 = 0.08, 0.04, 0.02. Longs 0.02 and 0.00 (mean 0.01), short 0.02: mu_sym 0.015.
    assert got["mu_sym_net_fixed_points"] == pytest.approx(0.015) and got["median_range_unit_points"] == pytest.approx(100.0)


def small_config():
    config = yaml.safe_load(yaml.safe_dump(CONFIG))
    config["gates"]["g2"]["randomisation_draws"] = 499
    config["inference"]["bootstrap"]["resamples"] = 199
    return config


def test_evaluate_passes_a_strong_stable_effect_and_fails_a_one_sided_one():
    payoff, direction = series_with(0.12, n=900, seed=3)
    years = np.repeat([2010, 2011, 2012], 300)
    units = np.full(900, 50.0)
    strong = {"main": (payoff, direction), "r15": (payoff * 0.9, direction), "r60": (payoff * 0.8, direction),
              "shifted": series_with(0.0, n=900, seed=4)}
    got = H1.evaluate(strong, years, units, small_config(), cost_points=3.554, unit_at_measurement=291.25)
    assert got["gates"] == {"G1": True, "G2": True, "G3": True} and got["verdict"] == "pass"
    assert got["reported"]["costs"]["cost_ru_volatility_scaled"] == pytest.approx(3.554 / 291.25)
    # The same, but every short loses: G2 fails, so the study fails whatever the t says.
    lopsided = np.where(direction < 0, -0.05 + 0.6 * np.random.default_rng(5).standard_normal(900), payoff)
    weak = {**strong, "main": (lopsided, direction)}
    got = H1.evaluate(weak, years, units, small_config(), cost_points=3.554, unit_at_measurement=291.25)
    assert got["gates"]["G2"] is False and got["verdict"] == "fail"


# ------------------------------------------------------------------ refusals and a whole run

@pytest.fixture
def h1_repo(tmp_path, make_raw):
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True)
    for name in ("partitions.yaml", "sessions_xnys.csv"):
        shutil.copy(REPO / "configs" / name, repo / "configs" / name)
    config = small_config()
    config["status"] = "frozen"
    config["definitions"]["range_unit_window_sessions"] = 3
    (repo / "configs" / "study_h1.yaml").write_text(yaml.safe_dump(config, sort_keys=False))
    (repo / "PREREGISTRATION_H1.md").write_text("# Pre-registration H1\n\nSigned on the synthetic repository.\n")
    (repo / ".gitignore").write_text("/data/\n")
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    ledger.append("trial", {"trial_id": "T0005", "hypothesis": "R2 cost floor", "result": {
        "costs_points": {"opening_range": {"model_b": {"mean": 3.554}}}, "lines": {"close_momentum": {"median_range_unit_points": 291.25}}}})
    days = CALENDAR.filter(pl.col("session_date").is_between(date(2020, 10, 1), date(2021, 3, 31)))["session_date"].to_list()
    rows, _ = session_prices(days, np.random.default_rng(20261216), effect=0.0)
    data_root = repo / "data"
    build_bars_1m(make_raw({"bars.parquet": raw_frame(rows)}, name="bars"), data_root / "curated", root="NQ")
    structure = raw_frame(rows).select(pl.col("ts_event").alias("ts_open"), "instrument_id")
    (data_root / "curated" / "sessions").mkdir(parents=True)
    build_sessions(structure, CALENDAR, root="NQ").write_parquet(data_root / "curated" / "sessions" / "NQ.parquet")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "synthetic study H1")
    return repo, ledger


def test_refusals(h1_repo, tmp_path):
    repo, ledger = h1_repo
    with pytest.raises(ReadoutRefused, match="not tagged"):
        H1.run(repo)
    git(repo, "tag", "prereg-v1")  # the first study's tag does not open this one
    with pytest.raises(ReadoutRefused, match="prereg-h1-v1"):
        H1.run(repo)
    git(repo, "tag", "prereg-h1-v1")
    (repo / "PREREGISTRATION_H1.md").write_text("# Pre-registration H1\n\n**DRAFT. Not signed.**\n")
    with pytest.raises(ReadoutRefused, match="draft"):
        H1.run(repo)
    git(repo, "checkout", "--", "PREREGISTRATION_H1.md")
    (repo / "scratch.py").write_text("x = 1\n")
    with pytest.raises(ReadoutRefused, match="uncommitted"):
        H1.run(repo)
    assert [r["record"] for r in ledger.read()] == ["trial"]  # nothing written by a refusal


def test_a_whole_run_on_a_synthetic_repository(h1_repo):
    repo, ledger = h1_repo
    git(repo, "tag", "prereg-h1-v1")
    out = H1.run(repo)
    rows = ledger.read()
    assert [r["record"] for r in rows] == ["trial", "unseal", "access", "trial"]
    assert (rows[1]["partition"], rows[1]["hypothesis"], rows[1]["prereg_commit"]) == ("nq_presample", "H1", out["preflight"].tag_commit)
    assert rows[2]["end"] == "2021-12-31" and rows[3]["kind"] == "confirmatory" and rows[3]["trial_id"] == "T0002"  # numbered after the one trial row already there
    r = out["result"]
    assert set(r["gates"]) == {"G1", "G2", "G3"} and r["verdict"] in ("pass", "fail")

    # mu_sym equals the one built from the vectorised reference rule and a range unit from the feature code.
    bars = pl.read_parquet(sorted((repo / "data" / "curated" / "bars_1m" / "NQ").glob("*.parquet")))
    frame = session_frame(bars.select("ts_open", "instrument_id", "high", "low", "close"),
                          CALENDAR.filter(pl.col("session_date").is_between(date(2010, 6, 6), date(2021, 12, 31))), window=3)
    units = dict(frame.filter(pl.col("range_unit").is_not_null()).select("session_date", "range_unit").iter_rows())
    sessions = pl.read_parquet(repo / "data" / "curated" / "sessions" / "NQ.parquet").filter(
        ~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch") & pl.col("session_date").is_in(list(units)))
    reference = first_break_trades(bars, sessions).filter(pl.col("outcome").is_in(["long", "short"]))
    payoff = np.array([row["payoff_points"] / units[row["session_date"]] for row in reference.iter_rows(named=True)])
    long = (reference["outcome"] == "long").to_numpy()
    assert r["n_sessions"] == sessions.height and r["test"]["n_trades"] == reference.height
    assert r["test"]["mu_sym"] == pytest.approx(0.5 * (payoff[long].mean() + payoff[~long].mean()), abs=1e-9)
    fixed = payoff - 3.554 / np.array([units[d] for d in reference["session_date"].to_list()])
    assert r["reported"]["costs"]["mu_sym_net_fixed_points"] == pytest.approx(0.5 * (fixed[long].mean() + fixed[~long].mean()), abs=1e-9)
    assert set(r["ranges"]["mu_sym"]) == {"15 minutes", "60 minutes"} and "VERDICT" in "\n".join(H1.report(out))

    with pytest.raises(ReadoutRefused, match="already ran as T0002"):
        H1.run(repo)
    again = H1.run(repo, rerun_reason="test of the rerun path")
    assert again["trial_id"] == "T0003" and len(ledger.find("unseal")) == 1 and again["result"]["test"] == r["test"]
