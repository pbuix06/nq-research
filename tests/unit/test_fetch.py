import subprocess
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from imom.data import (
    CostGuardError,
    DownloadResult,
    FetchPolicyError,
    FetchRequest,
    ManifestError,
    RawDataExistsError,
    SealedDataError,
    SealGuard,
    fetch,
    load_partitions,
    plan_fetch,
    verify_manifest,
)
from imom.ledger import Ledger

CONFIG = Path(__file__).resolve().parents[2] / "configs" / "partitions.yaml"
NOW = datetime(2026, 12, 10, 7, 0, 0, tzinfo=timezone.utc)


class FakeClient:
    """Stands in for the vendor: a fixed price and a fixed set of files."""

    name = "fake"

    def __init__(self, quote=0.0, files=None, fail=False):
        self.quote = quote
        self.files = {"bars.dbn.zst": b"bars"} if files is None else files
        self.fail = fail
        self.quotes_asked = 0
        self.downloads = 0

    def quote_usd(self, request):
        self.quotes_asked += 1
        return self.quote

    def download(self, request, folder):
        self.downloads += 1
        if self.fail:
            raise ConnectionError("vendor went away")
        for name, payload in self.files.items():
            (folder / name).write_bytes(payload)
        return DownloadResult(n_rows=42)


