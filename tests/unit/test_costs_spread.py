import json
from datetime import date, datetime, timezone
from pathlib import Path

import polars as pl
import pytest
from conftest import legacy_tbbo_frame

from imom.costs import BUCKET_COLUMNS, bucket_costs, build_cost_table, summarise_buckets
from imom.data import SealGuard, build_quotes_l1, load_partitions, normalise_legacy_tbbo
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
TICK = 0.25


def utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc)


OPEN = utc("2026-06-22 13:30")  # 09:30 New York

# A session worked by hand. Quote before each record: bid, ask, then the sizes shown.
RECORDS = [
    # 09:30 half-hour
    # order A, a buy that sweeps: quote 1 tick wide, midpoint 100.125
    ("2026-06-22 13:30:01.000", 100.25, 2, "B", 100.00, 100.25, 5, 2),  # 0.5 tick from the midpoint, twice
    ("2026-06-22 13:30:01.000", 100.50, 1, "B", 100.00, 100.25, 5, 2),  # 1.5 ticks, once
    # order B, a sell in the same second: quote 2 ticks wide, midpoint 100.25
    ("2026-06-22 13:30:01.500", 100.00, 4, "S", 100.00, 100.50, 5, 9),  # 1 tick, four times
    # order C, a buy: quote 4 ticks wide, midpoint 100.50
    ("2026-06-22 13:30:20.000", 101.00, 1, "B", 100.00, 101.00, 5, 1),  # 2 ticks, once
    # an auction print with a crossed quote: counted as a record, never as an order
    ("2026-06-22 13:31:00.000", 100.25, 7, "N", 100.50, 100.00, 1, 1),
    # 10:00 half-hour
    # order D, a sell: quote 1 tick wide, midpoint 99.875
    ("2026-06-22 14:00:00.000", 99.75, 2, "S", 99.75, 100.00, 3, 8),  # 0.5 tick, twice
]


def worked_session():
    quotes = normalise_legacy_tbbo(legacy_tbbo_frame(RECORDS), root="NQ")
    return bucket_costs(quotes, rth_open_ts=OPEN, tick=TICK)


def test_bucket_costs_of_a_hand_worked_session():
    got = worked_session()
    assert tuple(got.columns) == BUCKET_COLUMNS
    assert got["bucket"].to_list() == ["09:30", "10:00"]
    assert got["bucket_start"].to_list() == [OPEN, utc("2026-06-22 14:00")]
    first, second = got.to_dicts()
    assert (first["n_records"], first["volume"], first["n_orders"]) == (5, 15, 3)
    assert first["spread_ticks_mean"] == pytest.approx((1 + 2 + 4) / 3)
    assert first["spread_ticks_median"] == pytest.approx(2.0)
    assert (first["n_orders_spread_1tick"], first["n_orders_spread_3plus"]) == (1, 1)
    # Two seconds have an order. The first one's first order is A (1 tick), the other is C (4 ticks).
    assert first["n_seconds"] == 2 and first["spread_ticks_by_second"] == pytest.approx(2.5)
    # Contracts: A pays 2 x 0.5 + 1 x 1.5, B pays 4 x 1, C pays 1 x 2: 8.5 ticks over 8 contracts.
    assert first["paid_ticks_vw"] == pytest.approx(8.5 / 8)
    assert first["n_orders_through_touch"] == 1  # only A fills beyond the best quote
    assert first["touch_size_median"] == pytest.approx(2.0)  # A saw 2 at the ask, B 5 at the bid, C 1 at the ask
    assert (second["n_records"], second["volume"], second["n_orders"]) == (1, 2, 1)
    assert second["spread_ticks_mean"] == pytest.approx(1.0) and second["spread_ticks_by_second"] == pytest.approx(1.0)
    assert second["paid_ticks_vw"] == pytest.approx(0.5) and second["touch_size_median"] == pytest.approx(3.0)
    assert (second["n_orders_spread_1tick"], second["n_orders_spread_3plus"], second["n_orders_through_touch"]) == (1, 0, 0)


def test_a_half_hour_with_records_but_no_usable_order_keeps_its_row():
    rows = [("2026-06-22 15:10:00", 100.25, 7, "N", 100.50, 100.00, 1, 1)]
    got = bucket_costs(normalise_legacy_tbbo(legacy_tbbo_frame(rows), root="NQ"), rth_open_ts=OPEN, tick=TICK)
    assert got["bucket"].to_list() == ["11:00"]
    row = got.to_dicts()[0]
    assert (row["n_records"], row["volume"], row["n_orders"], row["n_seconds"]) == (1, 7, 0, 0)
    assert row["spread_ticks_mean"] is None and row["paid_ticks_vw"] is None


