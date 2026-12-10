import importlib.util
import json
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "inventory_legacy_trials.py"
spec = importlib.util.spec_from_file_location("inventory_legacy_trials", SCRIPT)
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)


@pytest.mark.parametrize(
    ("name", "has_metrics", "expected"),
    [
        ("ivb_LOCKED_rr3_highcost_dist_0p05", True, "config"),
        ("ivb_best_rr_2.25", True, "config"),
        ("failed_breakout_reversal_v1", True, "config"),
        ("ivb_cost_veryhigh_rr_3.0", True, "cost_variant"),
        ("ivb_coststress_rr_2.5_slip_4", True, "cost_variant"),
        ("year_2024_rr_3.0_cost_high", True, "split"),
        ("train_2022_2024_maxrisk_75", True, "split"),
        ("test_2025_2026_maxrisk_50", True, "split"),
        ("ivb_REGRESSION_CHECK", True, "not_a_trial"),
        ("auction_state", False, "study"),
    ],
)
def test_result_folders_are_classified_by_name(name, has_metrics, expected):
    assert inv.classify_result_folder(name, has_metrics)[0] == expected


def test_inventory_from_a_miniature_legacy_tree(tmp_path):
    results = tmp_path / "order-flow" / "research_results"
    for name, sharpe in (("ivb_best_rr_2.0", 1.2), ("year_2022_maxrisk_50", 6.5)):
        (results / name).mkdir(parents=True)
        metrics = {
            "total_trades": 10,
            "average_net_pnl": 3.14159,
            "win_rate": 0.5,
            "sharpe_daily": sharpe,
            "by_setup_family": {"continuation": {}},
            "performance_by_day": {"2022-01-04": {}, "2022-01-03": {}},
        }
        (results / name / "ivb_metrics.json").write_text(json.dumps(metrics))
    (results / "auction_state").mkdir()

    trials = tmp_path / "mid-frequency-trading-bot" / "trials"
    trials.mkdir(parents=True)
    (trials / "trials.csv").write_text(
        "trial_id,date,strategy,asset_universe,params_json,data_window,is_sharpe,oos_sharpe,max_dd,turnover,"
        "n_trials_so_far,notes,git_commit\n"
        "T0001,2026-05-01,DailyMomentum,[],{},2015:2020,0.5,,,,1,,abc\n"
        "T0052,2026-06-04,IntradayORBreakout,[],{},2020-07:2023-06,0.43,,,,52,,abc\n"
        "T0055,2026-06-05,IntradayAfternoonContinuation,[],{},2020-07:2023-06,0.38,,,,55,,abc\n"
    )
    phase = tmp_path / "nasdaq-futures-scalping" / "data"
    phase.mkdir(parents=True)
    (phase / "_phase1_trials.jsonl").write_text('{"signal": "delta"}\n{"signal": "delta"}\n{"signal": "momentum"}\n')
    manual = tmp_path / "manual.yaml"
    manual.write_text(
        "version: 1\nentries:\n"
        "  - {source: note, family: opening_range, window: [2022-01-02, 2026-06-16], n_trials: 1, basis: one rule}\n"
        "  - {source: study, family: orderflow, window: null, n_trials: null, basis: not counted}\n"
    )

    rows = inv.build(tmp_path, manual)
    by_source = {row["source"]: row for row in rows}

    best = by_source["order-flow/research_results/ivb_best_rr_2.0"]
    assert (best["class"], best["family"], best["n_trials"]) == ("config", "opening_range", 1)
    assert best["window"] == ["2022-01-03", "2022-01-04"] and best["avg_net_pnl_usd"] == 3.14
    assert "flag" not in best
    assert "flag" in by_source["order-flow/research_results/year_2022_maxrisk_50"]
    assert by_source["order-flow/research_results/auction_state"]["n_trials"] == 0

    assert by_source["mid-frequency-trading-bot/trials/trials.csv#T0052"]["family"] == "opening_range"
    assert by_source["mid-frequency-trading-bot/trials/trials.csv#T0055"]["family"] == "intraday_momentum"
    assert by_source["mid-frequency-trading-bot/trials/trials.csv#T0001"]["family"] == "other"
    assert by_source["nasdaq-futures-scalping/data/_phase1_trials.jsonl#delta"]["n_trials"] == 2
    assert by_source["study"]["n_trials"] is None and by_source["note"]["window"] == ["2022-01-02", "2026-06-16"]

    # Deterministic output: the same tree renders to the same bytes.
    assert inv.render(rows) == inv.render(inv.build(tmp_path, manual))
    text = inv.summary(rows)
    assert "TOTAL opening_range" in text and "+ 1 uncounted" in text
