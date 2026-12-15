"""The study's recorded results, read from files committed in this repository.

Reads TRIAL_LEDGER.jsonl (trials T0001 to T0006), docs/COSTS.md, docs/POWER.md and
ledger/legacy_inventory.jsonl. Computes no new statistic from market data: every number
here was recorded before this module existed.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PUBLISHED_SLOPE = 0.0418  # Baltussen, Da, Lammers, Martens, JFE 142 (2021), Table 2 Panel A, pooled


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _md_table(path: Path, first_header: str, second_header: str | None = None) -> list[list[str]]:
    """The markdown table whose header starts with these cells (empty string for a blank cell), as rows of cells."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if line.startswith("|") and cells[0] == first_header and (second_header is None or cells[1:2] == [second_header]):
            rows = []
            for body in lines[i + 2:]:
                if not body.startswith("|"):
                    break
                rows.append([c.strip() for c in body.strip().strip("|").split("|")])
            return [cells] + rows
    raise ValueError(f"no table starting with {first_header!r} in {path}")


def _num(text: str) -> float:
    return float(text.replace(",", "").replace("%", ""))


def trials(repo: Path = REPO) -> dict[str, dict]:
    return {r["trial_id"]: r["result"] for r in _jsonl(repo / "TRIAL_LEDGER.jsonl") if r["record"] == "trial"}


