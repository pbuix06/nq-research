#!/usr/bin/env python3
"""Compare the two fill models on the sessions that have quotes: how much worse is b than a?

    uv run python scripts/compare_fill_models.py

The opening-range rule goes through the engine once with the bar model (a) and once with
the quote model (b). Fill by fill: same side, same minute, and the gap in ticks. A cost
measurement: no payoff is computed, printed or stored (DECISIONS D-031).

For every stop entry it also reports what the records at the triggering instant say: how
far the first trade went through the level, the average price of everything that traded
through it at that instant, and the worst price of the instant; where the quote stood a
second earlier and at the next order; and how long the orders had been resting.

Writes data/curated/cost_tables/NQ/fill_gap.parquet (one row per session: gaps, side,
times; no prices) and _fill_gap.json.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import polars as pl

from imom.backtest import account, build_trades, check_accounting, run
from imom.core import INSTRUMENTS, NS_PER_MINUTE
from imom.costs import FeeSchedule
from imom.data import SealGuard, load_bars, load_partitions, load_quotes, read_build, sha256_file
from imom.execution import BarFillModel, QuoteFillModel, SessionQuotes, trigger_instant
from imom.ledger import Ledger, git_state
from imom.strategy import OrbStrategy, sessions_from_calendar

REPO = Path(__file__).resolve().parents[1]
ROOT = "NQ"
NEW_YORK = ZoneInfo("America/New_York")


def stats(values: list[float]) -> dict[str, float]:
    s = pl.Series(values, dtype=pl.Float64)
    return {
        "n": len(values), "min": s.min(), "median": s.median(), "mean": s.mean(),
        "p90": s.quantile(0.9, interpolation="linear"), "p99": s.quantile(0.99, interpolation="linear"), "max": s.max(),
    }


def line(label: str, d: dict[str, float]) -> str:
    return (f"  {label:<31} n {d['n']:>4}   min {d['min'] + 0.0:.0f}   median {d['median']:.1f}   mean {d['mean']:.2f}   "
            f"90th {d['p90']:.1f}   99th {d['p99']:.1f}   max {d['max']:.0f}")


def main() -> int:
    guard = SealGuard(load_partitions(REPO / "configs" / "partitions.yaml"), Ledger(REPO / "TRIAL_LEDGER.jsonl"))
    data_root = REPO / "data"
    instrument, fees = INSTRUMENTS[ROOT], FeeSchedule.load(REPO / "configs" / "fees.yaml")
    quotes_build = read_build(data_root / "curated" / "quotes_l1" / ROOT)
    with_quotes = sorted(quotes_build["files"])
    sessions = pl.read_parquet(data_root / "curated" / "sessions" / f"{ROOT}.parquet").filter(
        pl.col("session_date").cast(pl.String).is_in(with_quotes)
    )
    eligible = sessions.filter(~pl.col("is_early_close") & pl.col("is_complete") & ~pl.col("is_roll_switch")).sort("session_date")
    first, last = eligible["session_date"].min(), eligible["session_date"].max()
    infos = sessions_from_calendar(eligible)
    bars = load_bars(ROOT, first, last, purpose="dev", guard=guard, data_root=data_root).collect().sort("ts_open")

    def load(day: date) -> pl.DataFrame:
        return load_quotes(ROOT, day, day, purpose="dev", guard=guard, data_root=data_root).select(
            "ts_event", "price", "size", "bid_px", "ask_px"
        ).collect()

    quotes = SessionQuotes(load, infos)
    a_runs = run(OrbStrategy, BarFillModel(ROOT, fees), bars, infos)
    b_runs = run(OrbStrategy, QuoteFillModel(ROOT, quotes, fees), bars, infos)
    for runs in (a_runs, b_runs):
        check_accounting(build_trades(runs, run_id="fill-gap", instrument=instrument), account(runs, instrument=instrument))

    rule, sessions_by_day = OrbStrategy(), {s.session_date: s for s in infos}
    kinds: Counter[str] = Counter()
    rows = []
    for a, b in zip(a_runs, b_runs, strict=True):
        if not a.fills and not b.fills:
            kinds["no trade under either"] += 1
            continue
        if not a.fills or not b.fills:
            kinds["trade under b only, a voided the pair" if a.voided else "trade under one model only"] += 1
            continue
        (a_in, a_out), (b_in, b_out) = a.fills, b.fills
        if a_in.side != b_in.side:
            kinds["different side"] += 1
            continue
        same_minute = a_in.ts <= b_in.ts < a_in.ts + NS_PER_MINUTE
        kinds["same side, same minute" if same_minute else "same side, another minute"] += 1
        direction = 1 if a_in.side == "buy" else -1
        local = datetime.fromtimestamp(a_in.ts // 10**9, tz=NEW_YORK)
        # What the records say at the instant the stop was triggered, and just before the close.
        tape = quotes(a.session_date)
        seen = trigger_instant(tape, a_in.side, a_in.px, a_in.ts, a_in.ts + NS_PER_MINUTE)
        if seen is None or seen.ts != b_in.ts:
            raise RuntimeError(f"{a.session_date}: the measured instant is not the one model b filled at")
        last_trade = float(tape.price[tape.first_at_or_after(a_out.ts) - 1])  # the last trade before the close, exchange time

        def beyond(px: float | None, level: float = a_in.px, sign: int = direction) -> float | None:
            return None if px is None else (px - level) * sign / instrument.tick_size  # ticks beyond the level

        placed_ns = sessions_by_day[a.session_date].open_ns + rule.range_minutes * NS_PER_MINUTE
        rows.append(
            {
                "session_date": a.session_date,
                "side": "long" if direction == 1 else "short",
                "entry_minute": datetime.fromtimestamp(a_in.ts // 10**9, tz=timezone.utc),
                "entry_half_hour": f"{local.hour:02d}:{30 if local.minute >= 30 else 0:02d}",
                "entry_seconds_into_minute": (b_in.ts - a_in.ts) / 1e9,
                "same_minute": same_minute,
                "gapped_under_a": a_in.gapped,
                "entry_gap_ticks": beyond(b_in.px),
                "first_trade_through_ticks": beyond(seen.first_through),
                "instant_average_through_ticks": beyond(seen.average_through),
                "instant_worst_ticks": beyond(seen.worst),
                "instant_records": seen.records,
                "instant_contracts": seen.contracts,
                "next_order_ms": None if seen.ns_to_next is None else seen.ns_to_next / 1e6,
                "next_quote_ticks": beyond(seen.next_quote),
                "quote_second_before_ticks": beyond(seen.quote_second_before),
                "entry_seconds_after_placing": (b_in.ts - placed_ns) / 1e9,
                "exit_gap_ticks": (a_out.px - b_out.px) * direction / instrument.tick_size,
                "exit_gap_vs_last_trade_ticks": (last_trade - b_out.px) * direction / instrument.tick_size,
                "forced_exit": a.forced_exit or b.forced_exit,
            }
        )
    table = pl.DataFrame(rows).with_columns(pl.col("entry_minute").cast(pl.Datetime("ns", "UTC")))
    folder = data_root / "curated" / "cost_tables" / ROOT
    path = folder / "fill_gap.parquet"
    table.write_parquet(path, compression="zstd")

    entry, exit_ = table["entry_gap_ticks"].to_list(), table["exit_gap_ticks"].to_list()
    exit_tape = table["exit_gap_vs_last_trade_ticks"].to_list()
    groups = {
        "entry 10:00 to 10:30": table.filter(pl.col("entry_half_hour") == "10:00"),
        "entry 10:30 to 12:00": table.filter(pl.col("entry_half_hour").is_in(["10:30", "11:00", "11:30"])),
        "entry after 12:00": table.filter(pl.col("entry_half_hour") >= "12:00"),
    }
    waited = pl.col("entry_seconds_after_placing")
    by_wait = {
        "within a second": table.filter(waited < 1),
        "rest of the first minute": table.filter((waited >= 1) & (waited < 60)),
        "later": table.filter(waited >= 60),
    }
    state = git_state(REPO)
    report = {
        "table": "fill_gap", "root": ROOT, "rule": "opening range, stop entry at the level, market exit at the close",
        "model_a": BarFillModel.name, "model_b": QuoteFillModel.name,
        "first_session": first.isoformat(), "last_session": last.isoformat(), "n_sessions": len(infos),
        "sessions": dict(sorted(kinds.items())),
        "n_compared": table.height,
        "fills_where_b_is_better": {
            "entry": sum(1 for v in entry if v < 0),
            "exit_against_the_bar_close": sum(1 for v in exit_ if v < 0),
            "exit_against_the_last_trade_in_the_quote_file": sum(1 for v in exit_tape if v < 0),
        },
        "entry_gap_ticks": stats(entry), "exit_gap_ticks": stats(exit_), "exit_gap_vs_last_trade_ticks": stats(exit_tape),
        "first_trade_through_ticks": stats(table["first_trade_through_ticks"].to_list()),
        "instant_average_through_ticks": stats(table["instant_average_through_ticks"].to_list()),
        "instant_worst_ticks": stats(table["instant_worst_ticks"].to_list()),
        "instant_records": stats(table["instant_records"].to_list()),
        "instant_contracts": stats(table["instant_contracts"].to_list()),
        "first_trade_exactly_one_tick_through": table.filter(pl.col("first_trade_through_ticks") == 1).height,
        "next_order_ms": stats(table["next_order_ms"].drop_nulls().to_list()),
        "next_quote_is_the_fill_of_b": table.filter(pl.col("next_quote_ticks") == pl.col("entry_gap_ticks")).height,
        "quote_second_before_ticks": stats(table["quote_second_before_ticks"].drop_nulls().to_list()),
        "entry_gap_ticks_by_time_resting": {
            name: {**stats(g["entry_gap_ticks"].to_list()), "instant_records_median": g["instant_records"].median()}
            for name, g in by_wait.items() if g.height
        },
        "entry_gap_ticks_by_time": {name: stats(part["entry_gap_ticks"].to_list()) for name, part in groups.items() if part.height},
        "entry_gap_shares": {
            "exactly 1 tick": sum(1 for v in entry if v == 1) / len(entry),
            "2 ticks or fewer": sum(1 for v in entry if v <= 2) / len(entry),
            "5 ticks or more": sum(1 for v in entry if v >= 5) / len(entry),
        },
        "quotes_source_manifest_hash": quotes_build["source_manifest_hash"],
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "code_commit": state.commit, "code_dirty": state.dirty,
        "file": {"path": path.name, "bytes": path.stat().st_size, "sha256": sha256_file(path)},
    }
    (folder / "_fill_gap.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    print(f"{ROOT}, {first} to {last}: {len(infos)} eligible sessions with quotes; the opening-range rule under both fill models")
    for name, n in sorted(kinds.items()):
        print(f"  {name:<40} {n:>4}")
    better = report["fills_where_b_is_better"]
    print(f"Fills compared: {table.height} entries and {table.height} exits. Fills where b is better than a (the spec's line: none):")
    print(f"  stop entries {better['entry']}; exits against the bar's close {better['exit_against_the_bar_close']}; "
          f"exits against the last trade in the quote file {better['exit_against_the_last_trade_in_the_quote_file']}")
    print("Stop entry: ticks beyond the level (1 tick = 0.25 points). Model a books every one at 0.")
    print(line("first trade through", report["first_trade_through_ticks"]))
    print(line("average traded through", report["instant_average_through_ticks"]))
    print(line("worst of that instant", report["instant_worst_ticks"]))
    print(line("model b", report["entry_gap_ticks"]))
    for name, d in report["entry_gap_ticks_by_time"].items():
        print(line("  model b, " + name, d))
    shares = report["entry_gap_shares"]
    print(f"  model b: exactly 1 tick {shares['exactly 1 tick']:.0%}, 2 ticks or fewer {shares['2 ticks or fewer']:.0%}, "
          f"5 ticks or more {shares['5 ticks or more']:.0%}")
    r, c = report["instant_records"], report["instant_contracts"]
    print(f"  at the triggering instant: {r['median']:.0f} records and {c['median']:.0f} contracts at the median, "
          f"{r['max']:.0f} records and {c['max']:.0f} contracts at most")
    print(f"  first trade through exactly one tick beyond the level: {report['first_trade_exactly_one_tick_through']} of {table.height}")
    print(f"  the next order comes {report['next_order_ms']['median']:.1f} ms later at the median; "
          f"the quote it saw is model b's fill in {report['next_quote_is_the_fill_of_b']} of {table.height}")
    print(f"  a second before the trigger the quote stood {-report['quote_second_before_ticks']['median']:.0f} ticks short of the level at the median")
    print("  model b by how long the orders had been resting when the level went (placed at 10:00:00):")
    for name, d in report["entry_gap_ticks_by_time_resting"].items():
        print(line("  " + name, d) + f"   records in the instant, median {d['instant_records_median']:.0f}")
    print("Market exit at the close: ticks worse under model b")
    print(line("than the bar's close", report["exit_gap_ticks"]))
    print(line("than the last trade", report["exit_gap_vs_last_trade_ticks"]))
    print(f"  entries where the bar had opened beyond the level (model a books them at the level): {int(table['gapped_under_a'].sum())}")
    print(f"  exits made by the engine instead of the rule: {int(table['forced_exit'].sum())}")
    print(f"  code commit {state.commit} (uncommitted changes: {state.dirty})")
    # Against the bar's close a few exits can look better: the bar ends its last minute a few
    # milliseconds before the exchange clock does (docs/DATA_QUALITY.md). The test of the quote
    # logic is the comparison with the last trade in the quote file itself.
    return 0 if not (better["entry"] or better["exit_against_the_last_trade_in_the_quote_file"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
