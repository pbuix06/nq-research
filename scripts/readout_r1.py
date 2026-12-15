#!/usr/bin/env python3
"""Readout R1 (PREREGISTRATION.md section 9). Runs once, after the tag prereg-v1.

    uv run python scripts/readout_r1.py
    uv run python scripts/readout_r1.py --rerun-reason "..."    (a second run is a new trial)

The ledger row is written before anything is printed. See imom.readouts.r1.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from imom.readouts import ReadoutRefused, report
from imom.readouts.r1 import run

REPO = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rerun-reason", default=None)
    args = parser.parse_args(argv)
    try:
        out = run(REPO, rerun_reason=args.rerun_reason)
    except ReadoutRefused as refused:
        print(f"Refused: {refused}")
        return 2
    print("\n".join(report.r1(out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
