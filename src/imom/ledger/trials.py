"""Recording trials.

A trial is any computed statistic that could be read as evidence for or against
a hypothesis. Every one is logged, including failures, because the count of
trials is the denominator for multiple-testing corrections.

A trial can only be recorded from a clean git tree. Otherwise its `code_commit`
would not reproduce the number, and the row would be decoration.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from .ledger import Ledger, LedgerError

Kind = Literal["exploratory", "confirmatory"]
_KINDS = ("exploratory", "confirmatory")


class DirtyTreeError(LedgerError):
    """The working tree has uncommitted changes, or is not a git repository."""


@dataclass(frozen=True)
class GitState:
    commit: str | None  # None when there is no repository or no commit yet
    dirty: bool


def git_state(repo_root: str | Path, ignore: tuple[str, ...] = ()) -> GitState:
    """Current commit and whether anything is uncommitted (untracked files count).

    `ignore` lists repo-relative paths left out of the check. The ledger file is
    the one legitimate entry: recording a trial changes it.
    """

    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "--no-optional-locks", "-C", str(repo_root), *args], capture_output=True, text=True, check=False)

    try:
        head = git("rev-parse", "--verify", "HEAD")
    except FileNotFoundError:  # git is not installed
        return GitState(None, True)
    if head.returncode != 0:
        return GitState(None, True)
    status = git("status", "--porcelain", "--", ".", *(f":(exclude){path}" for path in ignore))
    if status.returncode != 0:
        raise LedgerError(f"git status failed: {status.stderr.strip()}")
    return GitState(head.stdout.strip(), bool(status.stdout.strip()))


def record_trial(
    ledger: Ledger,
    *,
    repo_root: str | Path,
    study: str,
    hypothesis: str,
    kind: Kind,
    config_hash: str,
    data_manifest_hash: str,
    result: dict[str, Any],
) -> str:
    """Append one trial row and return its id (T0001, T0002, ...).

    `code_commit` is read from git, never passed in, so it cannot be misstated.
    """
    if kind not in _KINDS:
        raise ValueError(f"kind must be one of {_KINDS}, got {kind!r}")
    root = Path(repo_root).resolve()
    try:
        ignore: tuple[str, ...] = (ledger.path.resolve().relative_to(root).as_posix(),)
    except ValueError:  # ledger kept outside the repository
        ignore = ()
    state = git_state(root, ignore=ignore)
    if state.commit is None:
        raise DirtyTreeError(f"{root} is not a git repository with at least one commit")
    if state.dirty:
        raise DirtyTreeError("uncommitted changes: commit first, so the trial reproduces from its code_commit")
    trial_id = f"T{len(ledger.find('trial')) + 1:04d}"
    ledger.append(
        "trial",
        {
            "trial_id": trial_id,
            "study": study,
            "hypothesis": hypothesis,
            "kind": kind,
            "config_hash": config_hash,
            "data_manifest_hash": data_manifest_hash,
            "code_commit": state.commit,
            "result": result,
        },
    )
    return trial_id


def tag_commit(repo_root: str | Path, tag: str) -> str | None:
    """Commit that a git tag points at, or None if the tag or the repository does not exist."""
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--quiet", "--verify", f"refs/tags/{tag}^{{commit}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:  # git is not installed
        return None
    commit = out.stdout.strip()
    return commit if out.returncode == 0 and commit else None
