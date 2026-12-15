"""Bars against trade records, minute by minute: does the bar cut the minute where the exchange clock does?"""

import json
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import pytest
from conftest import legacy_tbbo_frame, raw_frame

from imom.data import (
    CUT_COUNTS,
    SealGuard,
    build_bars_1m,
    build_quotes_l1,
    check_minute_cut,
    load_partitions,
    measure_minute_cut,
    normalise_legacy_tbbo,
    summarise_leads,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
D = "2026-06-22"


def trade(clock, price, size):
    """One record; the quote around it does not matter here."""
    return (f"{D} {clock}", price, size, "B", price - 0.25, price, 1, 1)


def frames(records, bars):
    """bars: (minute 'HH:MM', close, high, low, volume)."""
    quotes = normalise_legacy_tbbo(legacy_tbbo_frame(records), root="NQ")
    frame = pl.DataFrame(
        {
            "ts_open": pl.Series(
                [datetime.strptime(f"{D} {b[0]}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc) for b in bars]
            ).cast(pl.Datetime("ns", "UTC")),
            "close": [float(b[1]) for b in bars],
            "high": [float(b[2]) for b in bars],
            "low": [float(b[3]) for b in bars],
            "volume": pl.Series([b[4] for b in bars], dtype=pl.UInt64),
        }
    )
    return quotes, frame


# Six minutes worked by hand. The bars are what a slightly later clock would have built from these trades.
RECORDS = [
    trade("13:30:10", 100.00, 3),
    trade("13:30:59.999500", 100.50, 2),  # half a millisecond before 13:31: the bar puts it in 13:31
    trade("13:31:20", 100.25, 4),
    trade("13:32:30", 100.50, 5),
    trade("13:33:05", 100.75, 1),  # the bar of 13:32 holds this one: the reverse case
    trade("13:33:40", 100.50, 2),
    trade("13:34:10", 100.50, 2),  # the bar of 13:34 has 7 contracts and the next minute agrees: no pair
    trade("13:35:15", 100.50, 4),
]
#        minute   close   high    low     volume
BARS = [
    ("13:30", 100.00, 100.00, 100.00, 3),  # without the late trade
    ("13:31", 100.25, 100.50, 100.25, 6),  # with it
    ("13:32", 100.75, 100.75, 100.50, 6),  # with the first trade of 13:33
    ("13:33", 100.50, 100.50, 100.50, 2),  # without it
    ("13:34", 100.50, 100.50, 100.50, 7),
    ("13:35", 100.50, 100.50, 100.50, 4),
]


def test_counts_of_six_hand_worked_minutes():
    counts, leads = check_minute_cut(*frames(RECORDS, BARS))
    assert tuple(counts) == CUT_COUNTS
    assert counts == {
        "n_minutes": 6,
        "n_volume_differs": 5,  # all but 13:35
        "n_pairs_later": 1,  # 13:30 (+2) and 13:31 (-2)
        "n_pairs_earlier": 1,  # 13:32 (-1) and 13:33 (+1)
        "n_unpaired": 1,  # 13:34 (-5)
        "n_pairs_exact": 1,  # the 2 extra contracts of 13:30 are its last record
        "n_last_differs": 2,  # 13:30: 100.50 against a close of 100.00; 13:32: 100.50 against 100.75
        "n_last_differs_in_pairs": 2,
        "n_last_explained": 1,  # 13:30: the bar's close is the price before the moved trade
        "n_range_differs": 4,  # 13:30 to 13:33, each one short of or over by the moved trade
        "n_range_differs_in_pairs": 4,
    }
    assert leads == pytest.approx([0.5])


def test_identical_sources_and_empty_ones_give_zeros():
    bars = [("13:30", 100.50, 100.50, 100.00, 5), ("13:31", 100.25, 100.25, 100.25, 4)]
    quotes, frame = frames(RECORDS[:3], bars)
    counts, leads = check_minute_cut(quotes, frame)
    assert counts["n_minutes"] == 2 and sum(counts.values()) == 2 and leads == []
    counts, leads = check_minute_cut(quotes.head(0), frame.head(0))
    assert set(counts.values()) == {0} and leads == []


def test_a_surplus_that_is_not_the_minutes_last_records_is_a_pair_but_not_an_exact_one():
    # 13:30 has 2 contracts more than its bar, but its last record is 3 contracts: no tail adds up to 2.
    records = [trade("13:30:10", 100.00, 3), trade("13:30:59.999", 100.00, 3), trade("13:31:20", 100.00, 4)]
    bars = [("13:30", 100.00, 100.00, 100.00, 4), ("13:31", 100.00, 100.00, 100.00, 6)]
    counts, leads = check_minute_cut(*frames(records, bars))
    assert (counts["n_pairs_later"], counts["n_pairs_exact"], counts["n_unpaired"]) == (1, 0, 0) and leads == []


def test_several_records_can_make_up_the_moved_contracts():
    # 4 contracts moved: the last three records of 13:30 (1 + 2 + 1). The lead is that of the earliest of them.
    records = [
        trade("13:30:10", 100.00, 3), trade("13:30:59.990", 100.25, 1), trade("13:30:59.998", 100.50, 2),
        trade("13:30:59.999", 100.25, 1), trade("13:31:20", 100.25, 4),
    ]
    bars = [("13:30", 100.00, 100.00, 100.00, 3), ("13:31", 100.25, 100.50, 100.25, 8)]
    counts, leads = check_minute_cut(*frames(records, bars))
    assert (counts["n_pairs_later"], counts["n_pairs_exact"], counts["n_last_explained"]) == (1, 1, 1)
    assert leads == pytest.approx([10.0])


def test_minutes_must_follow_each_other_to_be_a_pair():
    # +2 at 13:30 and -2 at 13:32, with 13:31 missing from the bars: two minutes without a pair.
    records = [trade("13:30:10", 100.00, 5), trade("13:31:10", 100.00, 1), trade("13:32:10", 100.00, 4)]
    bars = [("13:30", 100.00, 100.00, 100.00, 3), ("13:32", 100.00, 100.00, 100.00, 6)]
    counts, _ = check_minute_cut(*frames(records, bars))
    assert (counts["n_minutes"], counts["n_pairs_later"], counts["n_unpaired"]) == (2, 0, 2)


def test_a_run_of_three_hides_its_middle_minute():
    # 13:31 takes 2 contracts from 13:30 and hands 2 on to 13:32, so its volume agrees. A known blind spot.
    records = [
        trade("13:30:10", 100.00, 3), trade("13:30:59.999", 100.00, 2),
        trade("13:31:20", 100.00, 4), trade("13:31:59.999", 100.00, 2),
        trade("13:32:30", 100.00, 5),
    ]
    bars = [("13:30", 100.00, 100.00, 100.00, 3), ("13:31", 100.00, 100.00, 100.00, 6), ("13:32", 100.00, 100.00, 100.00, 7)]
    counts, _ = check_minute_cut(*frames(records, bars))
    assert (counts["n_volume_differs"], counts["n_pairs_later"], counts["n_unpaired"]) == (2, 0, 2)


def test_records_out_of_order_are_refused():
    quotes, frame = frames(RECORDS, BARS)
    with pytest.raises(ValueError, match="not in time order"):
        check_minute_cut(quotes.reverse(), frame)


def test_lead_summary():
    got = summarise_leads([0.2, 0.4, 0.6, 3.0, 40.0])
    assert (got["n"], got["min"], got["median"], got["max"]) == (5, 0.2, 0.6, 40.0)
    assert got["share_under_1_ms"] == pytest.approx(0.6) and got["share_under_5_ms"] == pytest.approx(0.8)
    assert summarise_leads([])["n"] == 0 and summarise_leads([])["median"] is None


def utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


def test_a_pair_across_the_open_is_seen_only_with_minutes_either_side(make_raw, tmp_path):
    # Bars from the fixture: 10 contracts a minute, close 100, high 101, low 99. Session 13:30 to 13:32.
    def minute(clock, sizes):
        return [trade(f"{clock}:05", 101.0, sizes[0]), trade(f"{clock}:20", 99.0, sizes[1]), trade(f"{clock}:40", 100.0, sizes[2])]

    records = (
        minute("13:29", (4, 3, 3)) + [trade("13:29:59.999", 100.5, 2)]  # 12 contracts; the last 2 are in the 13:30 bar
        + minute("13:30", (3, 3, 2))  # 8 contracts
        + minute("13:31", (5, 3, 2))
        + minute("13:32", (5, 3, 2))
    )
    data_root = tmp_path / "data"
    bar_rows = [(f"{D} 13:{m:02d}", 9, 100.0) for m in (29, 30, 31, 32)]
    build_bars_1m(make_raw({"bars.parquet": raw_frame(bar_rows)}, name="bars"), data_root / "curated", root="NQ")
    build_quotes_l1(make_raw({f"{D}.parquet": legacy_tbbo_frame(records)}, name="tbbo"), data_root / "curated", root="NQ")
    sessions = pl.DataFrame(
        {
            "session_date": [date(2026, 6, 19), date.fromisoformat(D)],  # the 19th has no quote file and is left out
            "rth_open_ts": [utc("2026-06-19 13:30"), utc(f"{D} 13:30")],
            "rth_close_ts": [utc("2026-06-19 13:32"), utc(f"{D} 13:32")],
        }
    ).with_columns(pl.col("rth_open_ts", "rth_close_ts").cast(pl.Datetime("ns", "UTC")))
    guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))

    report = measure_minute_cut("NQ", guard=guard, data_root=data_root, sessions=sessions, pad_minutes=1)
    assert (report["n_sessions"], report["first_session"], report["pad_minutes"]) == (1, D, 1)
    cash, padded = report["cash_hours"], report["padded"]
    # Cash hours see 13:30 two contracts short and nothing to pair it with.
    assert (cash["n_minutes"], cash["n_volume_differs"], cash["n_pairs_later"], cash["n_unpaired"]) == (2, 1, 0, 1)
    assert cash["lead_ms"]["n"] == 0
    # One minute either side: 13:29 has the two contracts, stamped a millisecond before the open.
    assert (padded["n_minutes"], padded["n_volume_differs"], padded["n_pairs_later"], padded["n_pairs_exact"], padded["n_unpaired"]) == (4, 2, 1, 1, 0)
    assert padded["lead_ms"]["median"] == pytest.approx(1.0)
    assert (padded["n_last_differs"], padded["n_last_differs_in_pairs"], padded["n_last_explained"]) == (1, 1, 1)
    assert padded["n_range_differs"] == 0
    folder = data_root / "curated" / "quotes_l1" / "NQ"
    assert json.loads((folder / "_minute_cut.json").read_text()) == report
    assert guard.ledger.read() == []
