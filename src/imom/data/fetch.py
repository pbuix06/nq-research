"""Fetching vendor data: quote first, refuse above the cost guard, store immutably, log custody.

Vendor-neutral on purpose. A vendor adapter implements `VendorClient`; the tests use a
fake one, so they need no network, API key or vendor package.

What `fetch` guarantees
    1. Default deny applies to downloads too: an instrument or date range that
       configs/partitions.yaml does not declare cannot be fetched.
    2. A partition may name a git tag that must exist first. The never-downloaded
       instruments wait for the pre-registration tag this way.
    3. The vendor is asked for a price before any download. Above `max_cost_usd`
       nothing is downloaded.
    4. Files land in a dated folder that is never overwritten:
           data/raw/<fetch date>/<dataset id>/      no sealed partition is touched
           data/sealed/<fetch date>/<dataset id>/   at least one sealed partition is touched
    5. A manifest with a SHA-256 per file is written next to the files, and one `fetch`
       row goes into the ledger, so the order of "tag" and "download" can be shown later.

Dates: a request is in UTC calendar dates, partitions are in session dates. Regular
trading hours fall inside one UTC date, so for this RTH-only study the two coincide.
Overnight bars next to a partition boundary belong to the following session; no
hypothesis in the study uses them. (Owner to confirm at pre-registration: DECISIONS D-011.)
"""

from __future__ import annotations

import math
import re
import shutil
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol

from imom.ledger import Ledger, tag_commit

from .manifest import Manifest, build_manifest, write_manifest
from .seal import Partition, SealGuard

_STYPES = ("parent", "continuous")
_SYMBOL = re.compile(r"[A-Z0-9]+\.[A-Za-z0-9.]+")  # ROOT.SUFFIX, e.g. NQ.FUT or NQ.v.0
_SAFE_NAME = re.compile(r"[A-Za-z0-9._-]+")


class CostGuardError(RuntimeError):
    """The vendor's quote is above the caller's limit. Nothing was downloaded."""


class FetchPolicyError(PermissionError):
    """A precondition for downloading this data is not met, for example a missing git tag."""


class RawDataExistsError(FileExistsError):
    """The destination folder already exists. Raw data is never overwritten."""


@dataclass(frozen=True)
class FetchRequest:
    dataset: str  # e.g. "GLBX.MDP3"
    schema: str  # e.g. "ohlcv-1m", "definition", "tbbo"
    symbols: tuple[str, ...]  # ("NQ.FUT",) with stype parent, ("NQ.v.0",) with stype continuous
    stype_in: str  # "parent" or "continuous"
    start: date  # first UTC date, inclusive
    end: date  # UTC date, exclusive (the vendor's convention)

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbols", tuple(self.symbols))
        if not _SAFE_NAME.fullmatch(self.dataset) or not _SAFE_NAME.fullmatch(self.schema):
            raise ValueError("dataset and schema must be plain names")
        if self.stype_in not in _STYPES:
            raise ValueError(f"stype_in must be one of {_STYPES}; raw symbols are not supported")
        if not self.symbols:
            raise ValueError("at least one symbol is required")
        for symbol in self.symbols:
            if not _SYMBOL.fullmatch(symbol):
                raise ValueError(f"symbol {symbol!r} is not of the form ROOT.SUFFIX (NQ.FUT, NQ.v.0)")
        if self.start >= self.end:
            raise ValueError("start must be before end (end is exclusive)")

    @property
    def roots(self) -> tuple[str, ...]:
        """Product roots, the unit the partitions are declared in: NQ.FUT -> NQ."""
        return tuple(sorted({symbol.split(".", 1)[0] for symbol in self.symbols}))

    @property
    def last_day(self) -> date:
        return self.end - timedelta(days=1)

    @property
    def dataset_id(self) -> str:
        """Deterministic folder name: the same request always maps to the same id."""
        return "_".join(
            [self.dataset, self.schema, "+".join(self.symbols), self.stype_in, f"{self.start:%Y%m%d}", f"{self.end:%Y%m%d}"]
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "schema": self.schema,
            "symbols": list(self.symbols),
            "stype_in": self.stype_in,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }


@dataclass(frozen=True)
class DownloadResult:
    n_rows: int | None = None  # filled by the adapter when counting is cheap


