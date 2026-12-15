"""Guards against repeating the mistake of 2026-12-10: a .gitignore pattern hid source files."""

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def check_ignore(paths):
    """Return the subset of `paths` that git would ignore. Skips outside a git checkout."""
    try:
        out = subprocess.run(
            ["git", "-c", "safe.directory=*", "-C", str(REPO), "check-ignore", "--stdin"],
            input="\n".join(paths),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        pytest.skip("git is not installed")
    if out.returncode not in (0, 1):  # 0 = some ignored, 1 = none ignored
        pytest.skip("not a git checkout")
    return out.stdout.splitlines()


def test_no_project_file_is_ignored():
    files = sorted(
        p.relative_to(REPO).as_posix()
        for top in ("src", "tests", "scripts", "configs", "ledger")
        for p in (REPO / top).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.name != ".DS_Store"
    )
    assert files, "no project files found"
    assert check_ignore(files) == []


def test_data_and_secrets_are_ignored():
    must_ignore = ["data/raw/2026-12-10/x/bars.dbn.zst", "data/sealed/y.parquet", ".env", "stray.parquet"]
    assert check_ignore(must_ignore) == must_ignore
