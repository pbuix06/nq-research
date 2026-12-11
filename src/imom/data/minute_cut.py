"""Do the one-minute bars and the trade records cut the minute at the same moment?

Bars and records come from the same trades, yet some minutes differ in volume. The
signature looked for here: the records hold k contracts more than the bar in one minute
and exactly k fewer in the next. That is what a bar built on a slightly later clock
gives: trades stamped just before the boundary are counted in the following bar.

For every such pair the check asks whether the k contracts are exactly the last records
of the first minute, and how long before the minute's end the earliest of them is
stamped (the "lead"). It also counts the minutes whose last trade differs from the bar's
close, and whose highest or lowest trade differs from the bar's high or low, inside and
outside such pairs.

What it cannot see: a minute that takes k contracts from the minute before and hands k
on to the minute after agrees in volume, so a run of three shows up as two minutes
without a pair. The counts are a lower bound on how much the signature explains.

Counts and time gaps only. Nothing is changed: the bars stay the study's series.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from imom.ledger import git_state

from .curate import read_build
from .seal import SealGuard
from .store import load_bars, load_quotes

MINUTE_CUT_NAME = "_minute_cut.json"
CUT_COUNTS = (
    "n_minutes",  # minutes present in both sources
    "n_volume_differs",
    "n_pairs_later",  # two minutes in a row: the records have k more in the first and k fewer in the second
    "n_pairs_earlier",  # the reverse: k fewer in the first, k more in the second
    "n_unpaired",  # minutes that differ in volume and are in no pair
    "n_pairs_exact",  # of n_pairs_later: the k contracts are exactly the last records of the first minute
    "n_last_differs",  # the minute's last trade price differs from the bar's close
    "n_last_differs_in_pairs",
    "n_last_explained",  # ... in an exact pair, and the bar's close is the last price before the moved records
    "n_range_differs",  # highest or lowest trade differs from the bar's high or low
    "n_range_differs_in_pairs",
)
_MINUTE_NS = 60_000_000_000
_STAMP = pl.Datetime("ns", "UTC")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def check_minute_cut(quotes: pl.DataFrame, bars: pl.DataFrame) -> tuple[dict[str, int], list[float]]:
    """Counts for one stretch of minutes, and the lead in milliseconds of every exact pair.

    `quotes` needs ts_event, price and size in time order; `bars` needs ts_open, close,
    high, low and volume. Only minutes present in both are compared.
    """
    ts = quotes["ts_event"].cast(_STAMP).dt.epoch("ns").to_numpy()
    if len(ts) > 1 and bool(np.any(np.diff(ts) < 0)):
        raise ValueError("records are not in time order")
    price, size = quotes["price"].cast(pl.Float64).to_numpy(), quotes["size"].cast(pl.Int64).to_numpy()
    ordered = bars.sort("ts_open")
    opens = ordered["ts_open"].cast(_STAMP).dt.epoch("ns").to_numpy()
    lo, hi = np.searchsorted(ts, opens, side="left"), np.searchsorted(ts, opens + _MINUTE_NS, side="left")
    both = hi > lo
    opens, lo, hi = opens[both], lo[both], hi[both]
    volume = ordered["volume"].cast(pl.Int64).to_numpy()[both]
    close, high, low = (ordered[name].cast(pl.Float64).to_numpy()[both] for name in ("close", "high", "low"))
    n = len(opens)

    running = np.concatenate(([0], np.cumsum(size)))
    surplus = (running[hi] - running[lo]) - volume  # contracts the records have beyond the bar
    last_differs = np.array([price[z - 1] != c for z, c in zip(hi, close, strict=True)], dtype=bool)
    range_differs = np.array(
        [price[a:z].max() != h or price[a:z].min() != w for a, z, h, w in zip(lo, hi, high, low, strict=True)], dtype=bool
    )

    counts = dict.fromkeys(CUT_COUNTS, 0)
    in_pair = np.zeros(n, dtype=bool)
    leads: list[float] = []
    i = 0
    while i < n:
        if surplus[i] == 0:
            i += 1
            continue
        paired = i + 1 < n and opens[i + 1] - opens[i] == _MINUTE_NS and surplus[i + 1] == -surplus[i]
        if not paired:
            counts["n_unpaired"] += 1
            i += 1
            continue
        in_pair[i] = in_pair[i + 1] = True
        if surplus[i] < 0:
            counts["n_pairs_earlier"] += 1
        else:
            counts["n_pairs_later"] += 1
            k, moved = hi[i], 0  # walk back from the minute's end until the surplus is covered
            while moved < surplus[i] and k > lo[i]:
                k -= 1
                moved += size[k]
            if moved == surplus[i]:
                counts["n_pairs_exact"] += 1
                leads.append(float(opens[i] + _MINUTE_NS - ts[k]) / 1e6)
                if last_differs[i] and k > lo[i] and price[k - 1] == close[i]:
                    counts["n_last_explained"] += 1
        i += 2

    counts["n_minutes"] = n
    counts["n_volume_differs"] = int((surplus != 0).sum())
    counts["n_last_differs"] = int(last_differs.sum())
    counts["n_last_differs_in_pairs"] = int((last_differs & in_pair).sum())
    counts["n_range_differs"] = int(range_differs.sum())
    counts["n_range_differs_in_pairs"] = int((range_differs & in_pair).sum())
    return counts, leads


def summarise_leads(leads: list[float]) -> dict[str, float | int | None]:
    """How long before the minute's end the moved records are stamped, in milliseconds."""
    if not leads:
        return {"n": 0, "min": None, "median": None, "p90": None, "p99": None, "max": None, "share_under_1_ms": None, "share_under_5_ms": None}
    v = np.asarray(leads, dtype=float)
    return {
        "n": len(v), "min": float(v.min()), "median": float(np.median(v)),
        "p90": float(np.quantile(v, 0.9)), "p99": float(np.quantile(v, 0.99)), "max": float(v.max()),
        "share_under_1_ms": float((v < 1).mean()), "share_under_5_ms": float((v < 5).mean()),
    }


