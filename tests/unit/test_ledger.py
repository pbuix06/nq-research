import hashlib
import json
import subprocess
from datetime import date, datetime, timezone

import numpy as np
import pytest

from imom.ledger import GENESIS_HASH, DirtyTreeError, Ledger, LedgerCorruptError, LedgerError, record_trial

FIXED = datetime(2026, 12, 10, 6, 0, 0, tzinfo=timezone.utc)


def make_ledger(tmp_path):
    return Ledger(tmp_path / "TRIAL_LEDGER.jsonl", clock=lambda: FIXED)


def lines_of(ledger):
    return ledger.path.read_text(encoding="utf-8").splitlines()


def rewrite(ledger, lines):
    ledger.path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def three_rows(tmp_path):
    ledger = make_ledger(tmp_path)
    for text in ("one", "two", "three"):
        ledger.append("note", {"text": text})
    return ledger


def test_append_and_read_back(tmp_path):
    ledger = make_ledger(tmp_path)
    first = ledger.append("note", {"text": "genesis"})
    second = ledger.append("note", {"text": "second", "value": 1.5})
    assert (first["seq"], second["seq"]) == (1, 2)
    assert first["prev"] == GENESIS_HASH
    assert second["prev"] == first["hash"]
    assert first["ts_utc"] == "2026-12-10T06:00:00+00:00"
    assert ledger.verify() == 2
    assert [row["text"] for row in ledger.read()] == ["genesis", "second"]
    assert ledger.find("trial") == []


def test_missing_file_is_an_empty_ledger(tmp_path):
    assert make_ledger(tmp_path).read() == []


def test_hash_can_be_recomputed_by_hand(tmp_path):
    """An outside reviewer needs only sha256 and a JSON library to check a row."""
    ledger = make_ledger(tmp_path)
    ledger.append("note", {"text": "genesis"})
    row = json.loads(lines_of(ledger)[0])
    body = {k: v for k, v in row.items() if k != "hash"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert hashlib.sha256((GENESIS_HASH + canonical).encode("utf-8")).hexdigest() == row["hash"]


def test_editing_a_row_is_detected(tmp_path):
    ledger = three_rows(tmp_path)
    lines = lines_of(ledger)
    row = json.loads(lines[0])
    row["text"] = "edited"
    lines[0] = json.dumps(row, sort_keys=True, separators=(",", ":"))
    rewrite(ledger, lines)
    with pytest.raises(LedgerCorruptError):
        ledger.verify()


def test_deleting_a_row_is_detected(tmp_path):
    ledger = three_rows(tmp_path)
    lines = lines_of(ledger)
    rewrite(ledger, [lines[0], lines[2]])
    with pytest.raises(LedgerCorruptError):
        ledger.verify()


def test_truncating_the_start_is_detected(tmp_path):
    ledger = three_rows(tmp_path)
    rewrite(ledger, lines_of(ledger)[1:])
    with pytest.raises(LedgerCorruptError):
        ledger.verify()


def test_reordering_rows_is_detected(tmp_path):
    ledger = three_rows(tmp_path)
    lines = lines_of(ledger)
    rewrite(ledger, [lines[1], lines[0], lines[2]])
    with pytest.raises(LedgerCorruptError):
        ledger.verify()


def test_a_corrupt_ledger_cannot_be_extended(tmp_path):
    ledger = three_rows(tmp_path)
    rewrite(ledger, lines_of(ledger)[:2] + ["not json"])
    with pytest.raises(LedgerCorruptError):
        ledger.append("note", {"text": "four"})


def test_reserved_keys_are_refused(tmp_path):
    ledger = make_ledger(tmp_path)
    with pytest.raises(LedgerError):
        ledger.append("note", {"hash": "forged"})
    assert ledger.read() == []


def test_awkward_values_are_stored_as_plain_json(tmp_path):
    ledger = make_ledger(tmp_path)
    ledger.append(
        "note",
        {
            "nan": float("nan"),
            "np_nan": np.float64("nan"),
            "np_int": np.int64(3),
            "array": np.array([1.0, 2.5]),
            "day": date(2026, 6, 24),
            "nested": {"inf": float("inf"), "flag": True},
        },
    )
    row = ledger.read()[0]
    assert row["nan"] is None and row["np_nan"] is None
    assert row["np_int"] == 3 and row["array"] == [1.0, 2.5]
    assert row["day"] == "2026-06-24"
    assert row["nested"] == {"inf": None, "flag": True}


def test_unsupported_values_are_refused(tmp_path):
    with pytest.raises(TypeError):
        make_ledger(tmp_path).append("note", {"thing": object()})


# --- record_trial: the dirty-tree guard -------------------------------------------------


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q")
    (root / "code.py").write_text("x = 1\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def trial(ledger, repo_root, **overrides):
    args = dict(
        repo_root=repo_root,
        study="imom",
        hypothesis="H2a",
        kind="exploratory",
        config_hash="c" * 12,
        data_manifest_hash="d" * 12,
        result={"n": 10, "estimate": 0.1, "se": 0.05, "p": 0.02},
    )
    args.update(overrides)
    return record_trial(ledger, **args)


def test_trial_is_recorded_from_a_clean_tree(repo):
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    assert trial(ledger, repo) == "T0001"
    row = ledger.find("trial")[0]
    assert len(row["code_commit"]) == 40
    assert row["result"]["n"] == 10
    # Writing the ledger changes the tree; that alone must not block the next trial.
    assert trial(ledger, repo, hypothesis="H1") == "T0002"


def test_trial_is_refused_with_uncommitted_changes(repo):
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    (repo / "code.py").write_text("x = 2\n")
    with pytest.raises(DirtyTreeError):
        trial(ledger, repo)
    assert ledger.read() == []


def test_trial_is_refused_with_an_untracked_file(repo):
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    (repo / "scratch.py").write_text("y = 1\n")
    with pytest.raises(DirtyTreeError):
        trial(ledger, repo)


def test_trial_is_refused_outside_a_git_repository(tmp_path):
    with pytest.raises(DirtyTreeError):
        trial(make_ledger(tmp_path), tmp_path)


def test_unknown_kind_is_refused(repo):
    with pytest.raises(ValueError):
        trial(Ledger(repo / "TRIAL_LEDGER.jsonl"), repo, kind="hopeful")
