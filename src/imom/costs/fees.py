"""The fee table: what one contract costs per side in commission, exchange and regulatory fees.

The numbers live in configs/fees.yaml with the date they were checked and where they were
read. This module only loads them and answers "what does this trade pay".

Today's fees are applied to all of history. The study has no fee history, and the spec's
cost floor is defined with current fees; a trade dated on or before the check date pays
the fees in force on the check date. A later trade pays the entry in force on its own date.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import yaml


class FeeError(ValueError):
    """The fee table is malformed, or does not cover what was asked."""


@dataclass(frozen=True)
class FeeBreakdown:
    commission: float
    exchange: float
    regulatory: float

    @property
    def per_side(self) -> float:
        return self.commission + self.exchange + self.regulatory


def _as_date(value: Any, what: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise FeeError(f"{what} is not a date: {value!r}") from exc


def _money(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise FeeError(f"{what} must be a non-negative number, got {value!r}")
    return float(value)


class FeeSchedule:
    def __init__(self, *, checked_on: date, entries: list[tuple[date, dict[str, FeeBreakdown]]], broker: str = "", status: str = "") -> None:
        if not entries:
            raise FeeError("the fee table has no entry")
        self.checked_on = checked_on
        self.broker = broker
        self.status = status
        self._entries = sorted(entries, key=lambda e: e[0])
        starts = [start for start, _ in self._entries]
        if len(set(starts)) != len(starts):
            raise FeeError("two fee entries start on the same date")
        if starts[0] > checked_on:
            raise FeeError(f"no fee entry is in force on the check date {checked_on}")

    @classmethod
    def load(cls, path: str | Path) -> FeeSchedule:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or "schedule" not in raw or "checked_on" not in raw:
            raise FeeError(f"{path}: expected `checked_on` and `schedule`")
        entries = []
        for item in raw["schedule"]:
            start = _as_date(item.get("effective_from"), "effective_from")
            regulatory = _money(item.get("regulatory"), f"regulatory fee from {start}")
            contracts = item.get("contracts") or {}
            if not contracts:
                raise FeeError(f"the entry from {start} lists no contract")
            fees = {
                root: FeeBreakdown(
                    commission=_money(row.get("commission"), f"{root} commission from {start}"),
                    exchange=_money(row.get("exchange"), f"{root} exchange fee from {start}"),
                    regulatory=regulatory,
                )
                for root, row in contracts.items()
            }
            entries.append((start, fees))
        return cls(
            checked_on=_as_date(raw["checked_on"], "checked_on"),
            entries=entries,
            broker=str(raw.get("broker", "")),
            status=str(raw.get("status", "")),
        )

    def breakdown(self, root: str, on: date) -> FeeBreakdown:
        """Fees of one contract, one side, for a trade dated `on`."""
        effective = max(on, self.checked_on)
        in_force = [fees for start, fees in self._entries if start <= effective]
        table = in_force[-1]
        if root not in table:
            raise FeeError(f"the fee table has no entry for {root}")
        return table[root]

    def fees(self, root: str, qty: int, on: date) -> float:
        """US dollars for `qty` contracts, one side."""
        if qty <= 0:
            raise FeeError("qty must be positive")
        return qty * self.breakdown(root, on).per_side
