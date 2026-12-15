import json

import pytest

from imom.data import (
    MANIFEST_NAME,
    ManifestError,
    ManifestMismatchError,
    build_manifest,
    read_manifest,
    sha256_file,
    verify_manifest,
    write_manifest,
)

DESCRIPTION = dict(
    dataset_id="GLBX.MDP3_ohlcv-1m_NQ.FUT_parent_20220101_20220201",
    vendor="fake",
    request={"dataset": "GLBX.MDP3", "schema": "ohlcv-1m", "symbols": ["NQ.FUT"]},
    fetched_at="2026-12-10T07:00:00+00:00",
    quoted_cost_usd=0.0,
    partitions=("nq_dev",),
    sealed=False,
    n_rows=1234,
)


@pytest.fixture
def dataset(tmp_path):
    folder = tmp_path / "dataset"
    (folder / "nested").mkdir(parents=True)
    (folder / "bars.dbn.zst").write_bytes(b"\x00\x01\x02 one-minute bars")
    (folder / "nested" / "definitions.dbn.zst").write_bytes(b"contract definitions")
    write_manifest(folder, build_manifest(folder, **DESCRIPTION))
    return folder


def test_known_hash():
    # sha256 of the empty input is a published constant.
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory() as tmp:
        empty = Path(tmp) / "empty"
        empty.write_bytes(b"")
        assert sha256_file(empty) == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_round_trip_and_verify(dataset):
    manifest = verify_manifest(dataset)
    assert [f.path for f in manifest.files] == ["bars.dbn.zst", "nested/definitions.dbn.zst"]
    assert manifest.files[0].bytes == len(b"\x00\x01\x02 one-minute bars")
    assert manifest.n_rows == 1234 and manifest.partitions == ("nq_dev",) and manifest.sealed is False
    assert manifest == read_manifest(dataset)
    assert len(manifest.manifest_hash) == 64


def test_one_flipped_byte_is_detected(dataset):
    path = dataset / "bars.dbn.zst"
    data = bytearray(path.read_bytes())
    data[0] ^= 0x01
    path.write_bytes(bytes(data))
    with pytest.raises(ManifestMismatchError, match="bars.dbn.zst"):
        verify_manifest(dataset)


def test_missing_and_extra_files_are_detected(dataset):
    (dataset / "stray.csv").write_text("x")
    with pytest.raises(ManifestMismatchError, match="stray.csv"):
        verify_manifest(dataset)
    (dataset / "stray.csv").unlink()
    (dataset / "nested" / "definitions.dbn.zst").unlink()
    with pytest.raises(ManifestMismatchError, match="definitions"):
        verify_manifest(dataset)


def test_finder_litter_is_ignored(dataset):
    (dataset / ".DS_Store").write_bytes(b"finder")
    verify_manifest(dataset)


def test_editing_the_manifest_is_detected(dataset):
    path = dataset / MANIFEST_NAME
    raw = json.loads(path.read_text())
    raw["quoted_cost_usd"] = 99.0
    path.write_text(json.dumps(raw))
    with pytest.raises(ManifestError, match="edited"):
        read_manifest(dataset)


def test_manifest_is_written_once(dataset):
    with pytest.raises(ManifestError, match="written once"):
        write_manifest(dataset, build_manifest(dataset, **DESCRIPTION))


def test_hash_stands_for_the_content(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for folder, payload in ((a, b"same"), (b, b"same")):
        folder.mkdir()
        (folder / "f.bin").write_bytes(payload)
    assert build_manifest(a, **DESCRIPTION).manifest_hash == build_manifest(b, **DESCRIPTION).manifest_hash
    (b / "f.bin").write_bytes(b"different")
    assert build_manifest(a, **DESCRIPTION).manifest_hash != build_manifest(b, **DESCRIPTION).manifest_hash


def test_empty_folder_and_missing_manifest_are_refused(tmp_path):
    with pytest.raises(ManifestError, match="no data files"):
        build_manifest(tmp_path, **DESCRIPTION)
    with pytest.raises(ManifestError, match="no imom_manifest.json"):
        read_manifest(tmp_path)
    (tmp_path / MANIFEST_NAME).write_text("{not json")
    with pytest.raises(ManifestError, match="malformed"):
        read_manifest(tmp_path)
