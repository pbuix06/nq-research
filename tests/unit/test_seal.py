from datetime import date
from pathlib import Path

import pytest

from imom.data import SealedDataError, SealGuard, load_partitions
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
PREREG = "a" * 40


@pytest.fixture
def guard(tmp_path):
    return SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))


def test_the_shipped_config_declares_the_four_partitions():
    parts = {p.id: p for p in load_partitions(CONFIG)}
    assert set(parts) == {"nq_presample", "nq_dev", "xidx_confirm", "forward_holdout"}
    assert parts["nq_dev"].sealed is False
    assert parts["nq_presample"].sealed and parts["xidx_confirm"].sealed
    assert parts["forward_holdout"].role == "holdout" and parts["forward_holdout"].end is None
    assert parts["nq_presample"].end == date(2021, 12, 31)
    assert parts["forward_holdout"].start == date(2026, 6, 24)


def test_development_window_is_open(guard):
    ids = guard.authorize(root="NQ", start=date(2022, 1, 3), end=date(2026, 6, 23), purpose="dev")
    assert ids == ("nq_dev",)
    assert guard.ledger.read() == []


def test_presample_is_sealed_for_development(guard):
    with pytest.raises(SealedDataError, match="nq_presample"):
        guard.authorize(root="NQ", start=date(2015, 1, 2), end=date(2015, 12, 31), purpose="dev")


def test_a_window_straddling_sealed_and_open_data_is_sealed(guard):
    with pytest.raises(SealedDataError):
        guard.authorize(root="NQ", start=date(2021, 12, 1), end=date(2022, 1, 31), purpose="dev")


def test_one_day_into_the_forward_holdout_is_sealed(guard):
    with pytest.raises(SealedDataError, match="forward_holdout"):
        guard.authorize(root="NQ", start=date(2026, 6, 1), end=date(2026, 6, 24), purpose="dev")


def test_never_downloaded_instruments_are_sealed(guard):
    for root in ("ES", "RTY", "YM"):
        with pytest.raises(SealedDataError, match="xidx_confirm"):
            guard.authorize(root=root, start=date(2023, 1, 3), end=date(2023, 1, 31), purpose="dev")


def test_undeclared_data_is_denied_for_every_purpose(guard):
    # ZN has no partition before the holdout; NQ has none before 2010-06-08.
    for purpose in ("integrity", "dev", "confirm", "holdout"):
        with pytest.raises(SealedDataError, match="default deny"):
            guard.authorize(root="ZN", start=date(2020, 1, 2), end=date(2020, 1, 31), purpose=purpose, hypothesis="H3")
    with pytest.raises(SealedDataError, match="default deny"):
        guard.authorize(root="NQ", start=date(2010, 1, 4), end=date(2010, 12, 31), purpose="integrity")


def test_integrity_checks_may_touch_sealed_data_without_a_ledger_row(guard):
    ids = guard.authorize(root="NQ", start=date(2010, 6, 8), end=date(2026, 12, 1), purpose="integrity")
    assert ids == ("nq_presample", "nq_dev", "forward_holdout")
    assert guard.ledger.read() == []


def test_confirm_needs_an_unseal_row_for_that_hypothesis(guard):
    request = dict(root="NQ", start=date(2010, 6, 8), end=date(2020, 12, 31), purpose="confirm")
    with pytest.raises(SealedDataError, match="no unseal row"):
        guard.authorize(**request, hypothesis="H2a")

    row = guard.unseal(partition_id="nq_presample", hypothesis="H2a", prereg_commit=PREREG, reason="R1 positive control")
    assert row["record"] == "unseal" and row["prereg_commit"] == PREREG

    assert guard.authorize(**request, hypothesis="H2a") == ("nq_presample",)
    access = guard.ledger.find("access")
    assert len(access) == 1
    assert access[0]["hypothesis"] == "H2a" and access[0]["start"] == "2010-06-08"

    # Opening the window for H2a does not open it for H1.
    with pytest.raises(SealedDataError, match="no unseal row"):
        guard.authorize(**request, hypothesis="H1")


def test_every_confirmatory_access_is_logged(guard):
    guard.unseal(partition_id="nq_presample", hypothesis="H2a", prereg_commit=PREREG, reason="R1")
    request = dict(root="NQ", start=date(2012, 1, 3), end=date(2012, 3, 30), purpose="confirm", hypothesis="H2a")
    guard.authorize(**request)
    guard.authorize(**request)
    assert len(guard.ledger.find("access")) == 2


