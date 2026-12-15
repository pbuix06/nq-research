"""Append-only, hash-chained ledger for trials and data-custody events.

Why a hash chain: the study's claims rest on "this was written down before the
data was looked at". Every row stores the SHA-256 of the row before it, so
editing, deleting or reordering any earlier row breaks every later hash and
`Ledger.verify()` fails. The file stays plain JSON Lines so it diffs in git.

Row layout (one JSON object per line):
    seq     1-based position in the file
    ts_utc  when the row was written
    record  row type: "note", "trial", "unseal", "access", ...
    ...     the payload, flat
    prev    hash of the previous row (64 zeros for the first row)
    hash    sha256(prev + canonical JSON of every other field)
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

GENESIS_HASH = "0" * 64
RESERVED_KEYS = frozenset({"seq", "ts_utc", "record", "prev", "hash"})


class LedgerError(Exception):
    """Base class for ledger failures."""


class LedgerCorruptError(LedgerError):
    """The hash chain does not verify: a row was edited, removed or reordered."""


def _jsonable(value: Any) -> Any:
    """Convert a payload to plain JSON types.

    NaN and infinity become null (JSON has no spelling for them), dates become
    ISO strings, numpy scalars and arrays become Python numbers and lists.
    """
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return [_jsonable(v) for v in sorted(value)]
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if hasattr(value, "tolist"):  # numpy scalar or array
        return _jsonable(value.tolist())
    raise TypeError(f"cannot store a {type(value).__name__} in the ledger")


def _canonical(row: dict[str, Any]) -> str:
    """One fixed spelling per row, so the hash does not depend on key order or spacing."""
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _digest(prev_hash: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + _canonical(body)).encode("utf-8")).hexdigest()


class Ledger:
    """A JSON Lines file that can only grow, and can prove that it only grew."""

    def __init__(self, path: str | Path, clock: Callable[[], datetime] | None = None) -> None:
        self.path = Path(path)
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def read(self) -> list[dict[str, Any]]:
        """Return every row, after checking the whole chain."""
        if not self.path.exists():
            return []
        rows: list[dict[str, Any]] = []
        prev = GENESIS_HASH
        with self.path.open(encoding="utf-8") as fh:
            for lineno, line in enumerate(fh, start=1):
                where = f"{self.path.name}:{lineno}"
                try:
                    row = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise LedgerCorruptError(f"{where}: not valid JSON") from exc
                if not isinstance(row, dict):
                    raise LedgerCorruptError(f"{where}: not a JSON object")
                if row.get("seq") != lineno:
                    raise LedgerCorruptError(f"{where}: seq is {row.get('seq')!r}, expected {lineno}")
                if row.get("prev") != prev:
                    raise LedgerCorruptError(f"{where}: does not follow the previous row")
                body = {k: v for k, v in row.items() if k != "hash"}
                if row.get("hash") != _digest(prev, body):
                    raise LedgerCorruptError(f"{where}: contents do not match the stored hash")
                prev = row["hash"]
                rows.append(row)
        return rows

    def verify(self) -> int:
        """Check the chain and return the number of rows."""
        return len(self.read())

    def find(self, record: str) -> list[dict[str, Any]]:
        return [row for row in self.read() if row["record"] == record]

    def append(self, record: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Add one row. Refuses to extend a ledger that does not verify."""
        clash = RESERVED_KEYS & payload.keys()
        if clash:
            raise LedgerError(f"payload uses reserved keys: {sorted(clash)}")
        rows = self.read()
        prev = rows[-1]["hash"] if rows else GENESIS_HASH
        stamp = self._clock().astimezone(timezone.utc).isoformat(timespec="seconds")
        body = {"seq": len(rows) + 1, "ts_utc": stamp, "record": record, **_jsonable(payload), "prev": prev}
        row = {**body, "hash": _digest(prev, body)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_canonical(row) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        return row
