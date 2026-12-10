"""Data custody: what may be fetched and loaded, for which purpose, and when."""

from .adopt import adopt_legacy
from .curate import BARS_COLUMNS, CurateError, build_bars_1m, read_build, trade_date_expr
from .fetch import (
    CostGuardError,
    DownloadResult,
    FetchPlan,
    FetchPolicyError,
    FetchRequest,
    RawDataExistsError,
    VendorClient,
    fetch,
    plan_fetch,
    touched_partitions,
)
from .manifest import (
    MANIFEST_NAME,
    Manifest,
    ManifestError,
    ManifestMismatchError,
    build_manifest,
    read_manifest,
    sha256_file,
    verify_manifest,
    write_manifest,
)
from .seal import Partition, SealedDataError, SealGuard, load_partitions
from .store import STRUCTURE_COLUMNS, load_bar_structure, load_bars
from .validate import CHECKS, check_bars, screen_spikes, validate_bars

__all__ = [
    "BARS_COLUMNS",
    "CHECKS",
    "MANIFEST_NAME",
    "STRUCTURE_COLUMNS",
    "CostGuardError",
    "CurateError",
    "DownloadResult",
    "FetchPlan",
    "FetchPolicyError",
    "FetchRequest",
    "Manifest",
    "ManifestError",
    "ManifestMismatchError",
    "Partition",
    "RawDataExistsError",
    "SealGuard",
    "SealedDataError",
    "VendorClient",
    "adopt_legacy",
    "build_bars_1m",
    "build_manifest",
    "check_bars",
    "fetch",
    "load_bar_structure",
    "load_bars",
    "load_partitions",
    "plan_fetch",
    "read_build",
    "read_manifest",
    "screen_spikes",
    "sha256_file",
    "touched_partitions",
    "trade_date_expr",
    "validate_bars",
    "verify_manifest",
    "write_manifest",
]