def test_confirm_must_name_a_hypothesis(guard):
    with pytest.raises(ValueError):
        guard.authorize(root="NQ", start=date(2015, 1, 2), end=date(2015, 1, 30), purpose="confirm")


def test_confirm_on_open_data_needs_no_unseal(guard):
    ids = guard.authorize(root="NQ", start=date(2023, 1, 3), end=date(2023, 6, 30), purpose="confirm", hypothesis="H2b")
    assert ids == ("nq_dev",)
    assert guard.ledger.read() == []


def test_holdout_opens_only_with_the_holdout_purpose(guard):
    guard.unseal(partition_id="forward_holdout", hypothesis="H1", prereg_commit=PREREG, reason="forward check")
    request = dict(root="NQ", start=date(2026, 6, 24), end=date(2027, 2, 26), hypothesis="H1")
    with pytest.raises(SealedDataError, match="role 'holdout'"):
        guard.authorize(**request, purpose="confirm")
    assert guard.authorize(**request, purpose="holdout") == ("forward_holdout",)


def test_holdout_covers_every_root(guard):
    with pytest.raises(SealedDataError, match="forward_holdout"):
        guard.authorize(root="MNQ", start=date(2026, 7, 1), end=date(2026, 7, 31), purpose="dev")


def test_unseal_validation(guard):
    good = dict(partition_id="nq_presample", hypothesis="H1", prereg_commit=PREREG, reason="E3")
    with pytest.raises(ValueError):
        guard.unseal(**{**good, "prereg_commit": "abc123"})  # short hash
    with pytest.raises(ValueError):
        guard.unseal(**{**good, "partition_id": "nope"})
    with pytest.raises(ValueError):
        guard.unseal(**{**good, "partition_id": "nq_dev"})  # already open
    with pytest.raises(ValueError):
        guard.unseal(**{**good, "reason": ""})
    guard.unseal(**good)
    with pytest.raises(SealedDataError, match="already unsealed"):
        guard.unseal(**good)
    assert len(guard.ledger.find("unseal")) == 1


def test_bad_requests_are_refused(guard):
    with pytest.raises(ValueError):
        guard.authorize(root="NQ", start=date(2023, 2, 1), end=date(2023, 1, 1), purpose="dev")
    with pytest.raises(ValueError):
        guard.authorize(root="NQ", start=date(2023, 1, 1), end=date(2023, 2, 1), purpose="peek")


def test_config_validation(tmp_path):
    bad = tmp_path / "partitions.yaml"
    bad.write_text("version: 1\npartitions:\n  - {id: a, roots: [NQ], start: 2020-01-01, end: 2019-01-01, role: dev}\n")
    with pytest.raises(ValueError, match="end before start"):
        load_partitions(bad)
    bad.write_text("version: 1\npartitions:\n  - {id: a, roots: [NQ], start: 2020-01-01, end: null, role: secret}\n")
    with pytest.raises(ValueError, match="role"):
        load_partitions(bad)
    bad.write_text("version: 2\npartitions: []\n")
    with pytest.raises(ValueError, match="version"):
        load_partitions(bad)


def test_only_the_never_downloaded_instruments_wait_for_the_tag():
    parts = {p.id: p for p in load_partitions(CONFIG)}
    assert parts["xidx_confirm"].fetch_requires_tag == "prereg-v1"
    assert all(parts[name].fetch_requires_tag is None for name in ("nq_presample", "nq_dev", "forward_holdout"))


def test_touched_lists_partitions_and_enforces_default_deny(guard):
    found = guard.touched(root="NQ", start=date(2021, 12, 1), end=date(2022, 1, 31))
    assert [p.id for p in found] == ["nq_presample", "nq_dev"]
    with pytest.raises(SealedDataError, match="default deny"):
        guard.touched(root="CL", start=date(2020, 1, 2), end=date(2020, 1, 3))
    with pytest.raises(ValueError):
        guard.touched(root="NQ", start=date(2022, 2, 1), end=date(2022, 1, 1))


def test_partitions_start_on_the_vendors_first_day():
    parts = {p.id: p for p in load_partitions(CONFIG)}
    assert parts["nq_presample"].start == date(2010, 6, 6) and parts["xidx_confirm"].start == date(2010, 6, 6)
