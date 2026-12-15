import json
from datetime import date
from pathlib import Path

import polars as pl
import pytest
from conftest import legacy_tbbo_frame

from imom.data import (
    QUOTE_COLUMNS,
    CurateError,
    ManifestMismatchError,
    SealedDataError,
    SealGuard,
    build_quotes_l1,
    load_partitions,
    load_quotes,
    normalise_legacy_tbbo,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
NAN = float("nan")

# 22 and 23 June 2026 are the last two development trade dates. New York is on summer
# time, so 18:00 there is 22:00 UTC: later records belong to the next trade date.
MONDAY = [
    ("2026-06-22 13:30:00.100", 100.25, 2, "B", 100.00, 100.25, 5, 7),
    ("2026-06-22 13:30:00.100", 100.00, 1, "S", 100.00, 100.25, 5, 5),  # same instant as the row above
    ("2026-06-22 21:59:59", 101.00, 3, "B", 100.75, 101.00, 4, 6),
    ("2026-06-22 22:00:00", 101.50, 9, "N", 101.75, 101.25, 1, 1),  # opening auction of the 23 June trade date
]
TUESDAY = [
    ("2026-06-23 13:30:00", 102.00, 1, "S", 102.00, 102.25, 3, 3),
    ("2026-06-23 22:00:00", 103.00, 4, "N", 103.25, 102.75, 2, 2),  # first record of the holdout
]


def test_normalise_keeps_every_row_and_adds_the_trade_date():
    out = normalise_legacy_tbbo(legacy_tbbo_frame(MONDAY), root="NQ", utc_date=date(2026, 6, 22))
    assert tuple(out.columns) == QUOTE_COLUMNS
    assert out["row"].to_list() == [0, 1, 2, 3]
    assert out["trade_date"].to_list() == [date(2026, 6, 22)] * 3 + [date(2026, 6, 23)]
    assert out["side"].to_list() == ["B", "S", "B", "N"]
    assert out["price"].to_list() == [100.25, 100.00, 101.00, 101.50]
    assert out.schema["size"] == pl.UInt32 and out.schema["ts_event"] == pl.Datetime("ns", "UTC")


def test_winter_trade_date_turns_at_23_utc():
    rows = [
        ("2026-01-05 22:59:59", 100.0, 1, "B", 99.75, 100.0, 1, 1),
        ("2026-01-05 23:00:00", 100.0, 1, "B", 99.75, 100.0, 1, 1),
    ]
    out = normalise_legacy_tbbo(legacy_tbbo_frame(rows), root="NQ")
    assert out["trade_date"].to_list() == [date(2026, 1, 5), date(2026, 1, 6)]


def test_not_a_number_becomes_null_and_the_row_stays():
    rows = [("2026-06-22 13:30:00", 100.0, 1, "B", NAN, 100.0, 0, 1)]
    out = normalise_legacy_tbbo(legacy_tbbo_frame(rows), root="NQ")
    assert out.height == 1 and out["bid_px"].to_list() == [None] and out["ask_px"].to_list() == [100.0]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda f: f.drop("bid_sz"), "not a legacy trade-and-quote file"),
        (lambda f: f.with_columns(pl.lit(1).alias("sequence")), "not a legacy trade-and-quote file"),
        (lambda f: f.with_columns(pl.lit("A").alias("side")), "unknown sides"),
        (lambda f: f.with_columns(pl.lit(-1, dtype=pl.Int64).alias("size")), "negative sizes"),
        (lambda f: f.with_columns(pl.lit(None, dtype=pl.String).alias("side")), "missing sides"),
        (lambda f: f.reverse(), "not in time order"),
    ],
)
def test_normalise_refuses_a_file_the_legacy_code_did_not_write(change, message):
    with pytest.raises(CurateError, match=message):
        normalise_legacy_tbbo(change(legacy_tbbo_frame(MONDAY)), root="NQ")


def test_normalise_refuses_timestamps_from_another_utc_day():
    with pytest.raises(CurateError, match="holds timestamps"):
        normalise_legacy_tbbo(legacy_tbbo_frame(MONDAY), root="NQ", utc_date=date(2026, 6, 23))


