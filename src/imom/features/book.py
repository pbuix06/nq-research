"""Serving features to a rule, with the look-ahead guard in the only place a rule can reach.

A `FeatureBook` is the long `session_features` table turned into a lookup. `get` hands a
value out only if its `available_at` is at or before the asking time. Asking earlier
raises LookaheadError: the planted-leak test of the spec rests on this.
"""

from __future__ import annotations

from datetime import date

import polars as pl

from imom.core import FeatureMissingError, LookaheadError

from .session import FEATURE_COLUMNS


class FeatureBook:
    def __init__(self, table: pl.DataFrame | None = None) -> None:
        self._rows: dict[tuple[date, str], tuple[float, int]] = {}
        if table is None:
            return
        missing = sorted(set(FEATURE_COLUMNS) - set(table.columns))
        if missing:
            raise ValueError(f"not a session_features table: missing {missing}")
        if table["root"].n_unique() > 1:
            raise ValueError("a feature book holds one root")
        stamped = table.select(
            "session_date", "feature", "value", pl.col("available_at").cast(pl.Datetime("ns", "UTC")).dt.epoch("ns").alias("at")
        )
        for day, name, value, at in stamped.iter_rows():
            if value is None or at is None:
                raise ValueError(f"{name} on {day} has no value or no available_at")
            if (day, name) in self._rows:
                raise ValueError(f"{name} on {day} appears twice")
            self._rows[(day, name)] = (float(value), int(at))

    def __len__(self) -> int:
        return len(self._rows)

    def get(self, session_date: date, name: str, now_ns: int) -> float:
        """The value of `name` for that session, as a rule deciding at `now_ns` may see it."""
        try:
            value, at = self._rows[(session_date, name)]
        except KeyError:
            raise FeatureMissingError(f"{name} does not exist for {session_date}") from None
        if at > now_ns:
            raise LookaheadError(f"{name} for {session_date} is known {(at - now_ns) / 1e9:.0f} s after the decision time")
        return value
