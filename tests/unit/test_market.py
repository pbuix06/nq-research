import importlib.util
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest

from imom.market import (
    SESSION_COLUMNS,
    CalendarError,
    build_sessions,
    load_calendar,
    next_quarterly_expiry,
    off_calendar_activity,
    third_friday,
)

REPO = Path(__file__).resolve().parents[2]
CALENDAR = REPO / "configs" / "sessions_xnys.csv"
UTC = timezone.utc


@pytest.fixture(scope="module")
def calendar():
    return load_calendar(CALENDAR)


def row(calendar, day):
    found = calendar.filter(pl.col("session_date") == day)
    return found.row(0, named=True) if found.height else None


# --- the frozen calendar file ------------------------------------------------------------


def test_the_calendar_covers_the_study_and_the_forward_window(calendar):
    assert calendar["session_date"].min() <= date(2010, 6, 7)
    assert calendar["session_date"].max() >= date(2027, 6, 30)
    assert sorted(calendar["expected_bars"].unique().to_list()) == [210, 390]
    span = calendar.filter(pl.col("session_date").is_between(date(2010, 6, 7), date(2026, 6, 23), closed="both"))
    assert (span.height, int(span["is_early_close"].sum())) == (4036, 34)


@pytest.mark.parametrize(
    ("day", "open_utc_hour"),
    [
        (date(2024, 3, 8), 14),  # Friday before US clocks go forward: 09:30 New York is 14:30 UTC
        (date(2024, 3, 11), 13),  # Monday after: 13:30 UTC
        (date(2024, 11, 1), 13),  # Friday before US clocks go back
        (date(2024, 11, 4), 14),  # Monday after
        (date(2010, 11, 5), 13),
        (date(2010, 11, 8), 14),
        (date(2026, 3, 6), 14),
        (date(2026, 3, 9), 13),
    ],
)
def test_the_open_moves_in_utc_with_daylight_saving(calendar, day, open_utc_hour):
    session = row(calendar, day)
    assert session["rth_open_ts"] == datetime(day.year, day.month, day.day, open_utc_hour, 30, tzinfo=UTC)
    assert session["expected_bars"] == 390


@pytest.mark.parametrize(
    "day",
    [date(2012, 12, 24), date(2013, 7, 3), date(2014, 11, 28), date(2015, 12, 24), date(2016, 11, 25),
     date(2018, 7, 3), date(2019, 11, 29), date(2020, 12, 24), date(2022, 11, 25), date(2024, 7, 3)],
)
def test_hand_checked_early_closes(calendar, day):
    """Ten 13:00 closes checked by hand: days before Independence Day and Christmas, and after Thanksgiving."""
    session = row(calendar, day)
    assert session["is_early_close"] and session["expected_bars"] == 210
    local_close = calendar.filter(pl.col("session_date") == day).select(
        pl.col("rth_close_ts").dt.convert_time_zone("America/New_York").dt.time()
    ).item()
    assert local_close == time(13, 0)


@pytest.mark.parametrize(
    "day",
    [date(2012, 10, 29), date(2012, 10, 30),  # Hurricane Sandy
     date(2018, 12, 5), date(2025, 1, 9),  # national days of mourning
     date(2021, 1, 18), date(2024, 3, 29), date(2022, 6, 20), date(2026, 6, 19),  # MLK, Good Friday, Juneteenth
     date(2024, 7, 4), date(2025, 12, 25), date(2024, 7, 6)],  # holidays and a Saturday
)
def test_hand_checked_closures_are_not_sessions(calendar, day):
    assert row(calendar, day) is None


