"""Adopting data that was downloaded before this repository existed.

Legacy files are copied, never moved, into the dated store. They get a manifest and a
ledger row, so they are under the same custody as a fresh download, and this study no
longer depends on what happens to the legacy folders.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timezone
from pathlib import Path

from imom.ledger import Ledger

from .fetch import FetchRequest, RawDataExistsError, touched_partitions
from .manifest import Manifest, build_manifest, write_manifest
from .seal import SealGuard


def adopt_legacy(
    request: FetchRequest,
    *,
    files: list[Path],
    origin: str,
    vendor: str,
    guard: SealGuard,
    ledger: Ledger,
    data_root: str | Path,
    repo_root: str | Path,
) -> Manifest:
    """Copy `files` into the store as the dataset that `request` describes.

    `request` states what was originally asked of the vendor. The folder is dated by
    the newest file's modification time, the best record left of the original download.
    """
    if not files:
        raise ValueError("no files to adopt")
    absent = [str(f) for f in files if not f.is_file()]
    if absent:
        raise FileNotFoundError(f"missing legacy files: {absent}")
    if len({f.name for f in files}) != len(files):
        raise ValueError("two legacy files share a name")

    touched = touched_partitions(request, guard=guard, repo_root=repo_root)
    sealed = any(part.sealed for part in touched.values())
    fetched = datetime.fromtimestamp(max(f.stat().st_mtime for f in files), tz=timezone.utc)
    dest = Path(data_root) / ("sealed" if sealed else "raw") / fetched.date().isoformat() / request.dataset_id
    if dest.exists():
        raise RawDataExistsError(f"{dest} already exists; raw data is never overwritten")

    partial = dest.with_name(dest.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)
    partial.mkdir(parents=True)
    for source in sorted(files):
        shutil.copyfile(source, partial / source.name)
    manifest = build_manifest(
        partial,
        dataset_id=request.dataset_id,
        vendor=vendor,
        request={**request.as_dict(), "origin": origin, "fetched_at_basis": "newest file modification time"},
        fetched_at=fetched.isoformat(timespec="seconds"),
        quoted_cost_usd=None,
        partitions=tuple(sorted(touched)),
        sealed=sealed,
        n_rows=None,
    )
    write_manifest(partial, manifest)
    partial.rename(dest)

    ledger.append(
        "adopt",
        {
            "dataset_id": request.dataset_id,
            "vendor": vendor,
            "origin": origin,
            "manifest_hash": manifest.manifest_hash,
            "partitions": list(manifest.partitions),
            "sealed": sealed,
            "folder": dest.relative_to(Path(data_root)).as_posix(),
            "n_files": len(manifest.files),
        },
    )
    return manifest
