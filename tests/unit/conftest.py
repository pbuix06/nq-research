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
