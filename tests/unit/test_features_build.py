import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest
from conftest import raw_frame

from imom.data import SealedDataError, SealGuard, build_bars_1m, load_partitions
from imom.features import FEATURE_COLUMNS, FeaturePolicyError, build_session_features
from imom.ledger import Ledger
from imom.market import load_calendar

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "configs" / "partitions.yaml"
CALENDAR = REPO / "configs" / "sessions_xnys.csv"
PREREG = "c" * 40
DEV_DAYS = [date(2026, 6, d) for d in (8, 9, 10, 11, 12)]  # the development window
SEALED_DAYS = [date(2021, 12, d) for d in (27, 28, 29, 30, 31)]  # the sealed pre-sample


def session_rows(days):
    """Raw bars for whole sessions, taken from the real calendar so summer and winter both work.

    Every close is 100, except the last bar of session k (1, 2, ...), which closes at 100 + k.
    `raw_frame` sets high = close + 1 and low = close - 1, so the range of session k is k + 2.
    The bar that ends at 09:30 is included.
    """
    calendar = load_calendar(CALENDAR).filter(pl.col("session_date").is_in(days)).sort("session_date")
    rows = []
    for k, s in enumerate(calendar.iter_rows(named=True), start=1):
        ts, last = s["rth_open_ts"] - timedelta(minutes=1), s["rth_close_ts"] - timedelta(minutes=1)
        while ts <= last:
            rows.append((ts.strftime("%Y-%m-%d %H:%M"), 9, 100.0 + k if ts == last else 100.0))
            ts += timedelta(minutes=1)
    return rows


@pytest.fixture
def make_env(make_raw, tmp_path):
    def _make(days):
        data_root = tmp_path / "data"
        build_bars_1m(make_raw({"bars.parquet": raw_frame(session_rows(days))}), data_root / "curated", root="NQ")
        guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
        return dict(guard=guard, data_root=data_root, calendar_path=CALENDAR, window=3)

    return _make


@pytest.fixture
def env(make_env):
    return make_env(DEV_DAYS)


def table(env, partition="nq_dev"):
    return pl.read_parquet(env["data_root"] / "curated" / "session_features" / "NQ" / f"{partition}.parquet")


def test_by_default_only_the_range_unit_is_built(env):
    report = build_session_features("NQ", "nq_dev", **env)
    got = table(env)
    assert tuple(got.columns) == FEATURE_COLUMNS
    assert got["feature"].unique().to_list() == ["range_unit"]
    # Ranges 3, 4, 5, 6, 7: the unit is median(3, 4, 5) = 4 on the fourth session, then median(4, 5, 6) = 5.
    assert got.select("session_date", "value").rows() == [(DEV_DAYS[3], 4.0), (DEV_DAYS[4], 5.0)]
    # Each is known at 16:00 New York (20:00 UTC) the session before.
    assert got["available_at"].to_list() == [
        datetime(2026, 6, 10, 20, 0, tzinfo=timezone.utc), datetime(2026, 6, 11, 20, 0, tzinfo=timezone.utc)
    ]
    assert (report["partition"], report["purpose"], report["with_returns"]) == ("nq_dev", "dev", False)
    assert (report["first_session"], report["last_session"], report["n_sessions"]) == ("2026-06-08", "2026-06-12", 5)
    assert report["n_counting_for_range"] == 5 and report["full_sessions_not_counting"] == []
    assert report["sessions_without_range_unit"] == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert report["features"] == {"range_unit": {"rows": 2, "first": "2026-06-11", "last": "2026-06-12"}}
    assert report["preregistration_tag_commit"] is None and report["window"] == 3
    folder = env["data_root"] / "curated" / "session_features" / "NQ"
    assert json.loads((folder / "nq_dev_build.json").read_text()) == report
    assert env["guard"].ledger.read() == []


def test_returns_wait_for_the_preregistration_tag(env, tmp_path):
    with pytest.raises(FeaturePolicyError, match="prereg-v1"):
        build_session_features("NQ", "nq_dev", with_returns=True, repo_root=tmp_path, **env)  # not even a git repository
    with pytest.raises(FeaturePolicyError, match="prereg-v1"):
        build_session_features("NQ", "nq_dev", with_returns=True, **env)  # no repository given at all
    with pytest.raises(FeaturePolicyError, match="prereg-v1"):
        build_session_features("NQ", "nq_dev", with_returns=True, repo_root=tmp_path, tag_lookup=lambda repo, tag: None, **env)
    assert not (env["data_root"] / "curated" / "session_features").exists()


def test_with_the_tag_the_returns_are_built(env, tmp_path):
    seen = []

    def lookup(repo, tag):
        seen.append(tag)
        return PREREG

    report = build_session_features("NQ", "nq_dev", with_returns=True, repo_root=tmp_path, tag_lookup=lookup, **env)
    assert seen == ["prereg-v1"] and report["preregistration_tag_commit"] == PREREG and report["with_returns"] is True
    got = table(env)

    def values(feature):
        part = got.filter(pl.col("feature") == feature)
        return dict(zip(part["session_date"].to_list(), part["value"].to_list(), strict=True))

    # Session k closes at 100 + k and everything else is 100. Units: 4 on the fourth session, 5 on the fifth.
    assert values("r_lh") == pytest.approx({DEV_DAYS[3]: 4 / 4, DEV_DAYS[4]: 5 / 5})
    assert values("r_rod") == pytest.approx({DEV_DAYS[3]: (100 - 103) / 4, DEV_DAYS[4]: (100 - 104) / 5})
    assert values("r_overnight") == pytest.approx(values("r_rod"))
    assert values("r_first_half_hour") == pytest.approx({DEV_DAYS[3]: 0.0, DEV_DAYS[4]: 0.0})
    assert sorted(report["features"]) == ["r_first_half_hour", "r_lh", "r_overnight", "r_rod", "range_unit"]


def test_a_sealed_partition_needs_its_unseal_row(make_env):
    env = make_env(SEALED_DAYS)
    with pytest.raises(ValueError, match="name the hypothesis"):
        build_session_features("NQ", "nq_presample", **env)
    with pytest.raises(SealedDataError, match="no unseal row"):
        build_session_features("NQ", "nq_presample", hypothesis="H1", **env)
    env["guard"].unseal(partition_id="nq_presample", hypothesis="H1", prereg_commit=PREREG, reason="test")
    report = build_session_features("NQ", "nq_presample", hypothesis="H1", **env)
    assert (report["first_session"], report["last_session"], report["purpose"]) == ("2021-12-27", "2021-12-31", "confirm")
    assert table(env, "nq_presample").select("session_date", "value").rows() == [(SEALED_DAYS[3], 4.0), (SEALED_DAYS[4], 5.0)]
    assert len(env["guard"].ledger.find("access")) == 1


def test_unknown_partition_or_root(env):
    with pytest.raises(ValueError, match="no partition"):
        build_session_features("NQ", "nq_nowhere", **env)
    with pytest.raises(ValueError, match="no partition"):
        build_session_features("ES", "nq_dev", **env)
