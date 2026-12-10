#!/usr/bin/env python3
"""Inventory of trials run before this repository existed (backlog task A2).

Why: the number of things already tried is the denominator for any multiple-testing
correction. Results in the legacy folders were never counted in one place.

What it does: reads the legacy project folders, read-only, and writes one JSON line per
prior result set to ledger/legacy_inventory.jsonl, then prints counts by family.
The output is deterministic, so its SHA-256 can be pinned in the trial ledger once the
owner has reviewed it.

    uv run python scripts/inventory_legacy_trials.py              # legacy root = parent folder
    uv run python scripts/inventory_legacy_trials.py --check      # compare with the file on disk

Sources
    order-flow/research_results/*          one row per result folder (ivb_metrics.json)
    mid-frequency-trading-bot/trials/trials.csv   one row per logged trial
    nasdaq-futures-scalping/data/_phase*_trials.jsonl   one row per file and signal
    ledger/legacy_manual.yaml              hand-written entries for everything else

Notes on the order-flow "IVB" results: 1-minute NQ bars, opening range 09:30-10:00 New York
(order-flow/research/ivb.py). Average P&L is in US dollars per MNQ contract (the gross-net gap
of 2.48 equals two commissions of 0.74 plus two ticks of 0.50).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[1]

_SPLIT = re.compile(r"^(year_\d{4}|train_\d{4}_\d{4}|test_\d{4}_\d{4})_")
_COST = re.compile(r"^ivb_cost(stress)?_")
_MFT_OPENING_RANGE = re.compile(r"ORB|OpeningRange|ORBreakout", re.IGNORECASE)
_MFT_INTRADAY_MOMENTUM = re.compile(r"Intraday\w*Continuation", re.IGNORECASE)


def classify_result_folder(name: str, has_metrics: bool) -> tuple[str, str]:
    """Classify one folder under order-flow/research_results. Returns (class, reason)."""
    if name == "ivb_REGRESSION_CHECK":
        return "not_a_trial", "regression check of existing code, named as such"
    if not has_metrics:
        return "study", "multi-run study without ivb_metrics.json; counted in legacy_manual.yaml"
    if _SPLIT.match(name):
        return "split", "an existing configuration re-run on a sub-period"
    if _COST.match(name):
        return "cost_variant", "an existing rule under a different cost assumption"
    return "config", "a distinct rule configuration"


def _round(value: object, digits: int = 4) -> object:
    return round(value, digits) if isinstance(value, float) else value


def orderflow_rows(legacy: Path) -> list[dict]:
    base = legacy / "order-flow" / "research_results"
    rows = []
    for folder in sorted(p for p in base.iterdir() if p.is_dir()):
        metrics_path = folder / "ivb_metrics.json"
        cls, reason = classify_result_folder(folder.name, metrics_path.exists())
        row: dict = {
            "source": f"order-flow/research_results/{folder.name}",
            "family": "opening_range" if metrics_path.exists() else "orderflow",
            "class": cls,
            "reason": reason,
            "n_trials": 1 if cls in ("config", "cost_variant", "split") else 0,
        }
        if metrics_path.exists():
            m = json.loads(metrics_path.read_text(encoding="utf-8"))
            days = sorted(m.get("performance_by_day", {}))
            row.update(
                window=[days[0], days[-1]] if days else None,
                n_trades=m.get("total_trades"),
                avg_net_pnl_usd=_round(m.get("average_net_pnl"), 2),
                win_rate=_round(m.get("win_rate")),
                sharpe_daily=_round(m.get("sharpe_daily"), 2),
                setups=sorted(m.get("by_setup_family", {})),
            )
            sharpe = m.get("sharpe_daily")
            if isinstance(sharpe, (int, float)) and sharpe > 3:
                row["flag"] = "daily Sharpe above 3: unaudited, treat as a likely backtest artefact"
        rows.append(row)
    return rows


def mft_rows(legacy: Path) -> list[dict]:
    path = legacy / "mid-frequency-trading-bot" / "trials" / "trials.csv"
    rows = []
    with path.open(newline="", encoding="utf-8") as fh:
        for rec in csv.DictReader(fh):
            strategy = rec["strategy"]
            if _MFT_OPENING_RANGE.search(strategy):
                family = "opening_range"
            elif _MFT_INTRADAY_MOMENTUM.search(strategy):
                family = "intraday_momentum"
            else:
                family = "other"
            rows.append(
                {
                    "source": f"mid-frequency-trading-bot/trials/trials.csv#{rec['trial_id']}",
                    "family": family,
                    "class": "logged_trial",
                    "reason": "row of the MFT trial ledger (US equities and crypto, not futures)",
                    "n_trials": 1,
                    "date": rec["date"],
                    "strategy": strategy,
                    "window": rec["data_window"] or None,
                    "is_sharpe": rec["is_sharpe"] or None,
                    "oos_sharpe": rec["oos_sharpe"] or None,
                }
            )
    return rows


def nasdaq_rows(legacy: Path) -> list[dict]:
    base = legacy / "nasdaq-futures-scalping" / "data"
    rows = []
    for path in sorted(base.glob("_phase*_trials.jsonl")):
        by_signal: dict[str, int] = defaultdict(int)
        with path.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    by_signal[str(json.loads(line).get("signal", "unknown"))] += 1
        for signal, count in sorted(by_signal.items()):
            rows.append(
                {
                    "source": f"nasdaq-futures-scalping/data/{path.name}#{signal}",
                    "family": "orderflow",
                    "class": "logged_trial",
                    "reason": "rows of a pre-registered order-flow test's trial file",
                    "n_trials": count,
                }
            )
    return rows


def manual_rows(path: Path) -> list[dict]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if raw.get("version") != 1:
        raise ValueError(f"{path}: expected 'version: 1'")
    rows = []
    for entry in raw["entries"]:
        window = entry.get("window")
        rows.append(
            {
                "source": entry["source"],
                "family": entry["family"],
                "class": "manual",
                "reason": " ".join(str(entry["basis"]).split()),
                "n_trials": entry["n_trials"],
                "window": [str(d) for d in window] if window else None,
                **({"owner_question": entry["owner_question"]} if entry.get("owner_question") else {}),
            }
        )
    return rows


def build(legacy: Path, manual: Path) -> list[dict]:
    return orderflow_rows(legacy) + mft_rows(legacy) + nasdaq_rows(legacy) + manual_rows(manual)


def render(rows: list[dict]) -> str:
    return "".join(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n" for row in rows)


def summary(rows: list[dict]) -> str:
    counted: dict[tuple[str, str], int] = defaultdict(int)
    unknown: dict[tuple[str, str], int] = defaultdict(int)
    for row in rows:
        key = (row["family"], row["class"])
        if row["n_trials"] is None:
            unknown[key] += 1
        else:
            counted[key] += row["n_trials"]
    lines = [f"{'family':<20}{'class':<15}{'trials':>8}  entries without a count"]
    for key in sorted(set(counted) | set(unknown)):
        lines.append(f"{key[0]:<20}{key[1]:<15}{counted.get(key, 0):>8}  {unknown.get(key, 0) or ''}")
    for family in sorted({row["family"] for row in rows}):
        total = sum(row["n_trials"] or 0 for row in rows if row["family"] == family)
        gaps = sum(1 for row in rows if row["family"] == family and row["n_trials"] is None)
        lines.append(f"TOTAL {family:<14}{'':<15}{total:>8}  {f'+ {gaps} uncounted' if gaps else ''}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--legacy-root", type=Path, default=REPO.parent)
    parser.add_argument("--manual", type=Path, default=REPO / "ledger" / "legacy_manual.yaml")
    parser.add_argument("--out", type=Path, default=REPO / "ledger" / "legacy_inventory.jsonl")
    parser.add_argument("--check", action="store_true", help="do not write; fail if the file on disk differs")
    args = parser.parse_args()

    rows = build(args.legacy_root, args.manual)
    text = render(rows)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()

    folders = [r for r in rows if r["class"] != "manual" and r["source"].startswith("order-flow/research_results/")]
    print(f"order-flow/research_results: {len(folders)} folders, every one classified")
    print(summary(rows))
    print(f"rows: {len(rows)}   sha256: {digest}")

    if args.check:
        on_disk = args.out.read_text(encoding="utf-8") if args.out.exists() else ""
        if on_disk != text:
            print(f"MISMATCH: {args.out} differs from a fresh build", file=sys.stderr)
            return 1
        print("check passed: file on disk matches a fresh build")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    print(f"wrote {args.out.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