def load(repo: Path = REPO) -> dict[str, list[dict]]:
    T = trials(repo)
    r1, r2, r3, h1 = T["T0003"], T["T0005"], T["T0004"], T["T0006"]
    out: dict[str, list[dict]] = {}

    out["verdicts"] = [
        {"readout": "H1", "name": "Opening-range rule, sealed 2010-2021", "kind": "confirmatory", "trial": "T0006",
         "statistic": "mu_sym, range units", "value": h1["test"]["mu_sym"], "verdict": "Fail",
         "detail": f"t {h1['test']['t']:.2f}, one-sided p {h1['test']['p_one_sided']:.2f}; {h1['n_sessions']:,} sessions"},
        {"readout": "R1", "name": "Close effect, NQ 2010-2020", "kind": "confirmatory", "trial": "T0003",
         "statistic": "Newey-West t of the slope", "value": r1["t"], "verdict": "Fail",
         "detail": f"needed t >= 2; slope {r1['beta']:.4f}; {r1['n']:,} sessions"},
        {"readout": "R3", "name": "Opening range on the searched window", "kind": "exploratory", "trial": "T0004",
         "statistic": "mu_sym, range units", "value": r3["opening_range"]["mu_sym"], "verdict": "Pass, not evidence",
         "detail": f"NQ 2022-2026, already searched; 11:00 range {r3['shifted_range']['mu_sym']:.4f}"},
        {"readout": "R2", "name": "Cost of a round trip", "kind": "exploratory", "trial": "T0005",
         "statistic": "index points, pessimistic fills", "value": r2["lines"]["opening_range"]["mean_cost_points"],
         "verdict": "Pass", "detail": f"line {r2['lines']['opening_range']['limit_points']:.2f} points; one year of quotes"},
    ]

    out["by_year"] = [
        {"year": int(y), "window": "Sealed until H1", "trial": "T0006", "mu_sym": v["mu_sym"], "mean_long": v["mean_long"],
         "mean_short": v["mean_short"], "n_trades": v["n_trades"]}
        for y, v in sorted(h1["by_year"].items())
    ] + [
        {"year": int(y), "window": "Searched (R3)", "trial": "T0004", "mu_sym": v["opening"]["mu_sym"],
         "mean_long": v["opening"]["mean_long"], "mean_short": v["opening"]["mean_short"], "n_trades": v["opening"]["n_trades"]}
        for y, v in sorted(r3["by_year"].items())
    ]

    power = _md_table(repo / "docs" / "POWER.md", "Test")
    h1_row = next(r for r in power[1:] if r[0].startswith("H1"))
    mde = float(re.search(r"([0-9.]+) range units", h1_row[2]).group(1))
    out["estimates"] = [
        {"label": "2010-2021, sealed (H1)", "trial": "T0006", "estimate": h1["test"]["mu_sym"],
         "lo": h1["mu_sym_bootstrap_ci"]["lo"], "hi": h1["mu_sym_bootstrap_ci"]["hi"]},
        {"label": "2022-2026, searched (R3)", "trial": "T0004", "estimate": r3["opening_range"]["mu_sym"],
         "lo": r3["opening_range"]["mu_sym_bootstrap_ci"]["lo"], "hi": r3["opening_range"]["mu_sym_bootstrap_ci"]["hi"]},
    ]
    out["mde"] = [{"label": "Smallest detectable effect", "value": mde}]
    out["r1_slope"] = [{"label": "NQ 2010-2020 (R1)", "estimate": r1["beta"], "lo": r1["beta_bootstrap_ci"]["lo"],
                        "hi": r1["beta_bootstrap_ci"]["hi"], "t": r1["t"], "p": r1["p_one_sided"],
                        "shuffle_p": r1["shuffled_predictor"]["p_value"]}]
    out["published"] = [{"label": "Published slope", "value": PUBLISHED_SLOPE}]

    st, rg, sr, t = h1["stability"], h1["ranges"], h1["sign_randomisation"], h1["test"]
    out["gates"] = [
        {"gate": "G1", "check": "One-sided p of the t on mu_sym", "needed": "at most 0.05", "found": f"{t['p_one_sided']:.3f}", "passed": t["p_one_sided"] <= 0.05},
        {"gate": "G2", "check": "Long-side mean", "needed": "above 0", "found": f"{t['mean_long']:+.4f}", "passed": t["mean_long"] > 0},
        {"gate": "G2", "check": "Short-side mean", "needed": "above 0", "found": f"{t['mean_short']:+.4f}", "passed": t["mean_short"] > 0},
        {"gate": "G2", "check": "mu_sym against 10,000 random-side draws", "needed": f"above {sr['draw_q95']:.4f}", "found": f"{sr['observed']:+.4f}", "passed": sr["observed"] > sr["draw_q95"]},
        {"gate": "G3", "check": "Eras with mu_sym above 0", "needed": "2 of 3", "found": f"{st['eras_positive']} of 3", "passed": st["eras_ok"]},
        {"gate": "G3", "check": "Summed payoff, no year above half", "needed": "above 0", "found": f"{st['summed_payoff']:+.1f}", "passed": st["years_ok"]},
        {"gate": "G3", "check": "mu_sym with a 15-minute range", "needed": "above 0, half the main", "found": f"{rg['mu_sym']['15 minutes']:+.4f}", "passed": rg["ok"]["15 minutes"]},
        {"gate": "G3", "check": "mu_sym with a 60-minute range", "needed": "above 0, half the main", "found": f"{rg['mu_sym']['60 minutes']:+.4f}", "passed": rg["ok"]["60 minutes"]},
    ]

    out["costs"] = []
    for rule, label in (("opening_range", "Opening range"), ("close_momentum", "Close momentum")):
        c, line = r2["costs_points"][rule], r2["lines"][rule]
        gross = line.get("limit_points") or line.get("payoff_points_at_that_unit")
        for key, name in (("tick_floor", "One-tick floor"), ("measured", "Measured spread"), ("model_b", "Pessimistic fills")):
            out["costs"].append({"rule": label, "treatment": name, "cost_points": c[key]["mean"], "line_points": gross, "n_trades": c["n_trades"]})

    spread = _md_table(repo / "docs" / "COSTS.md", "Half-hour (New York)")
    head = spread[0]
    col = {name: head.index(name) for name in ("Half-hour (New York)", "Spread by second, median", "Quote 1 tick wide", "3+ ticks wide")}
    p90_by_second = head.index("Spread by second, median") + 1
    out["spread"] = [{"half_hour": r[col["Half-hour (New York)"]], "median": _num(r[col["Spread by second, median"]]),
                      "p90": _num(r[p90_by_second]), "one_tick": _num(r[col["Quote 1 tick wide"]]) / 100,
                      "three_plus": _num(r[col["3+ ticks wide"]]) / 100} for r in spread[1:]]

    names = {"Model a": "Bar fills (model a)", "Model b": "Pessimistic fills (model b)",
             "Average of what traded through it at that instant": "Average fill at that instant",
             "Worst price of that instant": "Worst price at that instant"}
    stop = _md_table(repo / "docs" / "COSTS.md", "", "Median")
    out["stop_fill"] = [{"measure": names.get(r[0], r[0]), "median": _num(r[1]), "mean": _num(r[2]), "p90": _num(r[3]),
                         "p99": _num(r[4]), "max": _num(r[5])} for r in stop[1:]]

    inv = _jsonl(repo / "ledger" / "legacy_inventory.jsonl")
    groups = [("config", "Breakout configurations, NQ 2022-2026"), ("cost_variant", "Cost variants of those, NQ 2022-2026"),
              ("split", "Sub-period re-runs, NQ 2022-2026"), ("logged_trial", "Breakout trials on US stocks, 2020-2023"),
              ("manual", "October 2026 exploration, NQ 2022-2026")]
    out["search"] = [{"group": label, "n_trials": sum(int(r["n_trials"]) for r in inv if r["family"] == "opening_range"
                                                      and r["class"] == cls and str(r.get("n_trials")) not in ("None", ""))}
                     for cls, label in groups]
    out["search"].append({"group": "This repository before H1 (T0001, T0002, T0004)", "n_trials": sum(k in T for k in ("T0001", "T0002", "T0004"))})
    return out
