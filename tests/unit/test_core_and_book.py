from datetime import date, datetime, timezone

import polars as pl
import pytest

from imom.core import NS_PER_MINUTE, Bar, FeatureMissingError, LookaheadError, OrderSpec
from imom.features import FeatureBook

DAY = date(2026, 6, 22)


def ns(hour: int, minute: int) -> int:
    return int(datetime(2026, 6, 22, hour, minute, tzinfo=timezone.utc).timestamp()) * 1_000_000_000


def table(rows):
    """rows: (feature, value, (UTC hour, minute) at which it becomes known)."""
    return pl.DataFrame(
        {
            "root": ["NQ"] * len(rows),
            "session_date": [DAY] * len(rows),
            "feature": [r[0] for r in rows],
            "version": pl.Series([1] * len(rows), dtype=pl.UInt16),
            "value": [float(r[1]) for r in rows],
            "available_at": pl.Series([datetime(2026, 6, 22, *r[2], tzinfo=timezone.utc) for r in rows]).cast(pl.Datetime("ns", "UTC")),
        }
    )


def test_a_bar_ends_one_minute_after_it_opens():
    bar = Bar(ns(13, 30), 9, 100.0, 101.0, 99.0, 100.5, 10)
    assert bar.ts_end - bar.ts_open == NS_PER_MINUTE == 60 * 10**9


def test_well_formed_orders():
    assert OrderSpec("buy", 1, "market").trigger_px is None
    stop = OrderSpec("sell", 2, "stop", trigger_px=99.0, reason="r", oco="pair")
    assert (stop.side, stop.qty, stop.trigger_px, stop.oco) == ("sell", 2, 99.0, "pair")
    assert OrderSpec("buy", 1, "limit", limit_px=100.0).limit_px == 100.0


@pytest.mark.parametrize(
    "kwargs",
    [
        dict(side="long", qty=1, kind="market"),
        dict(side="buy", qty=0, kind="market"),
        dict(side="buy", qty=-1, kind="market"),
        dict(side="buy", qty=1.5, kind="market"),
        dict(side="buy", qty=1, kind="stop"),  # a stop without a trigger
        dict(side="buy", qty=1, kind="market", trigger_px=100.0),  # a trigger on a market order
        dict(side="buy", qty=1, kind="limit"),
        dict(side="buy", qty=1, kind="market", limit_px=100.0),
        dict(side="buy", qty=1, kind="iceberg"),
    ],
)
def test_malformed_orders_are_refused(kwargs):
    with pytest.raises(ValueError):
        OrderSpec(**kwargs)


def test_a_feature_is_served_from_the_moment_it_is_known():
    book = FeatureBook(table([("r_rod", 0.4, (19, 30))]))
    assert len(book) == 1
    assert book.get(DAY, "r_rod", ns(19, 30)) == 0.4  # exactly at its stamp
    assert book.get(DAY, "r_rod", ns(20, 0)) == 0.4
    with pytest.raises(LookaheadError, match="60 s after"):
        book.get(DAY, "r_rod", ns(19, 29))


def test_the_planted_leak_is_refused():
    # The spec's test: a feature equal to the day's close, honestly stamped 16:00, asked for at 10:00.
    book = FeatureBook(table([("todays_close", 123.25, (20, 0))]))
    with pytest.raises(LookaheadError):
        book.get(DAY, "todays_close", ns(14, 0))


def test_a_feature_that_does_not_exist_is_a_different_error():
    book = FeatureBook(table([("r_rod", 0.4, (19, 30))]))
    with pytest.raises(FeatureMissingError):
        book.get(DAY, "r_lh", ns(20, 0))
    with pytest.raises(FeatureMissingError):
        book.get(date(2026, 6, 23), "r_rod", ns(20, 0))
    with pytest.raises(FeatureMissingError):
        FeatureBook().get(DAY, "r_rod", ns(20, 0))
    assert not issubclass(FeatureMissingError, LookaheadError) and not issubclass(LookaheadError, FeatureMissingError)


def test_a_malformed_table_is_refused():
    good = table([("r_rod", 0.4, (19, 30))])
    with pytest.raises(ValueError, match="missing"):
        FeatureBook(good.drop("available_at"))
    with pytest.raises(ValueError, match="appears twice"):
        FeatureBook(pl.concat([good, good]))
    with pytest.raises(ValueError, match="one root"):
        FeatureBook(pl.concat([good, good.with_columns(pl.lit("ES").alias("root"))]))
    with pytest.raises(ValueError, match="no value"):
        FeatureBook(good.with_columns(pl.lit(None, dtype=pl.Float64).alias("value")))
