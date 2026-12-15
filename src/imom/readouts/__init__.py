"""The three readouts that decide go or no-go (PREREGISTRATION.md section 9).

R1  positive control (H2a) on the sealed NQ bars of 2010-2020
R2  cost floor on the NQ quote year
R3  placebo decomposition of the October opening-range result on NQ 2022-2026

Each runs once, after the tag `prereg-v1`, from a clean tree. Its ledger row is written
before anything is printed. Parameters come from `configs/study.yaml`.
"""

from .common import LABELS, PREREGISTRATION_TAG, Preflight, ReadoutRefused, load_study, preflight
from . import report

__all__ = ["report", "LABELS", "PREREGISTRATION_TAG", "Preflight", "ReadoutRefused", "load_study", "preflight"]
