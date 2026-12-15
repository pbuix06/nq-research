"""Plotly figures for the findings page. One function per chart; each takes the rows from findings.load()."""

from __future__ import annotations

import json
from pathlib import Path

import plotly.graph_objects as go
from IPython.display import HTML
from plotly.offline import get_plotlyjs

ACCENT = "#2563eb"   # the data the chart is about
MUTED = "#a3a3a3"    # context: the searched window, other treatments
REF = "#525252"      # reference lines
GRID = "#e5e5e5"
FONT = dict(family="Arial, Helvetica, sans-serif", size=13, color="#262626")  # a system font, so plotly measures labels right


_COUNT = 0
_CONFIG = {"displaylogo": False, "responsive": True, "modeBarButtonsToRemove": ["lasso2d", "select2d"]}


def write_plotlyjs(folder: Path) -> None:
    """Write plotly.js beside the page (the page loads it once, from its own folder, so it also works offline)."""
    target = folder / "plotly.min.js"
    text = get_plotlyjs()
    if not target.exists() or target.read_text(encoding="utf-8") != text:
        target.write_text(text, encoding="utf-8")


def show(fig: go.Figure) -> HTML:
    """The figure as HTML, drawn once the page has loaded.

    Drawing waits for the page's load event: a figure drawn while a Quarto dashboard is still being laid out
    measures its labels as zero wide (overlapping buttons and legends, clipped axis labels), and plotly keeps
    those sizes.
    """
    global _COUNT
    _COUNT += 1
    div_id = f"nq-fig-{_COUNT}"
    height = fig.layout.height or 400
    script = (
        "<script>(function () {"
        f"var spec = {fig.to_json()}; var config = {json.dumps(_CONFIG)};"
        f"function draw() {{ Plotly.newPlot('{div_id}', spec.data, spec.layout, config); }}"
        "if (document.readyState === 'complete') { setTimeout(draw, 0); }"
        " else { window.addEventListener('load', function () { setTimeout(draw, 0); }); }"
        "})();</script>"
    )
    return HTML(f'<div id="{div_id}" style="width:100%;height:{height}px"></div>{script}')


def _layout(fig: go.Figure, height: int, **kw) -> go.Figure:
    margin = kw.pop("margin", dict(l=56, r=24, t=48, b=48))
    fig.update_layout(template="plotly_white", height=height, font=FONT, margin=margin,
                      hoverlabel=dict(bgcolor="white", font_size=12), showlegend=kw.pop("showlegend", False), **kw)
    fig.update_xaxes(gridcolor=GRID, zeroline=False)
    fig.update_yaxes(gridcolor=GRID, zeroline=False)
    return fig


def by_year(rows: list[dict]) -> go.Figure:
    """Bars per calendar year; a dropdown switches between both sides, longs and shorts."""
    years = [r["year"] for r in rows]
    colors = [ACCENT if r["trial"] == "T0006" else MUTED for r in rows]
    sides = [("mu_sym", "Both sides"), ("mean_long", "Longs"), ("mean_short", "Shorts")]
    fig = go.Figure()
    for i, (key, name) in enumerate(sides):
        fig.add_bar(x=years, y=[r[key] for r in rows], marker_color=colors, name=name, visible=i == 0,
                    customdata=[[r["window"], r["n_trades"], r["trial"]] for r in rows],
                    hovertemplate="%{x} · %{customdata[0]}<br>" + name + ": %{y:+.4f} RU<br>%{customdata[1]} trades · trial %{customdata[2]}<extra></extra>")
    fig.add_hline(y=0, line_color=REF, line_width=1)
    sealed = [r["year"] for r in rows if r["trial"] == "T0006"]
    searched = [r["year"] for r in rows if r["trial"] != "T0006"]
    for span, text in ((sealed, "Sealed until H1"), (searched, "Searched (R3)")):
        fig.add_annotation(x=(span[0] + span[-1]) / 2, y=1.045, yref="paper", yanchor="bottom", text=text, showarrow=False, font=dict(size=12, color=REF))
        fig.add_shape(type="line", x0=span[0] - 0.4, x1=span[-1] + 0.4, y0=1.03, y1=1.03, yref="paper", line=dict(color=REF, width=1))
    fig.update_layout(updatemenus=[dict(
        type="buttons", direction="right", x=0, y=1.24, xanchor="left", yanchor="top", showactive=True,
        bgcolor="white", bordercolor=GRID, font=dict(size=12), pad=dict(r=4, t=0),
        buttons=[dict(label=name, method="update", args=[{"visible": [j == i for j in range(len(sides))]}]) for i, (_, name) in enumerate(sides)],
    )])
    fig.update_yaxes(title_text="payoff a trade, range units", tickformat="+.2f")
    fig.update_xaxes(dtick=1)
    return _layout(fig, 420, margin=dict(l=64, r=24, t=96, b=40))


