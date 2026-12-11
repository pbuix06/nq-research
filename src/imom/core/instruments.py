"""Contract constants. Facts of the contract specification, not assumptions of the study."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Instrument:
    root: str
    tick_size: float  # smallest price step, in index points
    multiplier: float  # US dollars per index point, per contract

    @property
    def tick_value(self) -> float:
        return self.tick_size * self.multiplier


INSTRUMENTS = {
    "NQ": Instrument("NQ", tick_size=0.25, multiplier=20.0),  # E-mini Nasdaq-100: $5 a tick
    "MNQ": Instrument("MNQ", tick_size=0.25, multiplier=2.0),  # Micro E-mini Nasdaq-100: $0.50 a tick
}


def instrument(root: str) -> Instrument:
    try:
        return INSTRUMENTS[root]
    except KeyError:
        raise KeyError(f"no contract constants for {root!r}; add them to imom.core.instruments") from None
