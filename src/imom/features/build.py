"""Build and store the session features of one root for one sample partition.

Output: data/curated/session_features/<root>/<partition>.parquet and <partition>_build.json.

Two locks sit in front of the data.
1. The seal: bars are read through `load_bars` with the purpose that matches the
   partition's role, so a sealed partition needs its unseal row first.
2. The tag: session returns are what the study's hypotheses are about, also on the open
   development window, which is part of the post-publication sample (H2b). They are not
   computed from market data until the pre-registration tag exists. The range unit is a
   scale, not a return, and is always allowed.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.data import SealGuard, load_bars, read_build, sha256_file
from imom.ledger import git_state, tag_commit
from imom.market import load_calendar

from .session import DEFAULT_WINDOW, FEATURE_VERSION, RANGE_UNIT, RETURN_FEATURES, session_frame, to_long

PREREGISTRATION_TAG = "prereg-v1"
_PURPOSE = {"dev": "dev", "confirm": "confirm", "holdout": "holdout"}


class FeaturePolicyError(PermissionError):
    """A precondition for computing these features from market data is not met."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_session_features(
    root: str,
    partition_id: str,
    *,
    guard: SealGuard,
    data_root: str | Path,
    calendar_path: str | Path,
    repo_root: str | Path | None = None,
    with_returns: bool = False,
    hypothesis: str | None = None,
    window: int = DEFAULT_WINDOW,
    tag_lookup: Callable[[str | Path, str], str | None] = tag_commit,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Compute the features on one partition's sessions and return the build report.

    Only that partition's bars are read, so the first `window` counting sessions have no
    range unit: the sessions before them belong to another partition.
    """
    partition = next((p for p in guard.partitions if p.id == partition_id), None)
    if partition is None or not partition.covers_root(root):
        raise ValueError(f"no partition {partition_id!r} for {root}")
    tag = None
    if with_returns:
        tag = tag_lookup(repo_root, PREREGISTRATION_TAG) if repo_root is not None else None
        if tag is None:
            raise FeaturePolicyError(
                f"session returns are not computed from market data before the tag {PREREGISTRATION_TAG} exists"
            )

    data_root = Path(data_root)
    bars_build = read_build(data_root / "curated" / "bars_1m" / root)
    first_bar_day = date.fromisoformat(bars_build["first_trade_date"])
    last_bar_day = date.fromisoformat(bars_build["last_trade_date"])
    start = max(partition.start, first_bar_day)
    end = min(partition.end, last_bar_day) if partition.end is not None else last_bar_day
    if start > end:
        raise ValueError(f"the curated {root} bars do not reach partition {partition_id}")

    bars = (
        load_bars(root, start, end, purpose=_PURPOSE[partition.role], guard=guard, data_root=data_root, hypothesis=hypothesis)
        .select("ts_open", "instrument_id", "high", "low", "close")
        .collect()
    )
    calendar = load_calendar(calendar_path).filter(pl.col("session_date").is_between(start, end, closed="both"))
    frame = session_frame(bars, calendar, window=window)
    features = (RANGE_UNIT, *RETURN_FEATURES) if with_returns else (RANGE_UNIT,)
    table = to_long(frame, root=root, features=features)

    folder = data_root / "curated" / "session_features" / root
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{partition_id}.parquet"
    table.write_parquet(path, compression="zstd")

    per_feature = {
        name: {"rows": part.height, "first": part["session_date"].min().isoformat(), "last": part["session_date"].max().isoformat()}
        for (name,), part in table.partition_by("feature", as_dict=True).items()
    }
    full = frame.filter(~pl.col("is_early_close"))
    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "session_features",
        "root": root,
        "partition": partition_id,
        "purpose": _PURPOSE[partition.role],
        "first_session": frame["session_date"].min().isoformat(),
        "last_session": frame["session_date"].max().isoformat(),
        "n_sessions": frame.height,
        "n_early_closes": frame.height - full.height,
        "n_counting_for_range": int(frame["counts_for_range"].sum()),
        "full_sessions_not_counting": [d.isoformat() for d in full.filter(~pl.col("counts_for_range"))["session_date"].to_list()],
        "sessions_without_range_unit": [d.isoformat() for d in frame.filter(pl.col("range_unit").is_null())["session_date"].to_list()],
        "window": window,
        "feature_version": FEATURE_VERSION,
        "with_returns": with_returns,
        "preregistration_tag_commit": tag,
        "features": dict(sorted(per_feature.items())),
        "rows": table.height,
        "bars_source_manifest_hash": bars_build["source_manifest_hash"],
        "calendar_sha256": sha256_file(Path(calendar_path)),
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "file": {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)},
    }
    (folder / f"{partition_id}_build.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
