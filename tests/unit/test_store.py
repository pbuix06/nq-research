from datetime import date
from pathlib import Path

import polars as pl
import pytest
from conftest import raw_frame

from imom.data import BARS_COLUMNS, CurateError, SealedDataError, SealGuard, build_bars_1m, load_bars, load_partitions
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
PREREG = "b" * 40

ROWS = [
    ("2021-12-31 14:30", 7, 100.0),  # sealed pre-sample
    ("2022-01-03 14:30", 7, 101.0),  # development window
    ("2026-06-23 14:30", 9, 102.0),  # last development session, daytime
    ("2026-06-23 22:00", 9, 103.0),  # same UTC day, but the first holdout session
]


@pytest.fixture
def store(make_raw, tmp_path):
    data_root = tmp_path / "data"
    build_bars_1m(make_raw({"bars.parquet": raw_frame(ROWS)}), data_root / "curated", root="NQ")
    guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
    return dict(guard=guard, data_root=data_root)


def closes(lazy):
    return lazy.collect()["close"].to_list()


def test_development_load_returns_only_development_trade_dates(store):
    lazy = load_bars("NQ", date(2022, 1, 1), date(2026, 6, 23), purpose="dev", **store)
    assert isinstance(lazy, pl.LazyFrame)
    assert tuple(lazy.collect_schema().names()) == BARS_COLUMNS
    # The 22:00 UTC bar of 23 June belongs to the 24 June session and must not leak in.
    assert closes(lazy) == [101.0, 102.0]
    assert store["guard"].ledger.read() == []


def test_sealed_dates_cannot_be_loaded_for_development(store):
    with pytest.raises(SealedDataError, match="nq_presample"):
        load_bars("NQ", date(2021, 12, 1), date(2022, 1, 31), purpose="dev", **store)
    with pytest.raises(SealedDataError, match="forward_holdout"):
        load_bars("NQ", date(2026, 6, 1), date(2026, 6, 24), purpose="dev", **store)


def test_confirmatory_load_needs_an_unseal_and_is_logged(store):
    request = dict(purpose="confirm", hypothesis="H2a", **store)
    with pytest.raises(SealedDataError, match="no unseal row"):
        load_bars("NQ", date(2021, 1, 1), date(2021, 12, 31), **request)
    store["guard"].unseal(partition_id="nq_presample", hypothesis="H2a", prereg_commit=PREREG, reason="R1")
    assert closes(load_bars("NQ", date(2021, 1, 1), date(2021, 12, 31), **request)) == [100.0]
    assert len(store["guard"].ledger.find("access")) == 1


def test_the_holdout_bar_needs_the_holdout_purpose(store):
    store["guard"].unseal(partition_id="forward_holdout", hypothesis="H1", prereg_commit=PREREG, reason="forward check")
    lazy = load_bars("NQ", date(2026, 6, 24), date(2026, 12, 31), purpose="holdout", hypothesis="H1", **store)
    assert closes(lazy) == [103.0]


def test_integrity_purpose_never_hands_out_prices(store):
    with pytest.raises(ValueError, match="imom.data.validate"):
        load_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="integrity", **store)


def test_a_changed_curated_file_is_refused(store):
    path = store["data_root"] / "curated" / "bars_1m" / "NQ" / "2022.parquet"
    pl.read_parquet(path).with_columns(pl.col("close") + 1.0).write_parquet(path)
    with pytest.raises(CurateError, match="has changed"):
        load_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="dev", **store)
    # verify=False is the explicit, visible way to skip the check.
    assert closes(load_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="dev", verify=False, **store)) == [102.0]


def test_missing_tables_and_empty_ranges_are_errors(store, tmp_path):
    with pytest.raises(CurateError, match="no curated NQ bars"):
        load_bars("NQ", date(2023, 1, 1), date(2023, 12, 31), purpose="dev", **store)
    with pytest.raises(CurateError, match="no curated table"):
        load_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="dev", guard=store["guard"], data_root=tmp_path / "x")


def test_structure_is_available_on_sealed_data_but_carries_no_prices(store):
    from imom.data import STRUCTURE_COLUMNS, load_bar_structure

    lazy = load_bar_structure("NQ", date(2010, 6, 7), date(2026, 6, 24), **store)
    frame = lazy.collect()
    assert tuple(frame.columns) == STRUCTURE_COLUMNS == ("ts_open", "trade_date", "root", "instrument_id")
    assert frame.height == 4  # sealed years and the holdout bar included
    assert not {"open", "high", "low", "close", "volume"} & set(frame.columns)
    assert store["guard"].ledger.read() == []
    with pytest.raises(SealedDataError, match="default deny"):
        load_bar_structure("ZN", date(2020, 1, 2), date(2020, 1, 3), **store)
