from datetime import date, datetime, timedelta, timezone

import polars as pl
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from imom.features import FEATURE_COLUMNS, FEATURES, session_features, session_frame

UTC = timezone.utc


def at(day: date, hour: int, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def make_calendar(days, early=()):
    """June sessions: New York is on summer time, so 09:30 is 13:30 UTC and 16:00 is 20:00 UTC."""
    return pl.DataFrame(
        {
            "session_date": days,
            "rth_open_ts": [at(d, 13, 30) for d in days],
            "rth_close_ts": [at(d, 17, 0) if d in early else at(d, 20, 0) for d in days],
            "is_early_close": [d in early for d in days],
            "expected_bars": pl.Series([210 if d in early else 390 for d in days], dtype=pl.UInt32),
        }
    ).with_columns(pl.col("rth_open_ts", "rth_close_ts").cast(pl.Datetime("ns", "UTC")))


def session_bars(day, *, pre, p1000, p1530=None, p1600=None, high, low, contract=1, early=False, drop=()):
    """One session of one-minute bars: the bar ending at 09:30, then every cash-hours minute.

    Closes are `p1000` from the open to the bar ending at 15:30, which closes at `p1530`;
    they stay there until the last bar, which closes at `p1600`. One late-morning bar
    carries the session high and another the session low. `pre=None` leaves out the bar
    ending at 09:30; `drop` removes cash-hours minutes, given as (UTC hour, minute).
    """
    rows = []
    if pre is not None:
        rows.append((at(day, 13, 29), pre, pre, pre))
    start, minutes = at(day, 13, 30), (210 if early else 390)
    for m in range(minutes):
        ts = start + timedelta(minutes=m)
        if (ts.hour, ts.minute) in drop:
            continue
        close = p1000
        if not early:
            if m >= 359:
                close = p1530
            if m == 389:
                close = p1600
        hi = high if (ts.hour, ts.minute) == (14, 30) else close
        lo = low if (ts.hour, ts.minute) == (15, 0) else close
        rows.append((ts, hi, lo, close))
    return pl.DataFrame(
        {
            "ts_open": pl.Series([r[0] for r in rows]).cast(pl.Datetime("ns", "UTC")),
            "instrument_id": pl.Series([contract] * len(rows), dtype=pl.UInt32),
            "high": [float(r[1]) for r in rows],
            "low": [float(r[2]) for r in rows],
            "close": [float(r[3]) for r in rows],
        }
    )


# Ten sessions worked by hand, with a window of three so the arithmetic fits on a page.
D = [date(2026, 6, d) for d in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12)]
EARLY = (D[5],)
TAPE = [
    # day   bar ending 09:30, 10:00, 15:30, 16:00, session high and low
    session_bars(D[0], pre=100, p1000=101, p1530=102, p1600=103, high=104, low=99),  # range 5
    session_bars(D[1], pre=103, p1000=104, p1530=106, p1600=105, high=107, low=101),  # range 6
    session_bars(D[2], pre=105, p1000=105, p1530=104, p1600=104, high=109, low=102),  # range 7
    # unit = median(5, 6, 7) = 6; previous close 104
    session_bars(D[3], pre=107, p1000=110, p1530=113, p1600=110, high=114, low=104),  # range 10
    # unit = median(6, 7, 10) = 7; previous close 110
    session_bars(D[4], pre=110, p1000=103, p1530=117, p1600=120.5, high=121, low=103),  # range 18
    # an early close: unit = median(7, 10, 18) = 10; previous close 120.5; its own range does not count
    session_bars(D[5], pre=121, p1000=126, high=127, low=120, early=True),
    # the day after: no previous 16:00 price; unit still median(7, 10, 18) = 10
    session_bars(D[6], pre=125, p1000=120, p1530=122, p1600=127, high=130, low=118),  # range 12
    # one cash-hours bar missing: unit = median(10, 18, 12) = 12; previous close 127; its range does not count
    session_bars(D[7], pre=133, p1000=133, p1530=139, p1600=136, high=140, low=130, drop=((16, 0),)),
    # first session on the next contract: unit still median(10, 18, 12) = 12; previous close is another contract's
    session_bars(D[8], pre=236, p1000=242, p1530=242, p1600=239, high=245, low=236, contract=2),  # range 9
    # no bar ends at 09:30: unit = median(18, 12, 9) = 12; previous close 239
    session_bars(D[9], pre=None, p1000=245, p1530=251, p1600=251, high=252, low=240, contract=2),
]
BARS = pl.concat(TAPE)
CALENDAR = make_calendar(D, early=EARLY)


def values(long: pl.DataFrame, feature: str) -> dict[date, float]:
    part = long.filter(pl.col("feature") == feature)
    return dict(zip(part["session_date"].to_list(), part["value"].to_list(), strict=True))


