#!/usr/bin/env python3
"""Study H1 (PREREGISTRATION_H1.md). Runs once, after the tag prereg-h1-v1.

    uv run python scripts/readout_h1.py
    uv run python scripts/readout_h1.py --rerun-reason "..."    (a second run is a new trial)

Opens NQ 2010-2021 for H1 (an unseal row citing the tag comes first). The ledger row is
written before anything is printed. See imom.readouts.h1.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from imom.readouts import ReadoutRefused
from imom.readouts.h1 import report, run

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
    print("\n".join(report(out)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