class VendorClient(Protocol):
    """What a vendor adapter must provide."""

    name: str

    def quote_usd(self, request: FetchRequest) -> float:
        """Price of the request in US dollars. Must not download or bill anything."""

    def download(self, request: FetchRequest, folder: Path) -> DownloadResult:
        """Write the request's raw files into `folder` (which exists and is empty)."""


@dataclass(frozen=True)
class FetchPlan:
    request: FetchRequest
    quote_usd: float
    partitions: tuple[str, ...]
    sealed: bool
    dest: Path
    at: datetime


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def touched_partitions(request: FetchRequest, *, guard: SealGuard, repo_root: str | Path) -> dict[str, Partition]:
    """Partitions a request falls in, after the default-deny check and the tag check."""
    touched: dict[str, Partition] = {}
    for root in request.roots:
        for part in guard.touched(root=root, start=request.start, end=request.last_day):
            touched[part.id] = part
    for part in touched.values():
        tag = part.fetch_requires_tag
        if tag and tag_commit(repo_root, tag) is None:
            raise FetchPolicyError(f"partition {part.id} may only be brought in after git tag {tag!r} exists")
    return touched


def plan_fetch(
    request: FetchRequest,
    *,
    client: VendorClient,
    guard: SealGuard,
    data_root: str | Path,
    repo_root: str | Path,
    clock: Callable[[], datetime] = _utc_now,
) -> FetchPlan:
    """Check policy and ask the vendor for a price. Downloads nothing, writes nothing."""
    touched = touched_partitions(request, guard=guard, repo_root=repo_root)

    now = clock().astimezone(timezone.utc)
    sealed = any(part.sealed for part in touched.values())
    dest = Path(data_root) / ("sealed" if sealed else "raw") / now.date().isoformat() / request.dataset_id
    if dest.exists():
        raise RawDataExistsError(f"{dest} already exists; a re-fetch on another day gets its own dated folder")

    quote = float(client.quote_usd(request))
    if not math.isfinite(quote) or quote < 0:
        raise ValueError(f"the vendor returned an unusable quote: {quote!r}")
    return FetchPlan(request=request, quote_usd=quote, partitions=tuple(sorted(touched)), sealed=sealed, dest=dest, at=now)


def fetch(
    request: FetchRequest,
    *,
    client: VendorClient,
    guard: SealGuard,
    ledger: Ledger,
    data_root: str | Path,
    repo_root: str | Path,
    max_cost_usd: float,
    clock: Callable[[], datetime] = _utc_now,
) -> Manifest:
    """Download one dataset under the guarantees listed in the module docstring."""
    if not math.isfinite(max_cost_usd) or max_cost_usd < 0:
        raise ValueError("max_cost_usd must be a non-negative number")
    plan = plan_fetch(request, client=client, guard=guard, data_root=data_root, repo_root=repo_root, clock=clock)
    if plan.quote_usd > max_cost_usd:
        raise CostGuardError(
            f"quote ${plan.quote_usd:.2f} is above the limit ${max_cost_usd:.2f} "
            f"for {request.dataset_id}; nothing was downloaded"
        )

    partial = plan.dest.with_name(plan.dest.name + ".partial")
    if partial.exists():
        shutil.rmtree(partial)  # left behind by an interrupted download of this same request
    partial.mkdir(parents=True)
    result = client.download(request, partial)
    manifest = build_manifest(
        partial,
        dataset_id=request.dataset_id,
        vendor=client.name,
        request=request.as_dict(),
        fetched_at=plan.at.isoformat(timespec="seconds"),
        quoted_cost_usd=plan.quote_usd,
        partitions=plan.partitions,
        sealed=plan.sealed,
        n_rows=result.n_rows,
    )
    write_manifest(partial, manifest)
    partial.rename(plan.dest)

    ledger.append(
        "fetch",
        {
            "dataset_id": request.dataset_id,
            "vendor": client.name,
            "manifest_hash": manifest.manifest_hash,
            "quoted_cost_usd": plan.quote_usd,
            "partitions": list(plan.partitions),
            "sealed": plan.sealed,
            "folder": plan.dest.relative_to(Path(data_root)).as_posix(),
            "n_files": len(manifest.files),
        },
    )
    return manifest