@pytest.fixture
def built(make_raw, tmp_path):
    source = make_raw(
        {"2026-06-22.parquet": legacy_tbbo_frame(MONDAY), "2026-06-23.parquet": legacy_tbbo_frame(TUESDAY)}, name="tbbo"
    )
    data_root = tmp_path / "data"
    report = build_quotes_l1(source, data_root / "curated", root="NQ")
    guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
    return dict(source=source, report=report, store=dict(guard=guard, data_root=data_root))


def test_build_writes_one_file_per_trade_date(built):
    report, folder = built["report"], built["store"]["data_root"] / "curated" / "quotes_l1" / "NQ"
    assert sorted(p.name for p in folder.glob("*.parquet")) == ["2026-06-22.parquet", "2026-06-23.parquet", "2026-06-24.parquet"]
    assert {day: entry["rows"] for day, entry in report["files"].items()} == {
        "2026-06-22": 3, "2026-06-23": 2, "2026-06-24": 1,
    }
    assert report["rows"] == 6 and report["n_source_files"] == 2 and report["n_trade_dates"] == 3
    assert report["rows_by_side"] == {"B": 2, "S": 2, "N": 2}
    assert report["null_values"] == {"price": 0, "bid_px": 0, "ask_px": 0}
    assert (report["first_trade_date"], report["last_trade_date"]) == ("2026-06-22", "2026-06-24")
    assert json.loads((folder / "_build.json").read_text()) == report
    # The evening record of 22 June opens the 23 June file, ahead of that day's own records.
    tuesday = pl.read_parquet(folder / "2026-06-23.parquet")
    assert tuesday["price"].to_list() == [101.50, 102.00] and tuesday["row"].to_list() == [3, 0]


def test_build_refuses_a_source_that_no_longer_matches_its_manifest(built, tmp_path):
    legacy_tbbo_frame(TUESDAY).write_parquet(built["source"] / "2026-06-22.parquet")
    with pytest.raises(ManifestMismatchError):
        build_quotes_l1(built["source"], tmp_path / "elsewhere", root="NQ")


def test_build_refuses_a_file_not_named_after_its_day(make_raw, tmp_path):
    source = make_raw({"monday.parquet": legacy_tbbo_frame(MONDAY)}, name="tbbo_badname")
    with pytest.raises(CurateError, match="named after its UTC day"):
        build_quotes_l1(source, tmp_path / "curated", root="NQ")


def test_development_load_stops_at_the_last_development_trade_date(built):
    lazy = load_quotes("NQ", date(2026, 6, 22), date(2026, 6, 23), purpose="dev", **built["store"])
    assert isinstance(lazy, pl.LazyFrame)
    assert tuple(lazy.collect_schema().names()) == QUOTE_COLUMNS
    assert lazy.collect()["price"].to_list() == [100.25, 100.00, 101.00, 101.50, 102.00]
    one_day = load_quotes("NQ", date(2026, 6, 23), date(2026, 6, 23), purpose="dev", **built["store"])
    assert one_day.collect()["price"].to_list() == [101.50, 102.00]


def test_the_holdout_trade_date_cannot_be_loaded_for_development(built):
    with pytest.raises(SealedDataError, match="forward_holdout"):
        load_quotes("NQ", date(2026, 6, 22), date(2026, 6, 24), purpose="dev", **built["store"])


def test_integrity_purpose_never_hands_out_quotes(built):
    with pytest.raises(ValueError, match="never hand out prices"):
        load_quotes("NQ", date(2026, 6, 22), date(2026, 6, 23), purpose="integrity", **built["store"])


def test_a_changed_quote_file_is_refused(built):
    folder = built["store"]["data_root"] / "curated" / "quotes_l1" / "NQ"
    pl.read_parquet(folder / "2026-06-22.parquet").head(1).write_parquet(folder / "2026-06-22.parquet")
    with pytest.raises(CurateError, match="has changed since it was built"):
        load_quotes("NQ", date(2026, 6, 22), date(2026, 6, 23), purpose="dev", **built["store"])


def test_no_quotes_in_the_requested_range(built):
    with pytest.raises(CurateError, match="no curated NQ quotes"):
        load_quotes("NQ", date(2024, 1, 2), date(2024, 1, 3), purpose="dev", **built["store"])
