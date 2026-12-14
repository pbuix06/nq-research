"""The three readouts (PREREGISTRATION.md section 9): their arithmetic, their refusals, and a whole
run on a synthetic repository, tagged like the real one. No market data."""

import json
import shutil
import subprocess
from datetime import date, timedelta

import numpy as np
import polars as pl
import pytest
import yaml
from conftest import legacy_tbbo_frame, raw_frame

from imom.data import build_bars_1m, build_quotes_l1
from imom.features.session import session_frame
from imom.ledger import Ledger
from imom.market import build_sessions, load_calendar
from imom.readouts import LABELS, ReadoutRefused, preflight, report
from imom.readouts import r1 as R1
from imom.readouts import r2 as R2
from imom.readouts import r3 as R3
from imom.strategy import first_break_trades

from test_study_config import REPO

CALENDAR = load_calendar(REPO / "configs" / "sessions_xnys.csv")


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


# ------------------------------------------------------------------ R1 arithmetic

def frame_of(x, y, start=date(2015, 1, 5)):
    return pl.DataFrame({"session_date": [start + timedelta(days=i) for i in range(len(x))], "r_rod": x, "r_lh": y})


OPTIONS = dict(pass_t=2.0, shuffle_p=0.05, draws=199, shuffle_seed=1, bootstrap_seed=2, bootstrap_block=10.0, bootstrap_resamples=199)


def test_r1_finds_a_planted_slope_and_reports_the_close_momentum_payoff():
    rng = np.random.default_rng(1)
    x = rng.standard_normal(400)
    y = 0.3 * x + rng.standard_normal(400)
    got = R1.positive_control(frame_of(x, y), **OPTIONS)
    assert got["n"] == 400 and got["verdict"] == "pass"
    assert got["beta"] == pytest.approx(np.polyfit(x, y, 1)[0], abs=1e-12)
    assert got["beta_bootstrap_ci"]["lo"] < got["beta"] < got["beta_bootstrap_ci"]["hi"]
    assert got["shuffled_predictor"]["p_value"] <= 0.01 and got["t"] > 4
    assert got["close_momentum"] == {"n_trades": 400, "mean_ru": pytest.approx(float(np.mean(np.sign(x) * y)), abs=1e-12)}


def test_r1_fails_without_a_slope_and_has_no_grey_zone():
    rng = np.random.default_rng(2)
    x = rng.standard_normal(300)
    y = rng.standard_normal(300)
    design = np.column_stack([np.ones(300), x])
    y = y - design @ np.linalg.lstsq(design, y, rcond=None)[0]  # exactly no slope
    got = R1.positive_control(frame_of(x, y), **OPTIONS)
    assert abs(got["t"]) < 1e-6 and got["verdict"] == "fail"
    # No grey zone: a slope with t between 1 and 2 is a fail like any other.
    middling = R1.positive_control(frame_of(x, y + 0.07 * x), **OPTIONS)
    assert 1.0 < middling["t"] < 2.0 and middling["verdict"] == "fail"
    # A session without a trade for close momentum: r_ROD exactly zero.
    x[0] = 0.0
    assert R1.positive_control(frame_of(x, y), **OPTIONS)["close_momentum"]["n_trades"] == 299
    with pytest.raises(ValueError):
        R1.positive_control(frame_of(x[:20], y[:20]), **OPTIONS)


# ------------------------------------------------------------------ R3 arithmetic

