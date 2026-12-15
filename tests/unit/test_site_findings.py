"""The results site shows the recorded numbers and nothing else (site/findings.py)."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("site_findings", REPO / "site" / "findings.py")
findings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(findings)


def test_the_site_shows_the_ledger_numbers():
    d, t = findings.load(REPO), findings.trials(REPO)
    value = {r["readout"]: r["value"] for r in d["verdicts"]}
    assert value["H1"] == t["T0006"]["test"]["mu_sym"]
    assert value["R1"] == t["T0003"]["t"]
    assert value["R3"] == t["T0004"]["opening_range"]["mu_sym"]
    assert value["R2"] == t["T0005"]["lines"]["opening_range"]["mean_cost_points"]
    assert [r["year"] for r in d["by_year"]] == list(range(2010, 2027))
    assert {r["year"]: r["mu_sym"] for r in d["by_year"]}[2015] == t["T0006"]["by_year"]["2015"]["mu_sym"]
    assert [g["passed"] for g in d["gates"]] == [False, True, False, False, False, False, False, False]
    assert d["estimates"][0]["lo"] == t["T0006"]["mu_sym_bootstrap_ci"]["lo"]


def test_the_site_reads_the_docs_tables():
    d = findings.load(REPO)
    assert d["mde"][0]["value"] == 0.030
    assert [r["half_hour"] for r in d["spread"]][:2] == ["09:30", "10:00"] and len(d["spread"]) == 13
    assert [r["median"] for r in d["stop_fill"]] == [0, 1, 5.1, 8, 9]
    assert sum(r["n_trials"] for r in d["search"]) >= 150