def stamps(long: pl.DataFrame, feature: str) -> dict[date, datetime]:
    part = long.filter(pl.col("feature") == feature)
    return dict(zip(part["session_date"].to_list(), part["available_at"].to_list(), strict=True))


@pytest.fixture(scope="module")
def golden():
    return session_features(BARS, CALENDAR, root="NQ", window=3)


def test_long_format(golden):
    assert tuple(golden.columns) == FEATURE_COLUMNS
    assert golden["root"].unique().to_list() == ["NQ"] and golden["version"].unique().to_list() == [1]
    assert set(golden["feature"].unique().to_list()) == set(FEATURES)
    assert golden.select(pl.struct("session_date", "feature").is_duplicated().sum()).item() == 0
    assert golden.null_count().sum_horizontal().item() == 0


def test_range_unit_on_the_golden_tape(golden):
    assert values(golden, "range_unit") == {
        D[3]: 6.0, D[4]: 7.0, D[5]: 10.0, D[6]: 10.0, D[7]: 12.0, D[8]: 12.0, D[9]: 12.0,
    }
    # Known once the previous calendar session has closed (13:00 New York after the early close).
    assert stamps(golden, "range_unit") == {
        D[3]: at(D[2], 20, 0), D[4]: at(D[3], 20, 0), D[5]: at(D[4], 20, 0), D[6]: at(D[5], 17, 0),
        D[7]: at(D[6], 20, 0), D[8]: at(D[7], 20, 0), D[9]: at(D[8], 20, 0),
    }


def test_returns_on_the_golden_tape(golden):
    assert values(golden, "r_overnight") == pytest.approx({D[3]: 0.5, D[4]: 0.0, D[5]: 0.05, D[7]: 0.5})
    assert values(golden, "r_first_half_hour") == pytest.approx(
        {D[3]: 0.5, D[4]: -1.0, D[5]: 0.5, D[6]: -0.5, D[7]: 0.0, D[8]: 0.5}
    )
    assert values(golden, "r_rod") == pytest.approx({D[3]: 1.5, D[4]: 1.0, D[7]: 1.0, D[9]: 1.0})
    assert values(golden, "r_lh") == pytest.approx({D[3]: -0.5, D[4]: 0.5, D[6]: 0.5, D[7]: -0.25, D[8]: -0.25, D[9]: 0.0})


def test_each_return_is_stamped_with_the_minute_its_last_price_prints(golden):
    day = D[3]
    assert stamps(golden, "r_overnight")[day] == at(day, 13, 30)
    assert stamps(golden, "r_first_half_hour")[day] == at(day, 14, 0)
    assert stamps(golden, "r_rod")[day] == at(day, 19, 30)
    assert stamps(golden, "r_lh")[day] == at(day, 20, 0)


def test_the_rest_of_day_return_is_the_sum_of_its_parts():
    frame = session_frame(BARS, CALENDAR, window=3).filter(pl.col("session_date") == D[3]).row(0, named=True)
    middle = (frame["p_1530"] - frame["p_1000"]) / frame["range_unit"]
    assert frame["r_rod"] == pytest.approx(frame["r_overnight"] + frame["r_first_half_hour"] + middle)


def test_what_counts_towards_the_range_unit():
    frame = session_frame(BARS, CALENDAR, window=3)
    counts = dict(zip(frame["session_date"].to_list(), frame["counts_for_range"].to_list(), strict=True))
    assert [d for d in D if not counts[d]] == [D[5], D[7]]  # the early close and the session missing a bar
    ranges = dict(zip(frame["session_date"].to_list(), frame["range"].to_list(), strict=True))
    assert ranges[D[4]] == 18.0 and ranges[D[5]] is None and ranges[D[7]] is None
    assert frame["n_rth_bars"].to_list() == [390, 390, 390, 390, 390, 210, 390, 389, 390, 390]


def test_default_window_is_the_previous_twenty_counting_sessions():
    days = [date(2026, 6, 1) + timedelta(days=i) for i in range(25)]  # calendar days stand in for sessions
    bars = pl.concat(
        session_bars(d, pre=100, p1000=100, p1530=100, p1600=100, high=100 + (i + 1), low=100) for i, d in enumerate(days)
    )
    long = session_features(bars, make_calendar(days), root="NQ")
    unit = values(long, "range_unit")
    assert sorted(unit) == days[20:]  # nothing until twenty sessions have closed
    assert unit[days[20]] == 10.5  # median of the ranges 1 to 20
    assert unit[days[21]] == 11.5 and unit[days[24]] == 14.5
    assert set(values(long, "r_rod")) == set(days[20:])


