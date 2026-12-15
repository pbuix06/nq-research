"""Build and store the sessions table for one root, with a report of everything unusual."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import polars as pl

from imom.data import SealGuard, load_bar_structure, read_build, sha256_file
from imom.ledger import git_state

from .calendar import load_calendar
from .contracts import next_quarterly_expiry
from .sessions import build_sessions, off_calendar_activity

BUILD_NAME = "_build.json"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _dated(frame: pl.DataFrame, key: str, value: str) -> list[list[Any]]:
    return [[d.isoformat(), n] for d, n in zip(frame[key].to_list(), frame[value].to_list(), strict=True)]


def build_sessions_table(
    root: str,
    *,
    guard: SealGuard,
    data_root: str | Path,
    calendar_path: str | Path,
    repo_root: str | Path | None = None,
    clock: Callable[[], datetime] = _utc_now,
) -> dict[str, Any]:
    """Write data/curated/sessions/<root>.parquet and return the build report.

    Reads timestamps and contract ids only, through the structure-only door.
    """
    data_root = Path(data_root)
    bars_build = read_build(data_root / "curated" / "bars_1m" / root)
    start = date.fromisoformat(bars_build["first_trade_date"])
    end = date.fromisoformat(bars_build["last_trade_date"])
    structure = load_bar_structure(root, start, end, guard=guard, data_root=data_root).collect()
    calendar = load_calendar(calendar_path)
    sessions = build_sessions(structure, calendar, root=root)
    off_calendar = off_calendar_activity(structure, calendar)

    folder = data_root / "curated" / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{root}.parquet"
    sessions.write_parquet(path, compression="zstd")

    full = sessions.filter(~pl.col("is_early_close"))
    early = sessions.filter(pl.col("is_early_close"))
    switches = sessions.filter(pl.col("is_roll_switch"))["session_date"].to_list()
    days_to_expiry = [(next_quarterly_expiry(d) - d).days for d in switches]
    state = git_state(repo_root) if repo_root is not None else None
    report: dict[str, Any] = {
        "table": "sessions",
        "root": root,
        "calendar_sha256": sha256_file(Path(calendar_path)),
        "bars_source_manifest_hash": bars_build["source_manifest_hash"],
        "built_at": clock().astimezone(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit if state else None,
        "code_dirty": state.dirty if state else None,
        "file": {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)},
        "first_session": sessions["session_date"].min().isoformat(),
        "last_session": sessions["session_date"].max().isoformat(),
        "n_sessions": sessions.height,
        "n_full": full.height,
        "n_full_complete": int(full["is_complete"].sum()),
        "n_early_close": early.height,
        "n_early_close_complete": int(early["is_complete"].sum()),
        "incomplete_full_sessions": _dated(full.filter(~pl.col("is_complete")), "session_date", "n_rth_bars"),
        "incomplete_early_closes": _dated(early.filter(~pl.col("is_complete")), "session_date", "n_rth_bars"),
        "n_sessions_with_two_contracts": int((sessions["n_instruments"] > 1).sum()),
        "n_roll_switches": len(switches),
        "roll_switch_days_before_expiry": [min(days_to_expiry), max(days_to_expiry)] if days_to_expiry else None,
        "off_calendar_weekdays": _dated(off_calendar, "local_date", "n_bars"),
    }
    (folder / f"{root}{BUILD_NAME}").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report