def test_the_last_half_hour_is_1530_and_winter_time_is_handled():
    rows = [("2026-01-05 20:59:59", 100.25, 1, "B", 100.00, 100.25, 1, 1)]  # 15:59:59 in New York in January
    got = bucket_costs(
        normalise_legacy_tbbo(legacy_tbbo_frame(rows), root="NQ"), rth_open_ts=utc("2026-01-05 14:30"), tick=TICK
    )
    assert got["bucket"].to_list() == ["15:30"]


def test_summary_takes_medians_across_sessions_and_pools_the_shares():
    def session(day, spread, by_second, orders, one_tick, three_plus, through, paid, touch):
        return {
            "session_date": day, "bucket": "09:30", "n_orders": orders, "spread_ticks_mean": spread,
            "spread_ticks_by_second": by_second, "n_orders_spread_1tick": one_tick, "n_orders_spread_3plus": three_plus,
            "n_orders_through_touch": through, "paid_ticks_vw": paid, "touch_size_median": touch,
        }

    table = pl.DataFrame(
        [
            session(date(2026, 6, 17), 1.0, 1.2, 100, 90, 0, 10, 0.6, 2.0),
            session(date(2026, 6, 18), 2.0, 2.4, 300, 150, 30, 60, 0.9, 3.0),
            session(date(2026, 6, 19), 6.0, 9.0, 600, 60, 300, 30, 2.0, 1.0),  # one wild day
        ]
    )
    row = summarise_buckets(table).to_dicts()[0]
    assert (row["bucket"], row["n_sessions"], row["orders_per_session"]) == ("09:30", 3, 300)
    assert row["spread_ticks"] == pytest.approx(2.0) and row["spread_ticks_by_second"] == pytest.approx(2.4)
    assert row["spread_ticks_p90"] == pytest.approx(2.0 + 0.8 * 4.0)  # linear between the 2nd and 3rd of three values
    assert row["spread_ticks_by_second_max"] == pytest.approx(9.0)
    assert row["share_orders_spread_1tick"] == pytest.approx(300 / 1000)
    assert row["share_orders_spread_3plus"] == pytest.approx(330 / 1000)
    assert row["share_orders_through_touch"] == pytest.approx(100 / 1000)
    assert row["paid_ticks_vw"] == pytest.approx(0.9) and row["touch_size"] == pytest.approx(2.0)


def test_build_cost_table_writes_the_table_and_a_report(make_raw, tmp_path):
    early = [("2026-06-23 13:30:05", 100.25, 1, "B", 100.00, 100.25, 1, 1)]
    source = make_raw(
        {"2026-06-22.parquet": legacy_tbbo_frame(RECORDS), "2026-06-23.parquet": legacy_tbbo_frame(early)}, name="tbbo"
    )
    data_root = tmp_path / "data"
    build_quotes_l1(source, data_root / "curated", root="NQ")
    sessions = pl.DataFrame(
        {
            "session_date": [date(2026, 6, 22), date(2026, 6, 23)],
            "rth_open_ts": [OPEN, utc("2026-06-23 13:30")],
            "rth_close_ts": [utc("2026-06-22 20:00"), utc("2026-06-23 17:00")],
            "is_early_close": [False, True],
            "is_roll_switch": [False, False],
        }
    ).with_columns(pl.col("rth_open_ts", "rth_close_ts").cast(pl.Datetime("ns", "UTC")))
    guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))

    report = build_cost_table("NQ", tick=TICK, guard=guard, data_root=data_root, sessions=sessions)
    folder = data_root / "curated" / "cost_tables" / "NQ"
    table = pl.read_parquet(folder / "spread_by_half_hour.parquet")
    assert table.columns[:4] == ["root", "session_date", "is_early_close", "is_roll_switch"]
    assert table.select("session_date", "bucket").rows() == [
        (date(2026, 6, 22), "09:30"), (date(2026, 6, 22), "10:00"), (date(2026, 6, 23), "09:30"),
    ]
    assert (report["n_sessions"], report["n_full_sessions"], report["rows"]) == (2, 1, 3)
    # The early close is in the table but not in the summary.
    assert [r["bucket"] for r in report["summary_full_sessions"]] == ["09:30", "10:00"]
    assert [r["n_sessions"] for r in report["summary_full_sessions"]] == [1, 1]
    pooled = report["pooled_full_sessions"]
    assert pooled["n_orders"] == 4
    assert pooled["spread_ticks_at_orders"] == pytest.approx((1 + 2 + 4 + 1) / 4)
    assert pooled["spread_ticks_by_second"] == pytest.approx((1 + 4 + 1) / 3)
    assert pooled["share_orders_spread_1tick"] == pytest.approx(2 / 4)
    assert json.loads((folder / "_build.json").read_text()) == report
    assert guard.ledger.read() == []