def measure_minute_cut(
    root: str,
    *,
    guard: SealGuard,
    data_root: str | Path,
    sessions: pl.DataFrame,
    pad_minutes: int = 2,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Run the check on every cash session that has a quote file and write `_minute_cut.json`.

    Twice per session: on cash hours, and on cash hours with `pad_minutes` either side,
    because a pair that straddles the open or the close is invisible to the first.
    """
    data_root = Path(data_root)
    folder = data_root / "curated" / "quotes_l1" / root
    build = read_build(folder)
    days = sorted(build["files"])
    first, last_built = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    wanted = sessions.filter(pl.col("session_date").is_between(first, last_built, closed="both")).sort("session_date")
    wanted = wanted.filter(pl.col("session_date").cast(pl.String).is_in(days))
    if wanted.height == 0:
        raise ValueError(f"no cash session with a quote file between {first} and {last_built}")

    bars = load_bars(root, first, wanted["session_date"].max(), purpose="dev", guard=guard, data_root=data_root).select(
        "ts_open", "close", "high", "low", "volume"
    ).collect()
    pad = timedelta(minutes=pad_minutes)
    totals = {name: dict.fromkeys(CUT_COUNTS, 0) for name in ("cash_hours", "padded")}
    leads: dict[str, list[float]] = {"cash_hours": [], "padded": []}
    for s in wanted.iter_rows(named=True):
        day, open_ts, close_ts = s["session_date"], s["rth_open_ts"], s["rth_close_ts"]
        quotes = (
            load_quotes(root, day, day, purpose="dev", guard=guard, data_root=data_root)
            .filter((pl.col("ts_event") >= open_ts - pad) & (pl.col("ts_event") < close_ts + pad))
            .select("ts_event", "price", "size")
            .collect()
        )
        near = bars.filter((pl.col("ts_open") >= open_ts - pad) & (pl.col("ts_open") < close_ts + pad))
        windows = {
            "cash_hours": (
                quotes.filter((pl.col("ts_event") >= open_ts) & (pl.col("ts_event") < close_ts)),
                near.filter((pl.col("ts_open") >= open_ts) & (pl.col("ts_open") < close_ts)),
            ),
            "padded": (quotes, near),
        }
        for name, (q, b) in windows.items():
            counts, lead = check_minute_cut(q, b)
            for key, value in counts.items():
                totals[name][key] += value
            leads[name] += lead

    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "quotes_l1",
        "root": root,
        "quotes_source_manifest_hash": build["source_manifest_hash"],
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "first_session": wanted["session_date"].min().isoformat(),
        "last_session": wanted["session_date"].max().isoformat(),
        "n_sessions": wanted.height,
        "pad_minutes": pad_minutes,
        "cash_hours": {**totals["cash_hours"], "lead_ms": summarise_leads(leads["cash_hours"])},
        "padded": {**totals["padded"], "lead_ms": summarise_leads(leads["padded"])},
    }
    (folder / MINUTE_CUT_NAME).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
