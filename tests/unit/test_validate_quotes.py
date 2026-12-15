import json
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import pytest
from conftest import legacy_tbbo_frame, raw_frame

from imom.data import (
    QUOTE_COUNTS,
    SealGuard,
    build_bars_1m,
    build_quotes_l1,
    check_quote_session,
    load_partitions,
    normalise_legacy_tbbo,
    validate_quotes,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
TICK = 0.25

# One cash-hours stretch on 22 June 2026, worked by hand. Quote before each record: bid, ask.
RECORDS = [
    # 13:30  three orders
    ("2026-06-22 13:30:01", 100.25, 2, "B", 100.00, 100.25, 5, 2),  # order 1: buys at the ask ...
    ("2026-06-22 13:30:01", 100.50, 1, "B", 100.00, 100.25, 5, 2),  # ... and one tick through it
    ("2026-06-22 13:30:01", 101.00, 1, "B", 100.00, 100.25, 5, 2),  # ... and three ticks through it
    ("2026-06-22 13:30:20", 100.00, 3, "S", 100.00, 100.25, 5, 2),  # order 2: sells at the bid
    ("2026-06-22 13:30:40", 100.75, 1, "B", 100.00, 100.25, 5, 2),  # order 3: starts two ticks beyond the ask
    # 13:31  one order, one auction print
    ("2026-06-22 13:31:05", 99.75, 4, "S", 100.00, 100.50, 1, 1),  # order 4: one tick below the bid
    ("2026-06-22 13:31:30", 100.25, 7, "N", 100.50, 100.00, 1, 1),  # no side, crossed quote
]
#        minute (UTC)        high    low     volume
BARS = [
    ("2026-06-22 13:30", 101.00, 100.00, 10),  # the trades of this minute span exactly 100.00 to 101.00
    ("2026-06-22 13:31", 100.00, 98.00, 10),  # the trades span 99.75 to 100.25
    ("2026-06-22 13:32", 100.00, 99.00, 10),  # no trades at all
]


def session_frames(records=RECORDS, bars=BARS):
    quotes = normalise_legacy_tbbo(legacy_tbbo_frame(records), root="NQ")
    frame = pl.DataFrame(
        {
            "ts_open": pl.Series(
                [datetime.strptime(b[0], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc) for b in bars]
            ).cast(pl.Datetime("ns", "UTC")),
            "high": [b[1] for b in bars],
            "low": [b[2] for b in bars],
            "volume": pl.Series([b[3] for b in bars], dtype=pl.UInt64),
        }
    )
    return quotes, frame


def test_counts_of_a_hand_worked_session():
    quotes, bars = session_frames()
    got = check_quote_session(quotes, bars, tick=TICK)
    assert tuple(got) == QUOTE_COUNTS
    assert got == {
        "n_records": 7,
        "n_missing_quote": 0,
        "n_crossed": 1,
        "n_locked": 0,
        "n_off_tick": 0,
        "n_far_from_quote": 2,  # 101.00 and 100.75 against an ask of 100.25
        "n_beyond_touch": 4,  # 100.50, 101.00, 100.75 above the ask; 99.75 below the bid
        "n_no_side": 1,
        "n_buy": 4,
        "n_buy_at_ask": 1,
        "n_sell": 2,
        "n_sell_at_bid": 1,
        "n_orders": 4,
        "n_orders_at_touch": 2,  # orders 1 and 2
        "n_orders_far": 1,  # order 3; order 4 is exactly one tick away
        "quote_volume": 19,
        "bar_volume": 30,
        "n_minutes_bars": 3,
        "n_minutes_quotes": 2,
        "n_minutes_only_in_bars": 1,  # 13:32
        "n_minutes_only_in_quotes": 0,
        "n_minutes_volume_differs": 2,  # 8 and 11 contracts against 10 and 10
        "n_minutes_range_differs": 1,  # 13:31 only
    }


def test_missing_locked_and_off_grid_quotes_are_counted():
    nan = float("nan")
    records = [
        ("2026-06-22 13:30:01", 100.25, 1, "B", nan, 100.25, 0, 2),  # no bid
        ("2026-06-22 13:30:02", 100.25, 1, "B", 100.25, 100.25, 1, 1),  # locked
        ("2026-06-22 13:30:03", 100.30, 1, "S", 100.30, 100.50, 1, 1),  # price and bid off the grid
    ]
    got = check_quote_session(*session_frames(records, BARS[:1]), tick=TICK)
    assert (got["n_missing_quote"], got["n_locked"], got["n_crossed"], got["n_off_tick"]) == (1, 1, 0, 1)
    assert got["n_orders"] == 2  # the record without a bid cannot be placed against a quote


def test_an_empty_session_gives_zeros():
    quotes, bars = session_frames()
    got = check_quote_session(quotes.head(0), bars.head(0), tick=TICK)
    assert set(got.values()) == {0}


def utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


@pytest.fixture
def make_repo(make_raw, tmp_path):
    """Curated bars and quotes for the given days, and a sessions table for `session_days`.

    Each day has two one-minute bars of 10 contracts (high = level + 1, low = level - 1)
    and four trades that reproduce them exactly, unless `extra` adds contracts to one trade.
    """

    def _make(days, session_days, extra=None):
        extra = extra or {}
        bar_rows, quote_files = [], {}
        for i, day in enumerate(days):
            level = 100.0 * (i + 1)
            bar_rows += [(f"{day} 13:{m:02d}", 9, level) for m in (30, 31)]
            quote_files[f"{day}.parquet"] = legacy_tbbo_frame(
                [
                    (f"{day} 13:30:05", level + 1.0, 6, "B", level + 0.75, level + 1.0, 3, 9),
                    (f"{day} 13:30:50", level - 1.0, 4 + extra.get(day, 0), "S", level - 1.0, level - 0.75, 9, 3),
                    (f"{day} 13:31:10", level + 1.0, 5, "B", level + 0.75, level + 1.0, 3, 9),
                    (f"{day} 13:31:40", level - 1.0, 5, "S", level - 1.0, level - 0.75, 9, 3),
                ]
            )
        data_root = tmp_path / "data"
        build_bars_1m(make_raw({"bars.parquet": raw_frame(bar_rows)}, name="bars"), data_root / "curated", root="NQ")
        build_quotes_l1(make_raw(quote_files, name="tbbo"), data_root / "curated", root="NQ")
        sessions = pl.DataFrame(
            {
                "session_date": [date.fromisoformat(d) for d in session_days],
                "rth_open_ts": [utc(f"{d} 13:30") for d in session_days],
                "rth_close_ts": [utc(f"{d} 20:00") for d in session_days],
                "is_early_close": [False] * len(session_days),
                "is_roll_switch": [d == session_days[-1] for d in session_days],
            }
        ).with_columns(pl.col("rth_open_ts", "rth_close_ts").cast(pl.Datetime("ns", "UTC")))
        guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
        return dict(guard=guard, data_root=data_root, sessions=sessions)

    return _make


def test_validate_quotes_checks_each_session_against_the_bars(make_repo):
    repo = make_repo(
        days=["2026-06-22", "2026-06-23"],
        session_days=["2026-06-18", "2026-06-22", "2026-06-23"],  # 18 June is before the quotes begin
        extra={"2026-06-23": 1},
    )
    report = validate_quotes("NQ", tick=TICK, **repo)
    assert (report["n_sessions"], report["first_session"], report["last_session"]) == (2, "2026-06-22", "2026-06-23")
    assert report["sessions_without_quote_file"] == []
    assert report["totals"]["n_records"] == 8 and report["totals"]["n_orders"] == 8
    assert report["totals"]["quote_volume"] == 41 and report["totals"]["bar_volume"] == 40
    assert report["totals"]["n_minutes_range_differs"] == 0
    assert report["shares"]["orders_starting_at_touch"] == 1.0
    assert report["shares"]["bid_below_or_at_ask"] == 1.0
    first, second = report["sessions"]
    assert first["problems"] == [] and first["n_minutes_volume_differs"] == 0
    # 23 June: one minute carries 11 contracts against the bar's 10; the session is 5% over.
    assert second["n_minutes_volume_differs"] == 1 and second["is_roll_switch"] is True
    assert second["problems"] == ["volume differs from the bars"]
    assert report["sessions_with_problems"] == [{"session_date": "2026-06-23", "problems": ["volume differs from the bars"]}]
    folder = repo["data_root"] / "curated" / "quotes_l1" / "NQ"
    assert json.loads((folder / "_validation.json").read_text()) == report
    assert repo["guard"].ledger.read() == []


def test_a_session_inside_the_range_without_a_quote_file_is_listed(make_repo):
    repo = make_repo(days=["2026-06-19", "2026-06-23"], session_days=["2026-06-19", "2026-06-22", "2026-06-23"])
    report = validate_quotes("NQ", tick=TICK, **repo)
    assert report["sessions_without_quote_file"] == ["2026-06-22"]
    assert [s["session_date"] for s in report["sessions"]] == ["2026-06-19", "2026-06-23"]
    assert report["sessions_with_problems"] == []
