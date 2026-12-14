"""configs/study_h1.yaml must agree with the code defaults, the partitions and the first study's config."""

from pathlib import Path

import yaml

from imom.data import load_partitions
from imom.features.session import DEFAULT_WINDOW
from imom.strategy import OrbStrategy

REPO = Path(__file__).resolve().parents[2]
H1 = yaml.safe_load((REPO / "configs" / "study_h1.yaml").read_text(encoding="utf-8"))
FIRST = yaml.safe_load((REPO / "configs" / "study.yaml").read_text(encoding="utf-8"))


def test_the_rule_and_sample_are_those_frozen_by_the_first_study():
    rule = OrbStrategy()
    assert H1["definitions"]["opening_range"] == FIRST["definitions"]["opening_range"] == {"range_minutes": rule.range_minutes, "range_start_minutes": rule.range_start_minutes}
    assert H1["definitions"]["range_unit_window_sessions"] == FIRST["definitions"]["range_unit_window_sessions"] == DEFAULT_WINDOW
    assert (H1["sample"]["start"], H1["sample"]["end"]) == (FIRST["samples"]["H1"]["start"], FIRST["samples"]["H1"]["end"])
    assert H1["reported"]["shifted_range"] == FIRST["controls"]["shifted_range"]
    part = {p.id: p for p in load_partitions(REPO / "configs" / "partitions.yaml")}["nq_presample"]
    assert part.start <= H1["sample"]["start"] and H1["sample"]["end"] == part.end and part.sealed


def test_new_seeds_and_the_draft_mark_follow_the_status():
    seeds = {H1["inference"]["bootstrap"]["seed"], H1["gates"]["g2"]["randomisation_seed"]}
    first = {FIRST["inference"]["bootstrap"]["seed"], FIRST["controls"]["sign_randomisation"]["seed"], FIRST["controls"]["shuffled_predictor"]["seed"]}
    assert len(seeds) == 2 and not seeds & first
    signed = "**DRAFT." not in (REPO / "PREREGISTRATION_H1.md").read_text(encoding="utf-8")
    assert (H1["status"] == "frozen") == signed and H1["tag"] == "prereg-h1-v1"
