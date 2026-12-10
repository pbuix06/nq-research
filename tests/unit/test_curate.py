import json
from datetime import date, datetime, timezone

import polars as pl
import pytest
from conftest import raw_frame

from imom.data import BARS_COLUMNS, CurateError, ManifestMismatchError, build_bars_1m, read_build, trade_date_expr

FIXED = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    ("utc", "expected"),
    [
        ("2024-01-08 22:59", date(2024, 1, 8)),  # Monday 17:59 New York, winter time
        ("2024-01-08 23:00", date(2024, 1, 9)),  # Monday 18:00: Tuesday's session has begun
        ("2024-07-08 21:59", date(2024, 7, 8)),  # Monday 17:59, summer time (one hour earlier in UTC)
        ("2024-07-08 22:00", date(2024, 7, 9)),
        ("2024-07-07 22:00", date(2024, 7, 8)),  # Sunday evening belongs to Monday
        ("2024-03-10 22:00", date(2024, 3, 11)),  # the Sunday US clocks go forward
        ("2024-11-03 23:00", date(2024, 11, 4)),  # the Sunday US clocks go back
        ("2024-07-08 13:30", date(2024, 7, 8)),  # 09:30 New York, the cash open
        ("2021-12-31 21:59", date(2021, 12, 31)),  # last bar of the sealed pre-sample
        ("2022-01-02 23:00", date(2022, 1, 3)),  # first evening of the development window
        ("2026-06-23 21:59", date(2026, 6, 23)),  # last development bar
        ("2026-06-23 22:00", date(2026, 6, 24)),  # first bar of the forward holdout
    ],
)
def test_trade_date_follows_the_exchange_clock(utc, expected):
    frame = raw_frame([(utc, 1, 100.0)])
    assert frame.select(trade_date_expr(pl.col("ts_event"))).item() == expected


ROWS_2021 = [("2021-12-30 14:30", 7, 100.0), ("2021-12-31 14:30", 7, 101.0), ("2021-12-31 21:59", 7, 102.0)]
ROWS_2022 = [("2022-01-02 23:00", 7, 103.0), ("2022-01-03 14:30", 7, 104.0), ("2022-03-14 14:30", 8, 105.0)]


def test_build_keeps_every_row_and_writes_one_file_per_trade_year(make_raw, tmp_path):
    source = make_raw({"2021.parquet": raw_frame(ROWS_2021), "2022.parquet": raw_frame(ROWS_2022)})
    report = build_bars_1m(source, tmp_path / "curated", root="NQ", clock=lambda: FIXED)

    assert report["rows"] == 6 and report["rows_by_year"] == {"2021": 3, "2022": 3}
    assert report["n_instruments"] == 2 and report["n_contract_runs"] == 2
    assert report["n_minutes_with_two_contracts"] == 0
    assert (report["first_trade_date"], report["last_trade_date"]) == ("2021-12-30", "2022-03-14")
    assert report["constants"] == {"symbol": ["NQ.v.0"], "rtype": ["33"], "publisher_id": ["1"]}
    assert report["built_at"] == "2026-12-10T12:00:00+00:00" and report["code_commit"] is None

    folder = tmp_path / "curated" / "bars_1m" / "NQ"
    assert read_build(folder) == json.loads((folder / "_build.json").read_text())
    bars = pl.read_parquet(folder / "2022.parquet")
    assert tuple(bars.columns) == BARS_COLUMNS
    assert bars.schema["ts_open"] == pl.Datetime("ns", "UTC") and bars.schema["trade_date"] == pl.Date
    assert bars.schema["instrument_id"] == pl.UInt32 and bars.schema["volume"] == pl.UInt64
    assert bars["trade_date"].to_list() == [date(2022, 1, 3), date(2022, 1, 3), date(2022, 3, 14)]
    assert bars["close"].to_list() == [103.0, 104.0, 105.0]  # prices pass through untouched
    assert bars["root"].unique().to_list() == ["NQ"]


def test_an_evening_bar_on_31_december_lands_in_the_next_years_file(make_raw, tmp_path):
    source = make_raw({"2023.parquet": raw_frame([("2023-12-29 14:30", 1, 100.0), ("2023-12-31 23:00", 1, 101.0)])})
    report = build_bars_1m(source, tmp_path / "curated", root="NQ")
    assert report["rows_by_year"] == {"2023": 1, "2024": 1}


def test_a_changed_raw_file_stops_the_build(make_raw, tmp_path):
    source = make_raw({"2021.parquet": raw_frame(ROWS_2021)})
    raw_frame(ROWS_2022).write_parquet(source / "2021.parquet")
    with pytest.raises(ManifestMismatchError):
        build_bars_1m(source, tmp_path / "curated", root="NQ")
    assert not (tmp_path / "curated").exists()


def test_duplicate_bars_stop_the_build(make_raw, tmp_path):
    source = make_raw({"a.parquet": raw_frame(ROWS_2021), "b.parquet": raw_frame(ROWS_2021[:1])})
    with pytest.raises(CurateError, match="share an"):
        build_bars_1m(source, tmp_path / "curated", root="NQ")


def test_missing_values_stop_the_build(make_raw, tmp_path):
    frame = raw_frame(ROWS_2021).with_columns(
        pl.when(pl.col("close") > 101.5).then(None).otherwise(pl.col("close")).alias("close")
    )
    source = make_raw({"2021.parquet": frame})
    with pytest.raises(CurateError, match="missing values"):
        build_bars_1m(source, tmp_path / "curated", root="NQ")


def test_a_second_symbol_in_the_files_stops_the_build(make_raw, tmp_path):
    source = make_raw({"a.parquet": raw_frame(ROWS_2021), "b.parquet": raw_frame(ROWS_2022, symbol="ES.v.0")})
    with pytest.raises(CurateError, match="expected to be constant"):
        build_bars_1m(source, tmp_path / "curated", root="NQ")


def test_unexpected_raw_layouts_are_refused(make_raw, tmp_path):
    with pytest.raises(CurateError, match="lacks columns"):
        build_bars_1m(make_raw({"a.parquet": raw_frame(ROWS_2021).drop("volume")}, name="no_volume"),
                      tmp_path / "curated", root="NQ")
    naive = raw_frame(ROWS_2021).with_columns(pl.col("ts_event").dt.replace_time_zone(None))
    with pytest.raises(CurateError, match="UTC timestamp"):
        build_bars_1m(make_raw({"a.parquet": naive}, name="naive"), tmp_path / "curated", root="NQ")
    with pytest.raises(CurateError, match="no curated table"):
        read_build(tmp_path / "nowhere")
