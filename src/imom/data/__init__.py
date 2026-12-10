"""Data custody: what may be loaded, for which purpose, and when."""

from .seal import Partition, SealedDataError, SealGuard, load_partitions

__all__ = ["Partition", "SealGuard", "SealedDataError", "load_partitions"]
