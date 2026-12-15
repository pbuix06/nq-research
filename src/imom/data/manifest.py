"""Dataset manifests: what was fetched, when, at what quoted cost, and a hash of every file.

Raw vendor files are immutable. A manifest is written once, next to the files.
`verify_manifest` re-hashes the folder, so one changed byte, a missing file or an
extra file is caught before the data is used.

The file is called imom_manifest.json because Databento's own batch downloads ship
a manifest.json of their own.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MANIFEST_NAME = "imom_manifest.json"
_IGNORED_NAMES = frozenset({".DS_Store"})  # Finder litter; not data


class ManifestError(Exception):
    """A manifest is missing, malformed, or was edited after it was written."""


class ManifestMismatchError(ManifestError):
    """The files on disk are not the files the manifest describes."""


def sha256_file(path: Path, chunk_bytes: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(chunk_bytes):
            digest.update(block)
    return digest.hexdigest()


def _canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


@dataclass(frozen=True)
class FileEntry:
    path: str  # relative to the dataset folder, forward slashes
    bytes: int
    sha256: str


@dataclass(frozen=True)
class Manifest:
    dataset_id: str
    vendor: str
    request: dict[str, Any]
    fetched_at: str  # UTC, ISO 8601
    quoted_cost_usd: float | None  # None when adopted data has no recorded quote
    partitions: tuple[str, ...]
    sealed: bool
    n_rows: int | None
    files: tuple[FileEntry, ...]

    def body(self) -> dict[str, Any]:
        return {
            "dataset_id": self.dataset_id,
            "vendor": self.vendor,
            "request": self.request,
            "fetched_at": self.fetched_at,
            "quoted_cost_usd": self.quoted_cost_usd,
            "partitions": list(self.partitions),
            "sealed": self.sealed,
            "n_rows": self.n_rows,
            "files": [{"path": f.path, "bytes": f.bytes, "sha256": f.sha256} for f in self.files],
        }

    @property
    def manifest_hash(self) -> str:
        """One hash that stands for the whole dataset: every file hash plus the request."""
        return hashlib.sha256(_canonical(self.body()).encode("utf-8")).hexdigest()


def _data_files(folder: Path) -> list[Path]:
    own = folder / MANIFEST_NAME
    return sorted(p for p in folder.rglob("*") if p.is_file() and p != own and p.name not in _IGNORED_NAMES)


def build_manifest(
    folder: Path,
    *,
    dataset_id: str,
    vendor: str,
    request: dict[str, Any],
    fetched_at: str,
    quoted_cost_usd: float | None,
    partitions: tuple[str, ...],
    sealed: bool,
    n_rows: int | None,
) -> Manifest:
    """Hash every file under `folder` and describe the dataset."""
    files = _data_files(folder)
    if not files:
        raise ManifestError(f"{folder}: no data files to describe")
    entries = tuple(
        FileEntry(path=p.relative_to(folder).as_posix(), bytes=p.stat().st_size, sha256=sha256_file(p)) for p in files
    )
    return Manifest(
        dataset_id=dataset_id,
        vendor=vendor,
        request=request,
        fetched_at=fetched_at,
        quoted_cost_usd=None if quoted_cost_usd is None else float(quoted_cost_usd),
        partitions=tuple(partitions),
        sealed=bool(sealed),
        n_rows=n_rows,
        files=entries,
    )


def write_manifest(folder: Path, manifest: Manifest) -> Path:
    """Write the manifest once. An existing manifest is never replaced."""
    path = folder / MANIFEST_NAME
    if path.exists():
        raise ManifestError(f"{path} already exists; manifests are written once")
    payload = {**manifest.body(), "manifest_hash": manifest.manifest_hash}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def read_manifest(folder: Path) -> Manifest:
    """Load a manifest and check that the manifest file itself was not edited."""
    path = folder / MANIFEST_NAME
    if not path.exists():
        raise ManifestError(f"{folder}: no {MANIFEST_NAME}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        stored_hash = raw.pop("manifest_hash")
        manifest = Manifest(
            dataset_id=raw["dataset_id"],
            vendor=raw["vendor"],
            request=raw["request"],
            fetched_at=raw["fetched_at"],
            quoted_cost_usd=raw["quoted_cost_usd"],
            partitions=tuple(raw["partitions"]),
            sealed=raw["sealed"],
            n_rows=raw["n_rows"],
            files=tuple(FileEntry(**entry) for entry in raw["files"]),
        )
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ManifestError(f"{path}: malformed manifest") from exc
    if manifest.manifest_hash != stored_hash:
        raise ManifestError(f"{path}: contents do not match the stored manifest_hash (edited after writing)")
    return manifest


def verify_manifest(folder: Path) -> Manifest:
    """Re-hash the folder against its manifest. Returns the manifest if everything matches."""
    manifest = read_manifest(folder)
    listed = {entry.path: entry for entry in manifest.files}
    on_disk = {p.relative_to(folder).as_posix(): p for p in _data_files(folder)}
    missing = sorted(listed.keys() - on_disk.keys())
    extra = sorted(on_disk.keys() - listed.keys())
    if missing or extra:
        raise ManifestMismatchError(f"{folder}: missing files {missing}, unlisted files {extra}")
    for name, entry in listed.items():
        path = on_disk[name]
        if path.stat().st_size != entry.bytes or sha256_file(path) != entry.sha256:
            raise ManifestMismatchError(f"{folder}: {name} has changed since it was fetched")
    return manifest
