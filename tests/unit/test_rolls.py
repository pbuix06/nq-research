from datetime import date, datetime, timedelta, timezone

import polars as pl

from imom.market import check_roll_switches, compare_series, daily_volume, front_by_day, leader_by_day

UTC = timezone.utc
DAY1 = date(2024, 3, 4)  # a Monday
OLD, NEW = 1, 2
SYMBOL = {OLD: "NQH4", NEW: "NQM4"}
#               day 1  2    3   4   5   6      the new contract out-trades the old one from day 3
OLD_VOLUME = [100, 100, 40, 30, 20, 10]
NEW_VOLUME = [10, 20, 60, 70, 80, 90]


def bar(day_index, instrument, volume, minute=0, close=100.0):
    ts = datetime(DAY1.year, DAY1.month, DAY1.day, 15, minute, tzinfo=UTC) + timedelta(days=day_index)
    return {"ts_open": ts, "instrument_id": instrument, "open": close, "high": close + 1, "low": close - 1,
            "close": close, "volume": volume, "symbol": SYMBOL[instrument]}


def frame(rows):
    return pl.DataFrame(rows).with_columns(
        pl.col("ts_open").cast(pl.Datetime("ns", "UTC")), pl.col("instrument_id").cast(pl.UInt32), pl.col("volume").cast(pl.UInt64)
    )


def contracts():
    rows = [bar(i, OLD, v) for i, v in enumerate(OLD_VOLUME)] + [bar(i, NEW, v, close=101.0) for i, v in enumerate(NEW_VOLUME)]
    return frame(rows)


def continuous(held):
    """One bar per day from whichever contract the series holds that day."""
    volumes = {OLD: OLD_VOLUME, NEW: NEW_VOLUME}
    return frame([bar(i, c, volumes[c][i], close=100.0 if c == OLD else 101.0) for i, c in enumerate(held)]).drop("symbol")


def day(i):
    return (DAY1 + timedelta(days=i)).isoformat()


def test_daily_volume_and_leaders():
    daily = daily_volume(contracts())
    assert daily.height == 12 and daily.columns == ["utc_date", "instrument_id", "symbol", "volume"]
    leaders = leader_by_day(daily)
    assert leaders["leader_id"].to_list() == [OLD, OLD, NEW, NEW, NEW, NEW]
    assert front_by_day(continuous([OLD, OLD, OLD, NEW, NEW, NEW]))["instrument_id"].to_list() == [OLD, OLD, OLD, NEW, NEW, NEW]


def test_a_series_that_follows_yesterdays_leader_passes():
    report = check_roll_switches(continuous([OLD, OLD, OLD, NEW, NEW, NEW]), contracts())
    assert (report["n_days_compared"], report["n_days_on_rule"], report["days_off_rule"]) == (5, 5, [])
    assert (report["n_switches"], report["n_switches_knowable"], report["n_days_with_two_contracts"]) == (1, 1, 0)
    (switch,) = report["switches"]
    assert (switch["utc_date"], switch["from"], switch["to"]) == (day(3), "NQH4", "NQM4")
    assert (switch["previous_day_volume_from"], switch["previous_day_volume_to"], switch["knowable"]) == (40, 60, True)
    assert (switch["first_day_new_contract_led"], switch["days_after_first_lead"]) == (day(2), 1)


def test_a_switch_on_the_day_the_new_contract_first_leads_is_look_ahead():
    report = check_roll_switches(continuous([OLD, OLD, NEW, NEW, NEW, NEW]), contracts())
    (switch,) = report["switches"]
    assert switch["utc_date"] == day(2) and switch["knowable"] is False
    assert (switch["previous_day_volume_from"], switch["previous_day_volume_to"]) == (100, 20)
    assert report["n_switches_knowable"] == 0
    assert report["days_off_rule"] == [{"utc_date": day(2), "held": "NQM4", "previous_day_leader": "NQH4"}]


def test_a_late_switch_is_off_rule_but_not_look_ahead():
    report = check_roll_switches(continuous([OLD, OLD, OLD, OLD, NEW, NEW]), contracts())
    (switch,) = report["switches"]
    assert switch["utc_date"] == day(4) and switch["knowable"] is True and switch["days_after_first_lead"] == 2
    assert report["days_off_rule"] == [{"utc_date": day(3), "held": "NQH4", "previous_day_leader": "NQM4"}]


def test_two_contracts_inside_one_day_are_counted():
    series = pl.concat([continuous([OLD, OLD, OLD, NEW, NEW, NEW]), frame([bar(1, NEW, 5, minute=30)]).drop("symbol")])
    assert check_roll_switches(series, contracts())["n_days_with_two_contracts"] == 1


def test_identical_series_compare_clean():
    report = compare_series(continuous([OLD, OLD, OLD, NEW, NEW, NEW]), contracts())
    assert (report["n_bars_compared"], report["n_identical"], report["n_missing_in_contract_data"], report["n_different"]) == (6, 6, 0, 0)


def test_a_changed_bar_and_a_missing_bar_are_found():
    series = continuous([OLD, OLD, OLD, NEW, NEW, NEW])
    index = pl.int_range(pl.len())
    changed = series.with_columns(pl.when(index == 1).then(pl.col("close") + 0.25).otherwise(pl.col("close")).alias("close"))
    report = compare_series(changed, contracts())
    assert (report["n_identical"], report["n_different"]) == (5, 1)
    assert report["examples_different"] == [series["ts_open"][1].isoformat()]

    extra = pl.concat([series, frame([bar(2, OLD, 7, minute=5)]).drop("symbol")])  # a minute the contract file lacks
    report = compare_series(extra, contracts())
    assert (report["n_bars_compared"], report["n_identical"], report["n_missing_in_contract_data"]) == (7, 6, 1)


def test_only_the_overlap_in_time_is_compared():
    series = pl.concat([continuous([OLD, OLD, OLD, NEW, NEW, NEW]), frame([bar(40, NEW, 9)]).drop("symbol")])
    assert compare_series(series, contracts())["n_bars_compared"] == 6