def test_r3_by_hand():
    #   session:        1     2     3     4     5     6
    open_payoff = np.array([0.5, -0.2, 0.3, 0.1, 0.0, 0.4])
    open_dir = np.array([1, 1, -1, -1, 0, 1], dtype=np.int8)
    late_payoff = np.array([0.1, 0.0, -0.1, 0.2, 0.3, 0.0])
    late_dir = np.array([-1, 0, 1, -1, 1, 0], dtype=np.int8)
    years = np.array([2022, 2022, 2022, 2023, 2023, 2023])
    got = R3.placebo(open_payoff, open_dir, late_payoff, late_dir, years, draws=999, seed=3, percentile=95,
                     bootstrap_seed=4, bootstrap_block=2.0, bootstrap_resamples=199)
    o, s = got["opening_range"], got["shifted_range"]
    # Opening: longs 0.5, -0.2, 0.4 (mean 0.2333); shorts 0.3, 0.1 (mean 0.2); mu_sym 0.21667.
    assert (o["n_trades"], o["n_long"], o["n_short"]) == (5, 3, 2)
    assert o["mean_long"] == pytest.approx(0.7 / 3) and o["mean_short"] == pytest.approx(0.2) and o["mu_sym"] == pytest.approx(0.5 * (0.7 / 3 + 0.2))
    # Shifted: longs -0.1, 0.3 (mean 0.1); shorts 0.1, 0.2 (mean 0.15); mu_sym 0.125.
    assert s["mu_sym"] == pytest.approx(0.125) and got["difference"]["observed"] == pytest.approx(o["mu_sym"] - 0.125)
    assert got["lines"]["beats_shifted"] is True
    assert got["lines"]["beats_chance"] == (o["sign_randomisation"]["observed"] > o["sign_randomisation"]["draw_q95"])
    assert got["verdict"] == ("pass" if got["lines"]["beats_chance"] else "fail")
    # By year: 2022 has longs 0.5, -0.2 and short 0.3; 2023 has only a short and a long.
    assert got["by_year"]["2022"]["opening"]["mu_sym"] == pytest.approx(0.5 * (0.15 + 0.3))
    assert got["by_year"]["2023"]["shifted"]["mu_sym"] == pytest.approx(0.5 * (0.3 + 0.2))
    with pytest.raises(ValueError, match="95"):
        R3.placebo(open_payoff, open_dir, late_payoff, late_dir, years, draws=9, seed=3, percentile=90,
                   bootstrap_seed=4, bootstrap_block=2.0, bootstrap_resamples=9)


# ------------------------------------------------------------------ R2 arithmetic

def trades(rows, **extra):
    return pl.DataFrame({"session_date": [r[0] for r in rows], "side": [r[1] for r in rows],
                         **{k: [r[2] for r in rows] for k in extra.values()}})


def test_r2_costs_and_lines_by_hand():
    d1, d2, d3 = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3)
    ideal = pl.DataFrame({"session_date": [d1, d2, d3], "side": ["long", "short", "long"], "gross_points": [10.0, -4.0, 2.0]})
    # Model b: worse by 3 and 1 points, fees 0.224; on d3 it took the other side, so d3 is left out and counted.
    b = pl.DataFrame({"session_date": [d1, d2, d3], "side": ["long", "short", "short"], "gross_points": [7.0, -5.0, 1.0],
                      "fee_points": [0.224, 0.224, 0.224]})
    floor = pl.DataFrame({"session_date": [d1, d2, d3], "side": ["long", "short", "long"], "cost_points": [0.724] * 3})
    measured = pl.DataFrame({"session_date": [d1, d2, d3], "side": ["long", "short", "long"], "cost_points": [0.974] * 3})
    costs, unmatched = R2.costs_per_trade(ideal, b, floor, measured)
    assert unmatched == 1 and costs["session_date"].to_list() == [d1, d2]
    assert costs["cost_model_b"].to_list() == pytest.approx([3.224, 1.224])
    s = R2.summary(costs)
    assert s["n_trades"] == 2 and s["model_b"]["mean"] == pytest.approx(2.224) and s["tick_floor"]["mean"] == pytest.approx(0.724)
    out = R2.lines(s, s, gross_mean_points=13.63, share=0.40, close_mean_ru=0.01, median_unit_points=250.0)
    assert out["opening_range"]["limit_points"] == pytest.approx(5.452) and out["opening_range"]["verdict"] == "pass"
    assert out["close_momentum"]["payoff_points_at_that_unit"] == pytest.approx(2.5) and out["close_momentum"]["verdict"] == "pass"
    out = R2.lines(s, s, gross_mean_points=5.0, share=0.40, close_mean_ru=0.008, median_unit_points=250.0)
    assert out["opening_range"]["verdict"] == "fail" and out["close_momentum"]["verdict"] == "fail"  # 2.224 >= 2.0 and 2.0 < 2.224
    assert R2.summary(costs.head(0))["model_b"] is None


# ------------------------------------------------------------------ refusals

def small_repo(tmp_path, *, draft=False, status="frozen"):
    repo = tmp_path / "small"
    (repo / "configs").mkdir(parents=True)
    (repo / "PREREGISTRATION.md").write_text("# Pre-registration\n\n" + ("**DRAFT. Not signed.**\n" if draft else "Signed.\n"))
    study = yaml.safe_load((REPO / "configs" / "study.yaml").read_text())
    (repo / "configs" / "study.yaml").write_text(yaml.safe_dump({**study, "status": status}))
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "start")
    return repo