def git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def env(tmp_path):
    """A throwaway repository, data folder, ledger and guard."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    (repo / "README.md").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    ledger = Ledger(repo / "TRIAL_LEDGER.jsonl")
    return dict(
        guard=SealGuard(load_partitions(CONFIG), ledger),
        ledger=ledger,
        data_root=repo / "data",
        repo_root=repo,
        clock=lambda: NOW,
    )


def request(symbols=("NQ.FUT",), start=date(2022, 1, 3), end=date(2022, 2, 1), **kw):
    args = dict(dataset="GLBX.MDP3", schema="ohlcv-1m", symbols=symbols, stype_in="parent", start=start, end=end)
    args.update(kw)
    return FetchRequest(**args)


def test_request_identity():
    req = request(symbols=["NQ.FUT"])  # a list is accepted and frozen into a tuple
    assert req.symbols == ("NQ.FUT",)
    assert req.roots == ("NQ",) and req.last_day == date(2022, 1, 31)
    assert req.dataset_id == "GLBX.MDP3_ohlcv-1m_NQ.FUT_parent_20220103_20220201"
    assert request(symbols=("NQ.v.0",), stype_in="continuous").roots == ("NQ",)
    assert request(symbols=("ES.FUT", "NQ.FUT", "ES.FUT")).roots == ("ES", "NQ")
    assert req.as_dict()["start"] == "2022-01-03"


@pytest.mark.parametrize(
    "bad",
    [
        dict(symbols=()),
        dict(symbols=("NQH6",)),  # raw contract symbols are not supported
        dict(symbols=("nq.FUT",)),
        dict(stype_in="raw_symbol"),
        dict(start=date(2022, 2, 1), end=date(2022, 2, 1)),
        dict(dataset="GLBX/../x"),
    ],
)
def test_bad_requests_are_refused(bad):
    with pytest.raises(ValueError):
        request(**bad)


def test_open_data_goes_to_a_dated_raw_folder(env):
    client = FakeClient(quote=0.0, files={"bars.dbn.zst": b"bars", "meta.json": b"{}"})
    manifest = fetch(request(), client=client, max_cost_usd=2.0, **env)

    folder = env["data_root"] / "raw" / "2026-12-10" / "GLBX.MDP3_ohlcv-1m_NQ.FUT_parent_20220103_20220201"
    assert folder.is_dir() and not folder.with_name(folder.name + ".partial").exists()
    assert verify_manifest(folder) == manifest
    assert (manifest.sealed, manifest.partitions, manifest.n_rows, manifest.vendor) == (False, ("nq_dev",), 42, "fake")
    assert manifest.fetched_at == "2026-12-10T07:00:00+00:00"

    (row,) = env["ledger"].find("fetch")
    assert row["manifest_hash"] == manifest.manifest_hash
    assert row["folder"] == "raw/2026-12-10/GLBX.MDP3_ohlcv-1m_NQ.FUT_parent_20220103_20220201"
    assert (row["n_files"], row["sealed"], row["quoted_cost_usd"]) == (2, False, 0.0)


def test_a_quote_above_the_limit_downloads_nothing(env):
    client = FakeClient(quote=2.01)
    with pytest.raises(CostGuardError, match=r"\$2.01 is above the limit \$2.00"):
        fetch(request(), client=client, max_cost_usd=2.0, **env)
    assert client.quotes_asked == 1 and client.downloads == 0
    assert not env["data_root"].exists()
    assert env["ledger"].read() == []


def test_a_quote_equal_to_the_limit_is_allowed(env):
    fetch(request(), client=FakeClient(quote=2.0), max_cost_usd=2.0, **env)
    assert len(env["ledger"].find("fetch")) == 1


def test_unusable_quotes_and_limits_are_refused(env):
    for quote in (float("nan"), float("inf"), -1.0):
        with pytest.raises(ValueError, match="unusable quote"):
            fetch(request(), client=FakeClient(quote=quote), max_cost_usd=2.0, **env)
    with pytest.raises(ValueError, match="max_cost_usd"):
        fetch(request(), client=FakeClient(), max_cost_usd=float("nan"), **env)


def test_sealed_data_goes_to_the_sealed_folder(env):
    req = request(start=date(2015, 1, 2), end=date(2015, 2, 1))
    manifest = fetch(req, client=FakeClient(), max_cost_usd=0.0, **env)
    assert manifest.sealed and manifest.partitions == ("nq_presample",)
    assert (env["data_root"] / "sealed" / "2026-12-10" / req.dataset_id).is_dir()
    assert not (env["data_root"] / "raw").exists()


def test_a_request_touching_any_sealed_partition_is_stored_as_sealed(env):
    req = request(start=date(2021, 12, 1), end=date(2022, 2, 1))
    manifest = fetch(req, client=FakeClient(), max_cost_usd=0.0, **env)
    assert manifest.sealed and manifest.partitions == ("nq_dev", "nq_presample")


def test_forward_quotes_can_be_pulled_into_custody(env):
    """The December tick-data pull: allowed, but it lands sealed."""
    req = request(symbols=("NQ.v.0",), stype_in="continuous", schema="tbbo", start=date(2026, 6, 24), end=date(2026, 12, 10))
    manifest = fetch(req, client=FakeClient(), max_cost_usd=0.0, **env)
    assert manifest.sealed and manifest.partitions == ("forward_holdout",)


def test_undeclared_instruments_cannot_be_fetched(env):
    client = FakeClient()
    with pytest.raises(SealedDataError, match="default deny"):
        fetch(request(symbols=("ZN.FUT",), start=date(2020, 1, 2), end=date(2020, 2, 1)), client=client, max_cost_usd=5.0, **env)
    assert client.quotes_asked == 0  # refused before the vendor is even asked


def test_never_downloaded_instruments_wait_for_the_preregistration_tag(env):
    req = request(symbols=("ES.FUT",), start=date(2023, 1, 3), end=date(2023, 2, 1))
    client = FakeClient()
    with pytest.raises(FetchPolicyError, match="prereg-v1"):
        fetch(req, client=client, max_cost_usd=0.0, **env)
    assert client.quotes_asked == 0 and env["ledger"].read() == []

    git(env["repo_root"], "tag", "prereg-v1")
    manifest = fetch(req, client=client, max_cost_usd=0.0, **env)
    assert manifest.sealed and manifest.partitions == ("xidx_confirm",)


def test_one_gated_symbol_blocks_a_mixed_request(env):
    with pytest.raises(FetchPolicyError):
        fetch(request(symbols=("NQ.FUT", "ES.FUT")), client=FakeClient(), max_cost_usd=0.0, **env)


def test_raw_data_is_never_overwritten(env):
    fetch(request(), client=FakeClient(), max_cost_usd=0.0, **env)
    with pytest.raises(RawDataExistsError):
        fetch(request(), client=FakeClient(files={"bars.dbn.zst": b"revised"}), max_cost_usd=0.0, **env)

    tomorrow = {**env, "clock": lambda: NOW + timedelta(days=1)}
    fetch(request(), client=FakeClient(files={"bars.dbn.zst": b"revised"}), max_cost_usd=0.0, **tomorrow)
    folders = sorted(p.name for p in (env["data_root"] / "raw").iterdir())
    assert folders == ["2026-12-10", "2026-12-11"]
    hashes = {row["manifest_hash"] for row in env["ledger"].find("fetch")}
    assert len(hashes) == 2  # the vendor revision is visible as a different dataset hash


def test_a_failed_download_leaves_no_dataset_and_no_ledger_row(env):
    with pytest.raises(ConnectionError):
        fetch(request(), client=FakeClient(fail=True), max_cost_usd=0.0, **env)
    dest = env["data_root"] / "raw" / "2026-12-10" / request().dataset_id
    assert not dest.exists() and env["ledger"].read() == []

    # The retry replaces the leftover partial folder and succeeds.
    assert dest.with_name(dest.name + ".partial").exists()
    fetch(request(), client=FakeClient(), max_cost_usd=0.0, **env)
    assert dest.is_dir() and not dest.with_name(dest.name + ".partial").exists()


def test_an_empty_download_is_an_error(env):
    with pytest.raises(ManifestError, match="no data files"):
        fetch(request(), client=FakeClient(files={}), max_cost_usd=0.0, **env)
    assert env["ledger"].read() == []


def test_planning_asks_the_price_and_touches_nothing(env):
    client = FakeClient(quote=1.25)
    plan = plan_fetch(request(), client=client, guard=env["guard"], data_root=env["data_root"],
                      repo_root=env["repo_root"], clock=env["clock"])
    assert (plan.quote_usd, plan.sealed, plan.partitions) == (1.25, False, ("nq_dev",))
    assert plan.dest == env["data_root"] / "raw" / "2026-12-10" / request().dataset_id
    assert client.downloads == 0 and not env["data_root"].exists() and env["ledger"].read() == []
