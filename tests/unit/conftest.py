"""Shared fixtures: a synthetic raw dataset shaped like the legacy Databento bar files."""

from datetime import datetime, timezone
from pathlib import Path

import polars as pl
import pytest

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
