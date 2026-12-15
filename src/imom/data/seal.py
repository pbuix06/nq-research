"""Sealed-data guard.

The confirmatory samples are only worth something if nothing derived from their
returns is seen before the hypotheses are frozen. This module is the tripwire:
every data load states its purpose, and a sealed partition raises until the
ledger holds an `unseal` row for that partition and that hypothesis.

Purposes
    integrity  structural checks (counts, gaps, timestamps). Allowed on sealed
               data; the validation code must not return a return series.
    dev        development work. Open partitions only.
    confirm    a pre-registered test. Needs an unseal row; every access is logged.
    holdout    the forward check. Same, for partitions with role "holdout".

It is a tripwire, not a lock: someone determined can read the files directly.
The point is that doing so by accident is impossible and doing so on purpose
leaves either a ledger row or a visible bypass in the code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Literal

import yaml

from imom.ledger import Ledger

Purpose = Literal["integrity", "dev", "confirm", "holdout"]
Role = Literal["dev", "confirm", "holdout"]
_PURPOSES = ("integrity", "dev", "confirm", "holdout")
_ROLES = ("dev", "confirm", "holdout")
_COMMIT = re.compile(r"[0-9a-f]{40}")


class SealedDataError(PermissionError):
    """The request touches data that is sealed, or not declared at all."""


@dataclass(frozen=True)
class Partition:
    id: str
    roots: frozenset[str]  # "*" matches every root
    start: date  # first session date, inclusive
    end: date | None  # last session date, inclusive; None = open-ended
    role: Role
    note: str = ""
    fetch_requires_tag: str | None = None  # git tag that must exist before download

    @property
    def sealed(self) -> bool:
        return self.role != "dev"

    def covers_root(self, root: str) -> bool:
        return "*" in self.roots or root in self.roots

    def overlaps(self, start: date, end: date) -> bool:
        return self.start <= end and (self.end is None or self.end >= start)


def _as_date(value: Any) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def load_partitions(path: str | Path) -> tuple[Partition, ...]:
    """Read and validate configs/partitions.yaml."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError(f"{path}: expected 'version: 1'")
    partitions: list[Partition] = []
    for item in raw.get("partitions") or []:
        part = Partition(
            id=str(item["id"]),
            roots=frozenset(str(r) for r in item["roots"]),
            start=_as_date(item["start"]),
            end=None if item.get("end") is None else _as_date(item["end"]),
            role=item["role"],
            note=str(item.get("note", "")).strip(),
            fetch_requires_tag=None if item.get("fetch_requires_tag") is None else str(item["fetch_requires_tag"]),
        )
        if part.role not in _ROLES:
            raise ValueError(f"partition {part.id}: role must be one of {_ROLES}")
        if not part.roots:
            raise ValueError(f"partition {part.id}: no roots")
        if part.end is not None and part.end < part.start:
            raise ValueError(f"partition {part.id}: end before start")
        if any(part.id == other.id for other in partitions):
            raise ValueError(f"duplicate partition id {part.id}")
        partitions.append(part)
    if not partitions:
        raise ValueError(f"{path}: no partitions declared")
    return tuple(partitions)


class SealGuard:
    """Decides whether a data request may proceed, and logs confirmatory access."""

    def __init__(self, partitions: tuple[Partition, ...], ledger: Ledger) -> None:
        self.partitions = partitions
        self.ledger = ledger
        self._by_id = {p.id: p for p in partitions}

    def authorize(
        self,
        *,
        root: str,
        start: date,
        end: date,
        purpose: Purpose,
        hypothesis: str | None = None,
    ) -> tuple[str, ...]:
        """Return the ids of the partitions touched, or raise SealedDataError."""
        if purpose not in _PURPOSES:
            raise ValueError(f"purpose must be one of {_PURPOSES}, got {purpose!r}")
        touched = self.touched(root=root, start=start, end=end)
        ids = tuple(p.id for p in touched)
        sealed = [p for p in touched if p.sealed]

        if purpose == "integrity" or not sealed:
            return ids
        if purpose == "dev":
            names = ", ".join(p.id for p in sealed)
            raise SealedDataError(f"{root} {start}..{end} touches sealed partition(s): {names}")

        # confirm or holdout, on at least one sealed partition
        if not hypothesis:
            raise ValueError("confirm and holdout access must name the hypothesis being tested")
        unsealed = self._unsealed()
        for part in sealed:
            if part.role != purpose:
                raise SealedDataError(f"partition {part.id} has role {part.role!r}; purpose {purpose!r} cannot open it")
            if (part.id, hypothesis) not in unsealed:
                raise SealedDataError(f"partition {part.id} is sealed for {hypothesis}: no unseal row in the ledger")
        for part in sealed:
            self.ledger.append(
                "access",
                {
                    "partition": part.id,
                    "hypothesis": hypothesis,
                    "purpose": purpose,
                    "root": root,
                    "start": start,
                    "end": end,
                },
            )
        return ids

    def touched(self, *, root: str, start: date, end: date) -> tuple[Partition, ...]:
        """Partitions that a request for `root` from session `start` to session `end` falls in.

        Raises SealedDataError if any date in the range is undeclared (default deny).
        """
        if start > end:
            raise ValueError("start is after end")
        found = [p for p in self.partitions if p.covers_root(root) and p.overlaps(start, end)]
        self._require_declared(root, start, end, found)
        return tuple(found)

    def unseal(self, *, partition_id: str, hypothesis: str, prereg_commit: str, reason: str) -> dict[str, Any]:
        """Open one sealed partition for one hypothesis, citing the pre-registration commit."""
        part = self._by_id.get(partition_id)
        if part is None:
            raise ValueError(f"unknown partition {partition_id!r}")
        if not part.sealed:
            raise ValueError(f"partition {partition_id} is already open (role dev)")
        if not _COMMIT.fullmatch(prereg_commit):
            raise ValueError("prereg_commit must be a full 40-character lowercase commit hash")
        if not hypothesis or not reason:
            raise ValueError("hypothesis and reason are required")
        if (partition_id, hypothesis) in self._unsealed():
            raise SealedDataError(f"{partition_id} is already unsealed for {hypothesis}; a second run is a new trial")
        return self.ledger.append(
            "unseal",
            {"partition": partition_id, "hypothesis": hypothesis, "prereg_commit": prereg_commit, "reason": reason},
        )

    def _unsealed(self) -> set[tuple[str, str]]:
        return {(row["partition"], row["hypothesis"]) for row in self.ledger.find("unseal")}

    @staticmethod
    def _require_declared(root: str, start: date, end: date, touched: list[Partition]) -> None:
        """Default deny: every session date in the request must fall in some partition."""
        cursor = start
        for part in sorted(touched, key=lambda p: p.start):
            if part.start > cursor:
                break
            if part.end is None or part.end >= end:
                return
            if part.end >= cursor:
                cursor = part.end + timedelta(days=1)
        raise SealedDataError(f"{root} {cursor}..{end} is not declared in any partition (default deny)")