def test_a_session_without_any_bar_has_no_features_and_breaks_the_next_days_return():
    bars = pl.concat([TAPE[i] for i in range(10) if i != 4])  # 5 June has no bars at all
    long = session_features(bars, CALENDAR, root="NQ", window=3)
    # The range unit was known before that day's open; nothing else exists for it.
    assert long.filter(pl.col("session_date") == D[4])["feature"].to_list() == ["range_unit"]
    # 8 June follows it: no previous close, so no overnight return, but its own first half-hour exists.
    assert D[5] not in values(long, "r_overnight") and D[5] in values(long, "r_first_half_hour")
    assert values(long, "range_unit")[D[5]] == 7.0  # median(6, 7, 10): the sessions of 2, 3 and 4 June


def test_window_must_be_positive_and_features_known():
    with pytest.raises(ValueError, match="window"):
        session_frame(BARS, CALENDAR, window=0)
    with pytest.raises(ValueError, match="unknown features"):
        session_features(BARS, CALENDAR, root="NQ", window=3, features=("range_unit", "r_tomorrow"))


def test_asking_for_the_range_unit_alone(golden):
    only = session_features(BARS, CALENDAR, root="NQ", window=3, features=("range_unit",))
    assert only.equals(golden.filter(pl.col("feature") == "range_unit"))


# ---- look-ahead: nothing known at time T may change when the bars after T are taken away ----

prices = st.integers(min_value=380, max_value=420).map(lambda ticks: ticks / 4)  # 95.00 to 105.00 on a 0.25 grid


@st.composite
def random_tapes(draw):
    days = D[:7]
    early = (days[draw(st.integers(0, 6))],) if draw(st.booleans()) else ()
    frames = []
    for i, day in enumerate(days):
        closes = [draw(prices) for _ in range(4)]
        frames.append(
            session_bars(
                day,
                pre=closes[0] if draw(st.integers(0, 9)) else None,
                p1000=closes[1], p1530=closes[2], p1600=closes[3],
                high=max(closes) + draw(st.integers(0, 8)) / 4, low=min(closes) - draw(st.integers(0, 8)) / 4,
                contract=1 if i < draw(st.integers(0, 7)) else 2,
                early=day in early,
                drop=((16, draw(st.integers(0, 59))),) if draw(st.integers(0, 4)) == 0 else (),
            )
        )
    cut = at(days[draw(st.integers(2, 6))], draw(st.integers(13, 20)), draw(st.integers(0, 59)))
    return pl.concat(frames), make_calendar(days, early=early), cut


@settings(max_examples=60, deadline=None)
@given(random_tapes())
def test_truncation_invariance(tape):
    bars, calendar, cut = tape
    full = session_features(bars, calendar, root="NQ", window=2)
    # A bar is known once it has ended: it opened at least a minute before the cut.
    seen = bars.filter(pl.col("ts_open") + timedelta(minutes=1) <= cut)
    truncated = session_features(seen, calendar, root="NQ", window=2)
    known = pl.col("available_at") <= cut
    assert truncated.filter(known).equals(full.filter(known))
    # Returns need prices, so the truncated data cannot hold one stamped after the cut.
    assert truncated.filter(~known & (pl.col("feature") != "range_unit")).height == 0


def agrees_after_truncation(compute, bars, calendar, cut) -> bool:
    full = compute(bars, calendar)
    truncated = compute(bars.filter(pl.col("ts_open") + timedelta(minutes=1) <= cut), calendar)
    known = pl.col("available_at") <= cut
    return truncated.filter(known).equals(full.filter(known))


def test_the_truncation_check_catches_a_planted_leak():
    def honest(bars, calendar):
        return session_features(bars, calendar, root="NQ", window=3)

    def leaky(bars, calendar):
        # The last half-hour's return, wrongly stamped as known when the half-hour begins.
        early = pl.when(pl.col("feature") == "r_lh").then(pl.col("available_at") - timedelta(minutes=30))
        return honest(bars, calendar).with_columns(early.otherwise(pl.col("available_at")).alias("available_at"))

    cut = at(D[3], 19, 45)  # 15:45 New York, inside the last half-hour
    assert agrees_after_truncation(honest, BARS, CALENDAR, cut)
    assert not agrees_after_truncation(leaky, BARS, CALENDAR, cut)


def test_the_range_unit_of_a_session_does_not_use_that_session(golden):
    unit = values(golden, "range_unit")
    for day in D[3:]:
        before = BARS.filter(pl.col("ts_open") < at(day, 0, 0))  # every bar of that day and after removed
        again = values(session_features(before, CALENDAR, root="NQ", window=3, features=("range_unit",)), "range_unit")
        assert again[day] == unit[day]
