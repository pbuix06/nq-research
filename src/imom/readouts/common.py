"""What every readout does before and after its computation.

Before: refuse unless the pre-registration is tagged, signed and frozen, the tree is
clean, and this readout has no ledger row yet (a second run needs a stated reason and
is recorded as a new trial that points at the first).
After: one trial row, written before anything is printed.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import polars as pl
import yaml

from imom.data import SealGuard
from imom.ledger import Ledger, git_state, record_trial
from imom.ledger.trials import tag_commit

PREREGISTRATION_TAG = "prereg-v1"
DRAFT_MARK = "**DRAFT."
STUDY = "intraday momentum in CME equity-index futures (prereg-v1)"
LABELS = {"R1": "R1 positive control (H2a)", "R2": "R2 cost floor", "R3": "R3 placebo decomposition (H1)"}
KINDS = {"R1": "confirmatory", "R2": "exploratory", "R3": "exploratory"}


class ReadoutRefused(RuntimeError):
    """A readout may not run now; the message says why."""


@dataclass(frozen=True)
class Preflight:
    readout: str
    label: str
    tag_commit: str
    head_commit: str
    at_tag: bool
    rerun_of: str | None
    rerun_reason: str | None
    study: dict[str, Any]


def load_study(repo_root: str | Path) -> dict[str, Any]:
    return yaml.safe_load((Path(repo_root) / "configs" / "study.yaml").read_text(encoding="utf-8"))


def runs_of(ledger: Ledger, label: str) -> list[dict[str, Any]]:
    """Earlier trial rows of one readout, oldest first."""
    return [row for row in ledger.find("trial") if row.get("hypothesis") == label]


def preflight(
    readout: str,
    repo_root: str | Path,
    ledger: Ledger,
    *,
    rerun_reason: str | None = None,
    tag_lookup: Callable[[str | Path, str], str | None] = tag_commit,
) -> Preflight:
    if readout not in LABELS:
        raise ValueError(f"unknown readout {readout!r}")
    root = Path(repo_root).resolve()
    tag = tag_lookup(root, PREREGISTRATION_TAG)
    if tag is None:
        raise ReadoutRefused(f"the pre-registration is not tagged: no tag {PREREGISTRATION_TAG}")
    if DRAFT_MARK in (root / "PREREGISTRATION.md").read_text(encoding="utf-8"):
        raise ReadoutRefused("PREREGISTRATION.md is still marked as a draft: it has not been signed")
    study = load_study(root)
    if study.get("status") != "frozen":
        raise ReadoutRefused(f"configs/study.yaml has status {study.get('status')!r}, not 'frozen'")
    try:
        ignore: tuple[str, ...] = (ledger.path.resolve().relative_to(root).as_posix(),)
    except ValueError:
        ignore = ()
    state = git_state(root, ignore=ignore)
    if state.commit is None or state.dirty:
        raise ReadoutRefused("uncommitted changes (the ledger aside): a readout runs from committed code only")
    earlier = runs_of(ledger, LABELS[readout])
    if earlier and not rerun_reason:
        raise ReadoutRefused(
            f"{readout} already ran as {earlier[-1]['trial_id']}. A second run is a new trial: give the reason with --rerun-reason"
        )
    return Preflight(
        readout=readout, label=LABELS[readout], tag_commit=tag, head_commit=state.commit, at_tag=state.commit == tag,
        rerun_of=earlier[-1]["trial_id"] if earlier else None, rerun_reason=rerun_reason if earlier else None, study=study,
    )


def config_hash(params: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode()).hexdigest()[:16]


def record(pf: Preflight, ledger: Ledger, repo_root: str | Path, *, params: dict[str, Any], data_manifest_hash: str, result: dict[str, Any]) -> str:
    """The trial row. Called once the numbers exist and before any of them is printed."""
    payload = {
        **result,
        "readout": pf.readout,
        "preregistration_tag_commit": pf.tag_commit,
        "run_at_tag_commit": pf.at_tag,
        "rerun_of": pf.rerun_of,
        "rerun_reason": pf.rerun_reason,
        "parameters": params,
    }
    return record_trial(
        ledger, repo_root=repo_root, study=STUDY, hypothesis=pf.label, kind=KINDS[pf.readout],
        config_hash=config_hash(params), data_manifest_hash=data_manifest_hash, result=payload,
    )


def as_date(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value))


def partition_start(guard: SealGuard, root: str, day: date) -> tuple[str, date]:
    """The partition holding `day` for `root`, and its first date. Features are built from there."""
    (part,) = [p for p in guard.touched(root=root, start=day, end=day)]
    return part.id, part.start


def eligible(sessions: pl.DataFrame, start: date, end: date) -> pl.DataFrame:
    """Full days with every bar, not a roll-switch session, between `start` and `end`."""
    return sessions.filter(
        pl.col("session_date").is_between(start, end, closed="both")
        & ~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch")
    ).sort("session_date")
