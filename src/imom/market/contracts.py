"""Contract facts that follow from the exchange's rules, so they need no data.

Equity-index futures on CME (NQ, ES, RTY, YM) list quarterly contracts that stop trading
on the third Friday of March, June, September and December.
"""

from __future__ import annotations

from datetime import date, timedelta

QUARTERLY_MONTHS = (3, 6, 9, 12)
MONTH_CODES = {"F": 1, "G": 2, "H": 3, "J": 4, "K": 5, "M": 6, "N": 7, "Q": 8, "U": 9, "V": 10, "X": 11, "Z": 12}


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


def contract_expiry(symbol: str, seen_on: date) -> date:
    """Expiry of a symbol such as NQH6, given a date on which it traded.

    A symbol carries one year digit only, so the decade comes from `seen_on`: the contract
    is the first one with that digit whose year is not earlier than the year before.
    NQH6 seen in 2025 or 2026 is March 2026; NQZ9 seen in 2025 is December 2029.
    """
    code, digit = symbol[-2], symbol[-1]
    if code not in MONTH_CODES or not digit.isdigit():
        raise ValueError(f"{symbol!r} does not end in a month code and a year digit")
    year = seen_on.year - 1
    while year % 10 != int(digit):
        year += 1
    return third_friday(year, MONTH_CODES[code])