def test_the_file_still_matches_the_calendar_library():
    """Every past session in the committed file equals what exchange_calendars gives today."""
    spec = importlib.util.spec_from_file_location("make_session_calendar", REPO / "scripts" / "make_session_calendar.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    past = lambda rows: [r for r in rows if r[:10] <= "2026-12-10"]  # noqa: E731
    committed = [line for line in CALENDAR.read_text().splitlines() if line and not line.startswith("#")][1:]
    assert past(committed) == past(module.calendar_rows())


def test_inconsistent_calendar_files_are_refused(tmp_path):
    bad = tmp_path / "cal.csv"
    bad.write_text("date,open_utc,close_utc,early_close\n2024-07-02,2024-07-02T14:30:00Z,2024-07-02T20:00:00Z,0\n")
    with pytest.raises(CalendarError, match="09:30"):
        load_calendar(bad)
    bad.write_text("date,open_utc,close_utc,early_close\n2024-07-03,2024-07-03T13:30:00Z,2024-07-03T17:00:00Z,0\n")
    with pytest.raises(CalendarError, match="16:00"):
        load_calendar(bad)
    bad.write_text("date,open_utc,close_utc,early_close\n"
                   "2024-07-02,2024-07-02T13:30:00Z,2024-07-02T20:00:00Z,0\n"
                   "2024-07-02,2024-07-02T13:30:00Z,2024-07-02T20:00:00Z,0\n")
    with pytest.raises(CalendarError, match="increasing"):
        load_calendar(bad)
    bad.write_text("day,open,close\n")
    with pytest.raises(CalendarError, match="columns"):
        load_calendar(bad)


# --- contract expiries -------------------------------------------------------------------


def test_third_fridays_and_quarterly_expiries():
    assert third_friday(2026, 3) == date(2026, 3, 20)
    assert third_friday(2024, 6) == date(2024, 6, 21)
    assert third_friday(2010, 6) == date(2010, 6, 18)
    assert third_friday(2023, 9) == date(2023, 9, 15)  # the month starts on a Friday
    assert next_quarterly_expiry(date(2026, 3, 20)) == date(2026, 3, 20)
    assert next_quarterly_expiry(date(2026, 3, 21)) == date(2026, 6, 19)
    assert next_quarterly_expiry(date(2025, 12, 20)) == date(2026, 3, 20)


# --- the sessions table ------------------------------------------------------------------


def minutes(day, start, count, instrument, tz_offset_hours):
    """`count` consecutive one-minute bars from New York time `start` on `day`."""
    base = datetime(day.year, day.month, day.day, start.hour + tz_offset_hours, start.minute, tzinfo=UTC)
    stamps = [base + timedelta(minutes=m) for m in range(count)]
    return pl.DataFrame({"ts_open": stamps, "instrument_id": [instrument] * count}).with_columns(
        pl.col("ts_open").cast(pl.Datetime("ns", "UTC")), pl.col("instrument_id").cast(pl.UInt32)
    )


def test_sessions_from_synthetic_bars(calendar):
    edt = 4  # July: New York is UTC-4
    structure = pl.concat(
        [
            minutes(date(2024, 7, 1), time(9, 30), 390, 7, edt),  # a complete Monday
            minutes(date(2024, 7, 1), time(8, 0), 30, 7, edt),  # pre-market bars: not cash hours
            minutes(date(2024, 7, 2), time(9, 30), 380, 7, edt),  # ten minutes missing at the end
            minutes(date(2024, 7, 3), time(9, 30), 240, 8, edt),  # early close: only 210 count; new contract
            minutes(date(2024, 7, 4), time(9, 30), 100, 8, edt),  # Independence Day: futures trade, no cash session
            # 5 July has no bars at all
            minutes(date(2024, 7, 8), time(9, 30), 390, 8, edt),
        ]
    )
    sessions = build_sessions(structure, calendar, root="NQ")
    assert tuple(sessions.columns) == SESSION_COLUMNS
    by_day = {r["session_date"]: r for r in sessions.iter_rows(named=True)}
    assert list(by_day) == [date(2024, 7, 1), date(2024, 7, 2), date(2024, 7, 3), date(2024, 7, 5), date(2024, 7, 8)]

    monday = by_day[date(2024, 7, 1)]
    assert (monday["n_rth_bars"], monday["expected_bars"], monday["is_complete"]) == (390, 390, True)
    assert monday["held_instrument_id"] == 7 and monday["is_roll_switch"] is False  # nothing before it
    assert monday["rth_open_ts"] == datetime(2024, 7, 1, 13, 30, tzinfo=UTC)

    assert (by_day[date(2024, 7, 2)]["n_rth_bars"], by_day[date(2024, 7, 2)]["is_complete"]) == (380, False)

    early = by_day[date(2024, 7, 3)]
    assert early["is_early_close"] and (early["n_rth_bars"], early["expected_bars"], early["is_complete"]) == (210, 210, True)
    assert early["held_instrument_id"] == 8 and early["is_roll_switch"] is True

    empty = by_day[date(2024, 7, 5)]
    assert (empty["n_rth_bars"], empty["held_instrument_id"], empty["is_complete"], empty["is_roll_switch"]) == (0, None, False, False)
    # After a day without bars, the comparison is with the last contract actually seen.
    assert by_day[date(2024, 7, 8)]["is_roll_switch"] is False

    off = off_calendar_activity(structure, calendar)
    assert off.rows() == [(date(2024, 7, 4), 100)]


def test_winter_bars_before_the_open_are_not_counted(calendar):
    est = 5  # January: New York is UTC-5, so 13:30 UTC is 08:30 local
    structure = pl.concat([minutes(date(2024, 1, 8), time(8, 30), 60, 7, est), minutes(date(2024, 1, 8), time(9, 30), 390, 7, est)])
    (session,) = build_sessions(structure, calendar, root="NQ").iter_rows(named=True)
    assert session["n_rth_bars"] == 390 and session["rth_open_ts"] == datetime(2024, 1, 8, 14, 30, tzinfo=UTC)


def test_two_contracts_inside_one_session_are_flagged(calendar):
    structure = pl.concat([minutes(date(2024, 7, 1), time(9, 30), 200, 7, 4), minutes(date(2024, 7, 1), time(12, 50), 190, 8, 4)])
    (session,) = build_sessions(structure, calendar, root="NQ").iter_rows(named=True)
    assert session["n_instruments"] == 2 and session["held_instrument_id"] == 7


def test_bars_outside_every_session_are_an_error(calendar):
    with pytest.raises(ValueError, match="no bar falls inside"):
        build_sessions(minutes(date(2024, 7, 4), time(9, 30), 10, 7, 4), calendar, root="NQ")


# --- symbols to expiries, and the October roll rule ---------------------------------------


def test_contract_expiry_reads_the_decade_from_the_date_seen():
    from imom.market import contract_expiry

    assert contract_expiry("NQH2", date(2022, 1, 3)) == date(2022, 3, 18)
    assert contract_expiry("NQZ2", date(2022, 1, 3)) == date(2022, 12, 16)
    assert contract_expiry("NQH6", date(2025, 12, 20)) == date(2026, 3, 20)
    assert contract_expiry("NQZ9", date(2025, 3, 1)) == date(2029, 12, 21)
    assert contract_expiry("NQH2", date(2031, 6, 1)) == date(2032, 3, 19)  # the next decade's H2
    with pytest.raises(ValueError):
        contract_expiry("NQ.v.0", date(2022, 1, 3))


def test_the_october_rule_takes_the_sessions_own_leader_and_never_goes_back():
    from imom.market import front_by_session_volume, front_series

    days = [date(2024, 3, 11), date(2024, 3, 12), date(2024, 3, 13), date(2024, 3, 14)]
    volume = {"NQH4": [100, 40, 70, 5], "NQM4": [10, 60, 50, 90]}  # M leads on day 2, H leads again on day 3
    ids = {"NQH4": 1, "NQM4": 2}
    rows = [
        {"ts_open": datetime(d.year, d.month, d.day, 15, 0, tzinfo=UTC), "trade_date": d, "root": "NQ", "instrument_id": ids[s],
         "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": volume[s][i], "symbol": s}
        for i, d in enumerate(days) for s in ("NQH4", "NQM4")
    ]
    bars = pl.DataFrame(rows).with_columns(
        pl.col("ts_open").cast(pl.Datetime("ns", "UTC")), pl.col("instrument_id").cast(pl.UInt32), pl.col("volume").cast(pl.UInt64)
    )
    front = front_by_session_volume(bars)
    assert front["trade_date"].to_list() == days
    assert front["symbol"].to_list() == ["NQH4", "NQM4", "NQM4", "NQM4"]  # switches on day 2 itself; no return on day 3
    series = front_series(bars, front)
    assert series["instrument_id"].to_list() == [1, 2, 2, 2] and "symbol" not in series.columns
    assert series["volume"].to_list() == [100, 60, 50, 90]
