#!/usr/bin/env python3
"""Generate configs/sessions_xnys.csv, the frozen cash-session calendar.

    uv run python scripts/make_session_calendar.py            # print a diff summary, write nothing
    uv run python scripts/make_session_calendar.py --write    # replace the file

The calendar is committed so that results cannot change when the calendar library is
upgraded. A test compares the committed file with the library for every past session.
Replacing the file after the pre-registration tag is a deviation and must be logged.
"""

from __future__ import annotations

import argparse
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "configs" / "sessions_xnys.csv"
START, END = "2010-06-01", "2027-12-31"
HEADER = "date,open_utc,close_utc,early_close"


def calendar_rows(start: str = START, end: str = END) -> list[str]:
    """One CSV row per NYSE session: date, open and close in UTC, early-close flag."""
    import exchange_calendars as xcals

    cal = xcals.get_calendar("XNYS", start=start, end=end)
    early = {stamp.date() for stamp in cal.early_closes}
    rows = []
    for session, times in cal.schedule.iterrows():
        day = session.date()
        rows.append(
            f"{day.isoformat()},{times['open']:%Y-%m-%dT%H:%M:%SZ},{times['close']:%Y-%m-%dT%H:%M:%SZ},{int(day in early)}"
        )
    return rows


def render(rows: list[str], generated_on: str, library_version: str) -> str:
    comments = [
        "# New York Stock Exchange sessions: the cash-session calendar of the study.",
        f"# Source: exchange_calendars {library_version}, calendar XNYS, generated {generated_on}.",
        "# Times are UTC. early_close = 1 marks a 13:00 New York close.",
        "# Frozen on purpose. Regenerate with scripts/make_session_calendar.py --write and log the change.",
    ]
    return "\n".join([*comments, HEADER, *rows]) + "\n"


def main() -> int:
    import datetime

    import exchange_calendars as xcals

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()

    rows = calendar_rows()
    on_disk = [line for line in OUT.read_text().splitlines() if line and not line.startswith("#")][1:] if OUT.exists() else []
    added, removed = sorted(set(rows) - set(on_disk)), sorted(set(on_disk) - set(rows))
    print(f"library: {len(rows)} sessions; file: {len(on_disk)}; rows only in library: {len(added)}; only in file: {len(removed)}")
    for line in (added + removed)[:20]:
        print("  differs:", line)
    if args.write:
        OUT.write_text(render(rows, datetime.date.today().isoformat(), xcals.__version__), encoding="utf-8")
        print(f"wrote {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
