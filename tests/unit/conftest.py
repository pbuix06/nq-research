"""Shared fixtures: a synthetic raw dataset shaped like the legacy Databento bar files."""

from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest
from hypothesis import strategies as st

from imom.data import build_manifest, write_manifest


def raw_frame(rows, symbol="NQ.v.0"):
    """rows: (UTC 'YYYY-MM-DD HH:MM', instrument_id, close). Open, high and low are derived."""
    stamps = [datetime.strptime(ts, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc) for ts, _, _ in rows]
    closes = [float(c) for _, _, c in rows]
    return pl.DataFrame(
        {
            "rtype": pl.Series([33] * len(rows), dtype=pl.UInt8),
            "publisher_id": pl.Series([1] * len(rows), dtype=pl.UInt16),
            "instrument_id": pl.Series([i for _, i, _ in rows], dtype=pl.UInt32),
            "open": closes,
            "high": [c + 1.0 for c in closes],
            "low": [c - 1.0 for c in closes],
            "close": closes,
            "volume": pl.Series([10] * len(rows), dtype=pl.UInt64),
            "symbol": [symbol] * len(rows),
            "ts_event": pl.Series(stamps).cast(pl.Datetime("ns", "UTC")),
        }
    )


def legacy_tbbo_frame(rows):
    """rows: (UTC 'YYYY-MM-DD HH:MM:SS[.ffffff]', price, size, side, bid_px, ask_px, bid_sz, ask_sz).

    Shaped like the files the legacy code saved: eight columns, the timestamp last.
    """

    def stamp(text):
        fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in text else "%Y-%m-%d %H:%M:%S"
        return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)

    return pl.DataFrame(
        {
            "price": pl.Series([float(r[1]) for r in rows], dtype=pl.Float64),
            "size": pl.Series([r[2] for r in rows], dtype=pl.Int64),
            "side": pl.Series([r[3] for r in rows], dtype=pl.String),
            "bid_px": pl.Series([float(r[4]) for r in rows], dtype=pl.Float64),
            "ask_px": pl.Series([float(r[5]) for r in rows], dtype=pl.Float64),
            "bid_sz": pl.Series([r[6] for r in rows], dtype=pl.Int64),
            "ask_sz": pl.Series([r[7] for r in rows], dtype=pl.Int64),
            "ts": pl.Series([stamp(r[0]) for r in rows]).cast(pl.Datetime("ns", "UTC")),
        }
    )


@pytest.fixture
def make_raw(tmp_path):
    """Write frames as a raw dataset folder with a manifest, the way an adopted dataset looks."""

    def _make(frames: dict[str, pl.DataFrame], name: str = "raw_dataset") -> Path:
        folder = tmp_path / name
        folder.mkdir()
        for filename, frame in frames.items():
            frame.write_parquet(folder / filename)
        manifest = build_manifest(
            folder,
            dataset_id="GLBX.MDP3_ohlcv-1m_NQ.v.0_continuous_20100606_20260624",
            vendor="databento",
            request={"schema": "ohlcv-1m"},
            fetched_at="2026-07-03T03:36:00+00:00",
            quoted_cost_usd=None,
            partitions=("nq_dev", "nq_presample"),
            sealed=True,
            n_rows=None,
        )
        write_manifest(folder, manifest)
        return folder

    return _make


# ---- synthetic session tapes, shared by the feature and the strategy tests ----

TAPE_DAYS = [date(2026, 6, d) for d in (1, 2, 3, 4, 5, 8, 9, 10, 11, 12)]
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


prices = st.integers(min_value=380, max_value=420).map(lambda ticks: ticks / 4)  # 95.00 to 105.00 on a 0.25 grid


@st.composite
def random_tapes(draw):
    days = TAPE_DAYS[:7]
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