def test_preflight_refuses_each_missing_condition(tmp_path):
    repo = small_repo(tmp_path)
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    with pytest.raises(ReadoutRefused, match="not tagged"):
        preflight("R1", repo, ledger)
    git(repo, "tag", "prereg-v1")
    got = preflight("R1", repo, ledger)
    assert got.at_tag and got.label == LABELS["R1"] and got.rerun_of is None and got.study["status"] == "frozen"
    # Changes to the ledger are allowed; any other change is not.
    ledger.append("note", {"text": "a ledger row"})
    assert preflight("R3", repo, ledger).at_tag
    (repo / "scratch.py").write_text("x = 1\n")
    with pytest.raises(ReadoutRefused, match="uncommitted"):
        preflight("R3", repo, ledger)
    (repo / "scratch.py").unlink()
    with pytest.raises(ValueError):
        preflight("R4", repo, ledger)
    for kwargs, match in ((dict(draft=True), "draft"), (dict(status="proposed"), "frozen")):
        other = small_repo(tmp_path / match, **kwargs)
        git(other, "tag", "prereg-v1")
        with pytest.raises(ReadoutRefused, match=match):
            preflight("R2", other, Ledger(other / "TRIAL_LEDGER.jsonl"))


# ------------------------------------------------------------------ a whole run on a synthetic repository

