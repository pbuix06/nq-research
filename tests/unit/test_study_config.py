"""configs/study.yaml must say what the code does and what the partition file says. No market data."""

from datetime import date
from pathlib import Path

import yaml

from imom.costs import TickFloor
from imom.data import load_partitions
from imom.features.session import DEFAULT_WINDOW
from imom.stats import newey_west_lag
from imom.strategy import CloseMomentumStrategy, OrbStrategy

REPO = Path(__file__).resolve().parents[2]
STUDY = yaml.safe_load((REPO / "configs" / "study.yaml").read_text(encoding="utf-8"))


def test_definitions_match_the_code_defaults():
    assert STUDY["definitions"]["range_unit_window_sessions"] == DEFAULT_WINDOW
    rule = OrbStrategy()
    assert STUDY["definitions"]["opening_range"] == {"range_minutes": rule.range_minutes, "range_start_minutes": rule.range_start_minutes}
    close = CloseMomentumStrategy()
    assert STUDY["definitions"]["close_momentum"] == {"minutes_before_close": close.minutes_before_close, "feature": close.feature}
    floor = TickFloor()
    assert STUDY["costs"]["tick_floor"] == {"half_spread_ticks": floor.half_spread_ticks, "stop_extra_ticks": floor.stop_extra_ticks}
    # The lag rule written in the file is the one the code applies.
    for n in (100, 1067, 2524, 2795):
        assert newey_west_lag(n) == int(eval(STUDY["inference"]["newey_west_lag"], {"floor": __import__("math").floor, "n": n}))
    assert (REPO / STUDY["costs"]["fee_file"]).exists()


def test_samples_lie_inside_the_partitions_that_serve_them():
    parts = {p.id: p for p in load_partitions(REPO / "configs" / "partitions.yaml")}
    samples = STUDY["samples"]
    assert parts["nq_presample"].start <= samples["H2a"]["start"] and samples["H1"]["end"] == parts["nq_presample"].end
    assert samples["H2a"]["end"] < samples["H2b"]["start"] <= parts["nq_presample"].end  # 2021 is H2b's, not H2a's
    assert samples["development"]["end"] == samples["H2b"]["end"] == samples["H3"]["end"] == parts["nq_dev"].end
    assert parts["nq_dev"].start <= samples["development"]["start"] <= samples["quotes"]["start"]
    assert samples["forward"]["start"] == parts["forward_holdout"].start == date(2026, 6, 24)
    assert set(samples["H2b"]["roots"]) - {"NQ"} == set(parts["xidx_confirm"].roots)
    # Choice 2: NQ enters H2b only for the part of the window outside the development partition.
    assert samples["H2b"]["start"] <= samples["H2b"]["nq_end"] < parts["nq_dev"].start
    assert STUDY["robustness_family"]["h2b_with_nq_2022_2026"] is True
    # Choice 20: R1 has one line, no grey zone.
    assert set(STUDY["readouts"]["r1"]) == {"pass_t", "shuffle_p"}
    assert parts["xidx_confirm"].fetch_requires_tag == "prereg-v1"


def test_the_file_says_it_is_not_frozen_until_the_document_is_signed():
    text = (REPO / "PREREGISTRATION.md").read_text(encoding="utf-8")
    signed = "**DRAFT." not in text
    assert (STUDY["status"] == "frozen") == signed
    assert STUDY["inference"]["holm_family"] == ["H2b", "H3", "H1"] and STUDY["inference"]["alpha_one_sided"] == 0.05
