from datetime import date
from pathlib import Path

import polars as pl
import pytest

from imom.data import (
    CONTRACT_BARS_COLUMNS,
    CurateError,
    SealedDataError,
    SealGuard,
    build_contract_bars,
    build_manifest,
    load_contract_bars,
    load_partitions,
    write_manifest,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
HEADER = "ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol"
ROWS = [
    "2022-01-02T23:00:00.000000000Z,33,1,3541,16356.000000000,16421.250000000,16356.000000000,16384.500000000,1024,NQH2",
    "2022-01-02T23:00:00.000000000Z,33,1,15986,-3.300000000,-3.300000000,-3.300000000,-3.300000000,2,NQH2-NQM2",
    "2022-01-02T23:00:00.000000000Z,33,1,2895,16381.000000000,16390.000000000,16381.000000000,16390.000000000,9,NQM2",
    "2022-01-03T14:30:00.000000000Z,33,1,3541,16400.000000000,16401.000000000,16399.750000000,16400.250000000,500,NQH2",
]


def make_source(tmp_path, rows, name="raw"):
    folder = tmp_path / name
    folder.mkdir()
    (folder / "bars.csv").write_text("\n".join([HEADER, *rows]) + "\n")
    (folder / "condition.json").write_text("[]")  # vendor side files are ignored by the build
    manifest = build_manifest(folder, dataset_id="GLBX.MDP3_ohlcv-1m_NQ.FUT_parent_20220101_20260617", vendor="databento",
                              request={}, fetched_at="2026-06-17T15:54:00+00:00", quoted_cost_usd=None,
                              partitions=("nq_dev",), sealed=False, n_rows=None)
    write_manifest(folder, manifest)
    return folder


def test_outrights_are_kept_and_spreads_are_counted(tmp_path):
    report = build_contract_bars(make_source(tmp_path, ROWS), tmp_path / "curated", root="NQ")
    assert report["table"] == "bars_1m_contracts" and report["rows"] == 3
    assert report["left_out"] == {"spread_rows": 1, "spread_symbols": 1}
    assert [c["symbol"] for c in report["contracts"]] == ["NQH2", "NQM2"]
    assert report["contracts"][0] == {"symbol": "NQH2", "instrument_id": 3541, "first_trade_date": "2022-01-03",
                                      "last_trade_date": "2022-01-03", "bars": 2}

    bars = pl.read_parquet(tmp_path / "curated" / "bars_1m_contracts" / "NQ" / "2022.parquet")
    assert tuple(bars.columns) == CONTRACT_BARS_COLUMNS
    assert bars.schema["ts_open"] == pl.Datetime("ns", "UTC") and bars.schema["volume"] == pl.UInt64
    first = bars.row(0, named=True)
    assert (first["symbol"], first["instrument_id"], first["close"], first["volume"]) == ("NQM2", 2895, 16390.0, 9)
    assert first["trade_date"] == date(2022, 1, 3)  # Sunday evening belongs to Monday


def test_unexpected_symbols_and_broken_id_mapping_stop_the_build(tmp_path):
    stray = ROWS + ["2022-01-03T14:31:00.000000000Z,33,1,77,1.0,1.0,1.0,1.0,1,ESH2"]
    with pytest.raises(CurateError, match="neither NQ outrights nor spreads"):
        build_contract_bars(make_source(tmp_path, stray, "stray"), tmp_path / "curated", root="NQ")
    two_ids = ROWS + ["2022-01-03T14:31:00.000000000Z,33,1,9999,16400.0,16400.0,16400.0,16400.0,1,NQH2"]
    with pytest.raises(CurateError, match="maps to several"):
        build_contract_bars(make_source(tmp_path, two_ids, "two_ids"), tmp_path / "curated", root="NQ")
    with pytest.raises(CurateError, match="share an"):
        build_contract_bars(make_source(tmp_path, ROWS + [ROWS[0]], "dup"), tmp_path / "curated", root="NQ")


def test_contract_bars_go_through_the_same_seal(tmp_path):
    data_root = tmp_path / "data"
    build_contract_bars(make_source(tmp_path, ROWS), data_root / "curated", root="NQ")
    guard = SealGuard(load_partitions(CONFIG), Ledger(tmp_path / "TRIAL_LEDGER.jsonl"))
    lazy = load_contract_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="dev", guard=guard, data_root=data_root)
    # sorted by time, then instrument id: at 23:00 NQM2 (id 2895) comes before NQH2 (id 3541)
    assert lazy.collect()["symbol"].to_list() == ["NQM2", "NQH2", "NQH2"]
    with pytest.raises(SealedDataError):
        load_contract_bars("NQ", date(2021, 6, 1), date(2022, 12, 31), purpose="dev", guard=guard, data_root=data_root)
    with pytest.raises(ValueError, match="imom.data.validate"):
        load_contract_bars("NQ", date(2022, 1, 1), date(2022, 12, 31), purpose="integrity", guard=guard, data_root=data_root)
