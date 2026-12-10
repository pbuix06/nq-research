"""Contract facts that follow from the exchange's rules, so they need no data.

Equity-index futures on CME (NQ, ES, RTY, YM) list quarterly contracts that stop trading
on the third Friday of March, June, September and December.
"""

from __future__ import annotations

from datetime import date, timedelta

QUARTERLY_MONTHS = (3, 6, 9, 12)


def third_friday(year: int, month: int) -> date:
    first = date(year, month, 1)
    first_friday = first + timedelta(days=(4 - first.weekday()) % 7)  # Monday is 0, Friday is 4
    return first_friday + timedelta(days=14)


def next_quarterly_expiry(day: date) -> date:
    """The first quarterly expiry on or after `day`."""
    year = day.year
    while True:
        for month in QUARTERLY_MONTHS:
            expiry = third_friday(year, month)
            if expiry >= day:
                return expiry
        year += 1
