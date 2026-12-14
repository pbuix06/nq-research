#!/usr/bin/env python3
"""Pipeline audit after R1's FAIL (DECISIONS D-038). Checks T0003; computes no new trial.

    uv run python scripts/audit_r1.py

Rebuilds every H2a observation from the curated bars with code that uses nothing from
imom.features or imom.readouts, compares it with what R1's code builds, refits the
regression with statsmodels, prints the bars behind three dates, and checks the ledger
rows of the run. Loads the H2a data through the seal guard, which logs access rows.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import polars as pl
import statsmodels.api as sm

from imom.data import SealGuard, load_bars, load_partitions
from imom.ledger import Ledger
from imom.ledger.trials import tag_commit

REPO = Path(__file__).resolve().parents[1]
NY = ZoneInfo("America/New_York")
LOAD_FROM, START, END, WINDOW = date(2010, 6, 6), date(2010, 6, 8), date(2020, 12, 31), 20
MINUTE = 60 * 10**9
SHOW = (date(2015, 1, 15), date(2015, 7, 15), date(2017, 3, 13))  # winter, summer, the Monday after a clock change


def ns(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()) * 10**9


def independent(ts, inst, high, low, close, calendar):
    """One dict per calendar session, built from the definitions of PREREGISTRATION.md section 3."""
    def bar_at(t):
        i = int(np.searchsorted(ts, t))
        return i if i < len(ts) and ts[i] == t else None

    out, counting_ranges, last_held = [], [], None
    for k, row in enumerate(calendar.iter_rows(named=True)):
        day, open_ns, close_ns, early = row["date"], ns(row["open_utc"]), ns(row["close_utc"]), bool(row["early_close"])
        lo, hi = int(np.searchsorted(ts, open_ns)), int(np.searchsorted(ts, close_ns))
        n = hi - lo
        counting = (not early) and n == 390
        held = int(inst[lo]) if n else None
        roll = held is not None and last_held is not None and held != last_held
        if held is not None:
            last_held = held
        unit = float(np.median(counting_ranges[-WINDOW:])) if len(counting_ranges) >= WINDOW else None
        i1530 = None if early else bar_at(close_ns - 31 * MINUTE)
        i1600 = bar_at(close_ns - MINUTE)
        s = {"date": day, "counting": counting, "roll": roll, "unit": unit, "i1530": i1530, "i1600": i1600, "early": early}
        prev = out[k - 1] if k else None
        r_rod = r_lh = None
        if unit is not None and i1530 is not None:
            if prev is not None and not prev["early"] and prev["i1600"] is not None and inst[i1530] == inst[prev["i1600"]]:
                r_rod = (close[i1530] - close[prev["i1600"]]) / unit
            if i1600 is not None and inst[i1600] == inst[i1530]:
                r_lh = (close[i1600] - close[i1530]) / unit
        s.update(r_rod=r_rod, r_lh=r_lh, prev_i1600=prev["i1600"] if prev is not None else None)
        out.append(s)
        if counting:
            counting_ranges.append(float(high[lo:hi].max() - low[lo:hi].min()))
    return out


def main() -> int:
    ledger = Ledger(REPO / "TRIAL_LEDGER.jsonl")
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), ledger)
    tag = tag_commit(REPO, "prereg-v1")
    t0003 = [r for r in ledger.find("trial") if r["trial_id"] == "T0003"][0]["result"]

    bars = (load_bars("NQ", LOAD_FROM, END, purpose="confirm", guard=guard, data_root=REPO / "data", hypothesis="H2a")
            .select("ts_open", "instrument_id", "high", "low", "close").collect().sort("ts_open"))
    ts = bars["ts_open"].dt.epoch("ns").to_numpy()
    inst, high, low, close = (bars[c].to_numpy() for c in ("instrument_id", "high", "low", "close"))
    calendar = (pl.read_csv(REPO / "configs" / "sessions_xnys.csv", comment_prefix="#", infer_schema=False)
                .with_columns(pl.col("date").str.to_date(), pl.col("early_close").cast(pl.Int8))
                .filter(pl.col("date").is_between(LOAD_FROM, END)).sort("date"))

    rows = independent(ts, inst, high, low, close, calendar)
    mine = {r["date"]: (r["r_rod"], r["r_lh"]) for r in rows
            if START <= r["date"] <= END and r["counting"] and not r["roll"] and r["unit"] is not None
            and r["r_rod"] is not None and r["r_lh"] is not None}

    # What R1's code builds from the same bars (imported here only to compare).
    from imom.market import load_calendar
    from imom.readouts.r1 import sample
    pipeline_calendar = load_calendar(REPO / "configs" / "sessions_xnys.csv").filter(pl.col("session_date").is_between(LOAD_FROM, END))
    sessions = pl.read_parquet(REPO / "data" / "curated" / "sessions" / "NQ.parquet")
    theirs = {d: (a, b) for d, a, b in sample(bars, pipeline_calendar, sessions, start=START, end=END, window=WINDOW).iter_rows()}

    only_mine, only_theirs = sorted(set(mine) - set(theirs)), sorted(set(theirs) - set(mine))
    both = sorted(set(mine) & set(theirs))
    d_rod = max(abs(mine[d][0] - theirs[d][0]) for d in both)
    d_lh = max(abs(mine[d][1] - theirs[d][1]) for d in both)
    print(f"1. Observations: independent {len(mine):,}, R1's code {len(theirs):,}, in both {len(both):,}; "
          f"only independent {len(only_mine)}, only R1's code {len(only_theirs)}")
    print(f"   largest difference in r_ROD {d_rod:.2e}, in r_LH {d_lh:.2e}")
    for d in (only_mine + only_theirs)[:10]:
        print("   differs:", d)

    x = np.array([mine[d][0] for d in sorted(mine)])
    y = np.array([mine[d][1] for d in sorted(mine)])
    lag = int(np.floor(4 * (len(y) / 100) ** (2 / 9)))
    fit = sm.OLS(y, sm.add_constant(x)).fit(cov_type="HAC", cov_kwds={"maxlags": lag, "use_correction": False})
    print(f"2. statsmodels on the independent sample: n {len(y):,}, slope {fit.params[1]:.6f}, Newey-West t {fit.tvalues[1]:.4f} at lag {lag}")
    print(f"   T0003:                                    n {t0003['n']:,}, slope {t0003['beta']:.6f}, Newey-West t {t0003['t']:.4f} at lag {t0003['newey_west_lag']}")

    print("3. The bars behind three dates (UTC open of each bar, New York time, close, contract):")
    by_date = {r["date"]: r for r in rows}
    for d in SHOW:
        r = by_date[d]
        for name, i in (("previous 16:00", r["prev_i1600"]), ("15:30", r["i1530"]), ("16:00", r["i1600"])):
            when = datetime.fromtimestamp(ts[i] / 1e9, tz=timezone.utc)
            print(f"   {d}  {name:<15} bar opens {when:%Y-%m-%d %H:%M} UTC = {when.astimezone(NY):%H:%M} New York, "
                  f"ends {(when + timedelta(minutes=1)).astimezone(NY):%H:%M}; close {close[i]:.2f}; contract {inst[i]}")
        fmt = lambda v: "none" if v is None else f"{v:.4f}"  # noqa: E731
        print(f"   {d}  range unit {r['unit']:.2f}; r_ROD {fmt(r['r_rod'])}, r_LH {fmt(r['r_lh'])}; in R1's sample: {d in theirs}")

    unseal = ledger.find("unseal")
    access = [r for r in ledger.find("access") if r["hypothesis"] == "H2a"]
    print(f"4. Ledger: {len(unseal)} unseal row(s): {[(u['partition'], u['hypothesis'], u['prereg_commit'] == tag) for u in unseal]}; "
          f"T0003 from the tagged commit: {[r for r in ledger.find('trial') if r['trial_id'] == 'T0003'][0]['code_commit'] == tag}; "
          f"H2a access rows {len(access)}, latest end date {max(r['end'] for r in access)}; chain verifies ({ledger.verify()} rows)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
