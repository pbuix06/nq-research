import os
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from imom.data import (
    FetchPolicyError,
    FetchRequest,
    RawDataExistsError,
    SealedDataError,
    SealGuard,
    adopt_legacy,
    load_partitions,
    sha256_file,
    verify_manifest,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
DOWNLOADED = datetime(2026, 7, 3, 3, 36, tzinfo=timezone.utc).timestamp()
REQUEST = FetchRequest("GLBX.MDP3", "ohlcv-1m", ("NQ.v.0",), "continuous", date(2010, 6, 6), date(2026, 6, 24))


@pytest.fixture
def env(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    files = []
    for name, payload in (("2010.parquet", b"first year"), ("2011.parquet", b"second year")):
        path = legacy / name
        path.write_bytes(payload)
        os.utime(path, (DOWNLOADED, DOWNLOADED))
        files.append(path)
    ledger = Ledger(tmp_path / "TRIAL_LEDGER.jsonl")
    return dict(
        files=files,
        origin="futures-orderflow-trading/data/NQ/ohlcv1m",
        vendor="databento",
        guard=SealGuard(load_partitions(CONFIG), ledger),
        ledger=ledger,
        data_root=tmp_path / "data",
        repo_root=tmp_path,
    )


def test_legacy_files_are_copied_into_dated_sealed_custody(env):
    before = {f: sha256_file(f) for f in env["files"]}
    manifest = adopt_legacy(REQUEST, **env)

    folder = env["data_root"] / "sealed" / "2026-07-03" / REQUEST.dataset_id
    assert verify_manifest(folder) == manifest
    assert [f.path for f in manifest.files] == ["2010.parquet", "2011.parquet"]
    assert manifest.sealed and manifest.partitions == ("nq_dev", "nq_presample")
    assert manifest.quoted_cost_usd is None and manifest.fetched_at == "2026-07-03T03:36:00+00:00"
    assert manifest.request["origin"] == "futures-orderflow-trading/data/NQ/ohlcv1m"
    assert {f: sha256_file(f) for f in env["files"]} == before  # the originals are untouched

    (row,) = env["ledger"].find("adopt")
    assert row["manifest_hash"] == manifest.manifest_hash and row["n_files"] == 2
    assert row["folder"] == f"sealed/2026-07-03/{REQUEST.dataset_id}"


def test_adoption_never_overwrites(env):
    adopt_legacy(REQUEST, **env)
    with pytest.raises(RawDataExistsError):
        adopt_legacy(REQUEST, **env)
    assert len(env["ledger"].find("adopt")) == 1


def test_adoption_obeys_the_same_policy_as_a_download(env):
    undeclared = FetchRequest("GLBX.MDP3", "ohlcv-1m", ("ZN.v.0",), "continuous", date(2020, 1, 2), date(2020, 2, 1))
    with pytest.raises(SealedDataError, match="default deny"):
        adopt_legacy(undeclared, **env)
    gated = FetchRequest("GLBX.MDP3", "ohlcv-1m", ("ES.v.0",), "continuous", date(2020, 1, 2), date(2020, 2, 1))
    with pytest.raises(FetchPolicyError, match="prereg-v1"):
        adopt_legacy(gated, **env)
    assert not env["data_root"].exists() and env["ledger"].read() == []


def test_bad_file_lists_are_refused(env, tmp_path):
    with pytest.raises(ValueError, match="no files"):
        adopt_legacy(REQUEST, **{**env, "files": []})
    with pytest.raises(FileNotFoundError):
        adopt_legacy(REQUEST, **{**env, "files": [tmp_path / "missing.parquet"]})
    twin = tmp_path / "other"
    twin.mkdir()
    (twin / "2010.parquet").write_bytes(b"same name")
    with pytest.raises(ValueError, match="share a name"):
        adopt_legacy(REQUEST, **{**env, "files": [env["files"][0], twin / "2010.parquet"]})