def forest(rows: list[dict], refs: list[dict], *, x_title: str, colors: list[str]) -> go.Figure:
    """Dot and 95% interval per estimate, dashed lines for references."""
    labels = [r["label"] for r in rows][::-1]
    est = [r["estimate"] for r in rows][::-1]
    lo = [r["lo"] for r in rows][::-1]
    hi = [r["hi"] for r in rows][::-1]
    fig = go.Figure(go.Scatter(
        x=est, y=labels, mode="markers", marker=dict(size=12, color=colors[::-1]),
        error_x=dict(type="data", symmetric=False, array=[h - e for h, e in zip(hi, est)], arrayminus=[e - l for e, l in zip(est, lo)],
                     thickness=3, width=0, color=REF),
        customdata=list(zip(lo, hi)),
        hovertemplate="%{y}<br>estimate %{x:+.4f}<br>95% interval %{customdata[0]:+.4f} to %{customdata[1]:+.4f}<extra></extra>"))
    fig.add_vline(x=0, line_color=REF, line_width=1)
    points = [0.0] + lo + hi + [r["value"] for r in refs]
    pad = (max(points) - min(points)) * 0.08
    x_range = [min(points) - pad, max(points) + pad]
    for r in refs:
        right_half = (r["value"] - x_range[0]) / (x_range[1] - x_range[0]) > 0.4
        fig.add_vline(x=r["value"], line_dash="dash", line_color=REF, line_width=1.5)
        fig.add_annotation(x=r["value"], y=1.0, yref="paper", yanchor="bottom", xanchor="right" if right_half else "left",
                           text=f"{r['label']}: {r['value']:.4g}", showarrow=False, font=dict(size=12, color=REF))
    fig.update_xaxes(title_text=x_title, tickformat="+.2f", range=x_range)
    fig.update_yaxes(range=[-0.6, len(rows) - 0.4])
    return _layout(fig, 150 + 70 * len(rows), margin=dict(l=24, r=24, t=56, b=56))


def costs(rows: list[dict]) -> go.Figure:
    """Round-trip cost by fill assumption, with the gross the rule had to clear; a dropdown picks the rule."""
    rules = list(dict.fromkeys(r["rule"] for r in rows))
    fig = go.Figure()
    layouts = []
    for i, rule in enumerate(rules):
        rs = [r for r in rows if r["rule"] == rule]
        fig.add_bar(y=[r["treatment"] for r in rs], x=[r["cost_points"] for r in rs], orientation="h", visible=i == 0,
                    marker_color=[ACCENT if r["treatment"] == "Pessimistic fills" else MUTED for r in rs],
                    text=[f"{r['cost_points']:.2f}" for r in rs], textposition="outside", cliponaxis=False,
                    hovertemplate="%{y}: %{x:.3f} points a round trip, fees included<extra>" + rule + "</extra>")
        line = rs[0]["line_points"]
        layouts.append(dict(shapes=[dict(type="line", x0=line, x1=line, y0=0, y1=1, yref="paper", line=dict(color=REF, dash="dash", width=1.5))],
                            annotations=[dict(x=line, y=1.08, yref="paper", text=f"Gross to clear: {line:.2f}", showarrow=False, font=dict(size=12, color=REF))],
                            **{"xaxis.range": [0, max(line, max(r["cost_points"] for r in rs)) * 1.2]}))
    fig.update_layout(**layouts[0])
    fig.update_layout(updatemenus=[dict(
        type="buttons", direction="right", x=0, y=1.32, xanchor="left", yanchor="top", showactive=True,
        bgcolor="white", bordercolor=GRID, font=dict(size=12), pad=dict(r=4, t=0),
        buttons=[dict(label=rule, method="update", args=[{"visible": [j == i for j in range(len(rules))]}, layouts[i]]) for i, rule in enumerate(rules)],
    )])
    fig.update_xaxes(title_text="index points per round trip, one contract")
    fig.update_yaxes(autorange="reversed")
    return _layout(fig, 320, margin=dict(l=24, r=40, t=96, b=48))