def session_prices(days, rng, effect):
    """Minute closes per session: a straight line from the previous close to P(15:30), then on to P(16:00).

    P(16:00) - P(15:30) = effect x (P(15:30) - previous close) + noise. Prices on the 0.25 grid.
    """
    rows, marks, last = [], {}, 1000.0
    calendar = CALENDAR.filter(pl.col("session_date").is_in(days)).sort("session_date")
    for s in calendar.iter_rows(named=True):
        n = int((s["rth_close_ts"] - s["rth_open_ts"]).total_seconds() // 60)
        move = float(rng.normal(0, 20))
        p1530 = last + move
        p1600 = p1530 + effect * move + float(rng.normal(0, 5))
        if s["is_early_close"]:
            path = [last + (k + 1) / n * (p1600 - last) for k in range(n)]
        else:
            path = [last + (k + 1) / 360 * move for k in range(360)] + [p1530 + (k + 1) / 30 * (p1600 - p1530) for k in range(30)]
        path = [round(p * 4) / 4 for p in path]
        rows.append(((s["rth_open_ts"] - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"), 9, last))
        for k, p in enumerate(path):
            rows.append(((s["rth_open_ts"] + timedelta(minutes=k)).strftime("%Y-%m-%d %H:%M"), 9, p))
        marks[s["session_date"]] = {"prev": last, "closes": path, "early": s["is_early_close"]}
        last = path[-1]
    return rows, marks


@pytest.fixture
def study_repo(tmp_path, make_raw):
    repo = tmp_path / "repo"
    (repo / "configs").mkdir(parents=True)
    for name in ("partitions.yaml", "fees.yaml", "sessions_xnys.csv"):
        shutil.copy(REPO / "configs" / name, repo / "configs" / name)
    study = yaml.safe_load((REPO / "configs" / "study.yaml").read_text())
    study["status"] = "frozen"
    study["definitions"]["range_unit_window_sessions"] = 3
    study["inference"]["bootstrap"]["resamples"] = 199
    for control in ("sign_randomisation", "shuffled_predictor"):
        study["controls"][control]["draws"] = 199
    (repo / "configs" / "study.yaml").write_text(yaml.safe_dump(study, sort_keys=False))
    (repo / "PREREGISTRATION.md").write_text("# Pre-registration\n\nSigned on the synthetic repository.\n")
    (repo / ".gitignore").write_text("/data/\n")
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    ledger.append("trial", {"trial_id": "T0001", "hypothesis": "H1 development run (october)", "result": {"mean_points": 13.90}})
    ledger.append("trial", {"trial_id": "T0002", "hypothesis": "H1 development run (study)", "result": {"mean_points": 13.63}})

    rng = np.random.default_rng(20261214)
    sealed_days = CALENDAR.filter(pl.col("session_date").is_between(date(2020, 10, 1), date(2020, 12, 31)))["session_date"].to_list()
    dev_days = CALENDAR.filter(pl.col("session_date").is_between(date(2026, 4, 1), date(2026, 6, 23)))["session_date"].to_list()
    sealed_rows, sealed_marks = session_prices(sealed_days, rng, effect=0.5)
    dev_rows, dev_marks = session_prices(dev_days, rng, effect=0.0)
    data_root = repo / "data"
    build_bars_1m(make_raw({"bars.parquet": raw_frame(sealed_rows + dev_rows)}, name="bars"), data_root / "curated", root="NQ")
    structure = pl.concat([raw_frame(sealed_rows), raw_frame(dev_rows)]).select(pl.col("ts_event").alias("ts_open"), "instrument_id")
    sessions = build_sessions(structure, CALENDAR, root="NQ")
    (data_root / "curated" / "sessions").mkdir(parents=True)
    sessions.write_parquet(data_root / "curated" / "sessions" / "NQ.parquet")

    quote_days = dev_days[-4:]
    files = {}  # three trades a minute that match the bar: its low at :10, its high at :30, its close at :50
    for day in quote_days:
        s = CALENDAR.filter(pl.col("session_date") == day).row(0, named=True)
        records = []
        for k, c in enumerate(dev_marks[day]["closes"]):
            t = s["rth_open_ts"] + timedelta(minutes=k)
            stamp = lambda sec: (t + timedelta(seconds=sec)).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            records += [(stamp(10), c - 1, 1, "S", c - 1, c - 0.75, 3, 3), (stamp(30), c + 1, 1, "B", c + 0.75, c + 1, 3, 3),
                        (stamp(50), c, 1, "B", c - 0.25, c, 3, 3)]
        files[f"{day.isoformat()}.parquet"] = legacy_tbbo_frame(records)
    build_quotes_l1(make_raw(files, name="tbbo"), data_root / "curated", root="NQ")
    buckets = [f"{h:02d}:{m:02d}" for h in range(9, 16) for m in (0, 30) if (h, m) >= (9, 30)]
    (data_root / "curated" / "cost_tables" / "NQ").mkdir(parents=True)
    (data_root / "curated" / "cost_tables" / "NQ" / "_build.json").write_text(json.dumps(
        {"summary_full_sessions": [{"bucket": b, "spread_ticks": 2.0, "spread_ticks_by_second": 2.0} for b in buckets]}))

    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "synthetic study")
    return {"repo": repo, "ledger": ledger, "sealed": sealed_marks, "dev": dev_marks, "quote_days": quote_days}


def independent_r1(marks, window):
    """r_ROD and r_LH from the generated prices, without the feature code."""
    days, rows, ranges = sorted(marks), [], []
    for i, day in enumerate(days):
        m = marks[day]
        counting = not m["early"]
        unit = float(np.median(ranges[-window:])) if len(ranges) >= window else None
        previous = marks[days[i - 1]] if i else None
        if counting and unit is not None and previous is not None and not previous["early"]:
            p1530, p1600 = m["closes"][359], m["closes"][389]
            rows.append(((p1530 - previous["closes"][-1]) / unit, (p1600 - p1530) / unit))
        if counting:
            ranges.append(max(m["closes"]) - min(m["closes"]) + 2.0)
    return np.array(rows)


def test_the_three_readouts_on_a_synthetic_repository(study_repo):
    repo, ledger = study_repo["repo"], study_repo["ledger"]
    before = ledger.read()
    for readout in (R1, R2, R3):
        with pytest.raises(ReadoutRefused, match="not tagged"):
            readout.run(repo)
    assert ledger.read() == before  # a refusal writes nothing
    git(repo, "tag", "prereg-v1")
    with pytest.raises(ReadoutRefused, match="run R1 first"):
        R2.run(repo)

    # R1: the unseal row comes first, then access to the pre-sample only up to the H2a end, then the trial row.
    one = R1.run(repo)
    rows = ledger.read()[len(before):]
    assert [r["record"] for r in rows] == ["unseal", "access", "trial"]
    assert (rows[0]["partition"], rows[0]["hypothesis"]) == ("nq_presample", "H2a")
    assert rows[1]["end"] == "2020-12-31"
    trial = rows[2]
    assert (trial["trial_id"], trial["kind"], trial["hypothesis"]) == ("T0003", "confirmatory", LABELS["R1"])
    assert trial["result"]["run_at_tag_commit"] is True and trial["result"]["preregistration_tag_commit"] == one["preflight"].tag_commit
    expected = independent_r1(study_repo["sealed"], 3)
    r = one["result"]
    assert r["n"] == len(expected)
    assert r["beta"] == pytest.approx(np.polyfit(expected[:, 0], expected[:, 1], 1)[0], abs=1e-9)
    assert r["close_momentum"]["mean_ru"] == pytest.approx(float(np.mean(np.sign(expected[:, 0]) * expected[:, 1])), abs=1e-9)
    assert r["verdict"] == "pass" and 0.3 < r["beta"] < 0.7
    assert "VERDICT: PASS" in "\n".join(report.r1(one))

    # Once only: a second run needs a reason, is a new trial, and does not unseal again.
    with pytest.raises(ReadoutRefused, match="already ran as T0003"):
        R1.run(repo)
    again = R1.run(repo, rerun_reason="test of the rerun path")
    assert again["trial_id"] == "T0004" and again["preflight"].rerun_of == "T0003"
    assert len(ledger.find("unseal")) == 1 and again["result"]["beta"] == r["beta"]

    # R2: costs only, with the exact tick-floor and measured-spread figures of a 2-tick spread and 2.24 dollars a side.
    two = R2.run(repo)
    c = two["result"]["costs_points"]
    assert two["trial_id"] == "T0005" and ledger.find("trial")[-1]["kind"] == "exploratory"
    assert two["result"]["n_sessions"] == len(study_repo["quote_days"])
    assert c["opening_range"]["n_trades"] >= 1 and c["close_momentum"]["n_trades"] >= 1
    assert c["opening_range"]["tick_floor"]["mean"] == pytest.approx(2 * 0.25 + 0.224)
    assert c["opening_range"]["measured"]["mean"] == pytest.approx(3 * 0.25 + 0.224)
    assert c["close_momentum"]["tick_floor"]["mean"] == pytest.approx(1 * 0.25 + 0.224)
    assert c["close_momentum"]["measured"]["mean"] == pytest.approx(2 * 0.25 + 0.224)
    assert c["opening_range"]["model_b"]["mean"] >= 0.224 and c["close_momentum"]["model_b"]["mean"] >= 0.224
    lines = two["result"]["lines"]
    assert lines["opening_range"]["limit_points"] == pytest.approx(0.40 * 13.63)
    assert lines["close_momentum"]["mean_payoff_ru_r1"] == again["result"]["close_momentum"]["mean_ru"]
    assert two["result"]["inputs"] == {"gross_from_trial": "T0002", "close_momentum_from_trial": "T0004"}
    assert not any("gross" in key for key in c["opening_range"]) and "VERDICT" in "\n".join(report.r2(two))
    kept = [name for name, line in lines.items() if line["verdict"] == "pass"]
    assert two["result"]["trading_claims_kept"] == kept and two["result"]["verdict"] == ("pass" if kept else "fail")

    # R3: the opening rule's mu_sym equals the one built from the vectorised reference rule.
    three = R3.run(repo)
    r = three["result"]
    assert three["trial_id"] == "T0006" and r["costs"].startswith("zero")
    data = repo / "data"
    bars = pl.read_parquet(sorted((data / "curated" / "bars_1m" / "NQ").glob("*.parquet"))).filter(pl.col("trade_date") >= date(2022, 1, 1))
    frame = session_frame(bars.select("ts_open", "instrument_id", "high", "low", "close"),
                          CALENDAR.filter(pl.col("session_date").is_between(date(2022, 1, 1), date(2026, 6, 23))), window=3)
    sessions = pl.read_parquet(data / "curated" / "sessions" / "NQ.parquet").filter(
        (pl.col("session_date") >= date(2022, 1, 2)) & ~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch"))
    units = dict(frame.filter(pl.col("range_unit").is_not_null()).select("session_date", "range_unit").iter_rows())
    sessions = sessions.filter(pl.col("session_date").is_in(list(units)))
    reference = first_break_trades(bars, sessions).filter(pl.col("outcome").is_in(["long", "short"]))
    payoff = np.array([row["payoff_points"] / units[row["session_date"]] for row in reference.iter_rows(named=True)])
    long = (reference["outcome"] == "long").to_numpy()
    assert r["n_sessions"] == sessions.height and r["opening_range"]["n_trades"] == reference.height
    assert r["opening_range"]["mu_sym"] == pytest.approx(0.5 * (payoff[long].mean() + payoff[~long].mean()), abs=1e-9)
    assert r["verdict"] in ("pass", "fail") and "VERDICT" in "\n".join(report.r3(three))
    assert ledger.verify() == len(ledger.read())
