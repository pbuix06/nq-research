"""What the three readout scripts print. Read from the result dicts; nothing is computed here."""

from __future__ import annotations

from typing import Any


def _num(value: Any, digits: int = 4) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def head(out: dict[str, Any]) -> list[str]:
    pf, r = out["preflight"], out["result"]
    lines = [f"{pf.label}: ledger row {out['trial_id']} written before this output."]
    lines.append(f"  pre-registration tag commit {pf.tag_commit[:12]}; run from {pf.head_commit[:12]}"
                 + ("" if pf.at_tag else " (not the tagged commit: listed as a deviation)"))
    if pf.rerun_of:
        lines.append(f"  a rerun of {pf.rerun_of}, reason: {pf.rerun_reason}")
    lines.append(f"  sessions {r.get('first_session')} to {r.get('last_session')}")
    return lines


def r1(out: dict[str, Any]) -> list[str]:
    r = out["result"]
    s, ci, cm = r["shuffled_predictor"], r["beta_bootstrap_ci"], r["close_momentum"]
    return head(out) + [
        f"  observations {r['n']:,}; costs: {r['costs']}",
        f"  slope of r_LH on r_ROD {_num(r['beta'])}, Newey-West t {_num(r['t'], 2)} at lag {r['newey_west_lag']} "
        f"(half {_num(r['t_other_lags']['half'], 2)}, double {_num(r['t_other_lags']['double'], 2)}), one-sided p {_num(r['p_one_sided'])}",
        f"  bootstrap {ci['level']:.0%} interval for the slope: {_num(ci['lo'])} to {_num(ci['hi'])}; R2 {_num(100 * r['r_squared'], 3)}%",
        f"  shuffled predictor: p {_num(s['p_value'])} over {s['draws']:,} shuffles; shuffled slopes mean {_num(s['shuffled_slope_mean'])}, sd {_num(s['shuffled_slope_sd'])}",
        f"  close-momentum rule on these sessions (for R2): {cm['n_trades']:,} trades, mean {_num(cm['mean_ru'])} range units",
        f"  line: slope > 0, t >= {r['lines']['pass_t']:g}, shuffle p <= {r['lines']['shuffle_p']:g}.  VERDICT: {r['verdict'].upper()}",
    ]


def r2(out: dict[str, Any]) -> list[str]:
    r = out["result"]
    rows = head(out) + [f"  quote-year sessions {r['n_sessions']}; {r['payoffs']}", "  mean round-trip cost, index points, fees included:"]
    for name, label in (("opening_range", "opening range "), ("close_momentum", "close momentum")):
        c = r["costs_points"][name]
        rows.append(f"    {label}  trades {c['n_trades']:>4}   model b {_num((c['model_b'] or {}).get('mean'), 3)}   "
                    f"tick floor {_num((c['tick_floor'] or {}).get('mean'), 3)}   measured spread {_num((c['measured'] or {}).get('mean'), 3)}"
                    f"   (sessions not matched: {c['sessions_not_matched_across_treatments']})")
    o, c = r["lines"]["opening_range"], r["lines"]["close_momentum"]
    rows += [
        f"  opening-range line: cost {_num(o['mean_cost_points'], 3)} below {o['share']:.0%} of {_num(o['gross_mean_points_dev'], 2)} = {_num(o['limit_points'], 3)}?  {o['verdict'].upper()}",
        f"  close-momentum line: {_num(c['mean_payoff_ru_r1'])} RU x median unit {_num(c['median_range_unit_points'], 2)} = {_num(c['payoff_points_at_that_unit'], 3)} "
        f"above cost {_num(c['mean_cost_points'], 3)}?  {c['verdict'].upper()}",
        f"  trading claims kept: {', '.join(r['trading_claims_kept']) or 'none'}.  VERDICT: {r['verdict'].upper()}",
    ]
    return rows


def r3(out: dict[str, Any]) -> list[str]:
    r = out["result"]
    rows = head(out) + [f"  sessions {r['n_sessions']:,}; costs: {r['costs']}; all payoffs in range units"]
    for name, label in (("opening_range", "09:30 range"), ("shifted_range", "11:00 range")):
        x, s = r[name], r[name]["sign_randomisation"]
        rows.append(f"    {label}  trades {x['n_trades']:>5} (long {x['n_long']}, short {x['n_short']})   long mean {_num(x['mean_long'])}   "
                    f"short mean {_num(x['mean_short'])}   mu_sym {_num(x['mu_sym'])}   randomisation p {_num(s['p_value'])}, 95th percentile {_num(s['draw_q95'])}")
    ci, d = r["opening_range"]["mu_sym_bootstrap_ci"], r["difference"]
    rows.append(f"  09:30 mu_sym, bootstrap {ci['level']:.0%} interval: {_num(ci['lo'])} to {_num(ci['hi'])}")
    rows.append(f"  difference 09:30 minus 11:00: {_num(d['observed'])} (p {_num(d['p_value_eager'])}, a little too eager: D-034)")
    rows.append("  by year: mu_sym of the 09:30 range / of the 11:00 range")
    for year, y in r["by_year"].items():
        rows.append(f"    {year}  {_num(y['opening']['mu_sym'])} ({y['opening']['n_trades']} trades)   {_num(y['shifted']['mu_sym'])} ({y['shifted']['n_trades']} trades)")
    lines = r["lines"]
    rows.append(f"  lines: above the 95th percentile of its draws {'yes' if lines['beats_chance'] else 'no'}; "
                f"above the 11:00 range {'yes' if lines['beats_shifted'] else 'no'}.  VERDICT: {r['verdict'].upper()}")
    return rows