def spread(rows: list[dict]) -> go.Figure:
    x = [r["half_hour"] for r in rows]
    fig = go.Figure()
    fig.add_scatter(x=x, y=[r["p90"] for r in rows], name="90th percentile", mode="lines+markers", line=dict(color=MUTED, dash="dot", width=2))
    fig.add_scatter(x=x, y=[r["median"] for r in rows], name="Median", mode="lines+markers", line=dict(color=ACCENT, width=2.5),
                    customdata=[[r["one_tick"], r["three_plus"]] for r in rows],
                    hovertemplate="%{x}: median %{y:.2f} ticks<br>one tick wide %{customdata[0]:.0%} · three or more %{customdata[1]:.0%}<extra></extra>")
    fig.add_hline(y=1, line_dash="dash", line_color=REF, annotation_text="one tick, the cost floor's assumption",
                  annotation_position="top left", annotation_font_size=12)
    fig.update_yaxes(title_text="quoted spread, ticks", rangemode="tozero")
    fig.update_xaxes(title_text="half-hour starting, New York")
    return _layout(fig, 340, showlegend=True, legend=dict(orientation="h", y=1.12, x=0))


def stop_fill(rows: list[dict]) -> go.Figure:
    names = [r["measure"] for r in rows]
    fig = go.Figure()
    for r in rows:
        color = ACCENT if "model b" in r["measure"] else MUTED
        fig.add_scatter(x=[r["median"], r["p90"]], y=[r["measure"]] * 2, mode="lines", line=dict(color=color, width=4), hoverinfo="skip")
    fig.add_scatter(x=[r["median"] for r in rows], y=names, mode="markers", name="Median",
                    marker=dict(size=11, color=[ACCENT if "model b" in n else MUTED for n in names]),
                    customdata=[[r["mean"], r["p99"], r["max"]] for r in rows],
                    hovertemplate="%{y}<br>median %{x} ticks · mean %{customdata[0]}<br>99th %{customdata[1]} · largest %{customdata[2]}<extra></extra>")
    fig.add_scatter(x=[r["p90"] for r in rows], y=names, mode="markers", name="90th percentile",
                    marker=dict(size=10, color="white", line=dict(width=2, color=[ACCENT if "model b" in n else MUTED for n in names])),
                    hovertemplate="%{y}<br>90th percentile %{x} ticks<extra></extra>")
    fig.update_xaxes(title_text="ticks beyond the range level", range=[-1.5, max(r["p90"] for r in rows) * 1.08])
    fig.update_yaxes(autorange="reversed")
    return _layout(fig, 340, margin=dict(l=24, r=24, t=24, b=56))


def search(rows: list[dict]) -> go.Figure:
    fig = go.Figure(go.Bar(
        y=[r["group"] for r in rows], x=[r["n_trials"] for r in rows], orientation="h",
        marker_color=[ACCENT if ("NQ" in r["group"] or "repository" in r["group"]) else MUTED for r in rows],
        text=[r["n_trials"] for r in rows], textposition="outside", cliponaxis=False,
        hovertemplate="%{y}: %{x} recorded tries<extra></extra>"))
    fig.update_yaxes(autorange="reversed")
    fig.update_xaxes(title_text="recorded tries")
    return _layout(fig, 340, margin=dict(l=24, r=40, t=24, b=48))
