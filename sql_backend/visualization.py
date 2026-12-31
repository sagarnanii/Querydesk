import re

import pandas as pd
import plotly.graph_objects as go

from .formatting import label

COLORS = ["#087966", "#3468c6", "#d88429", "#8d60a9", "#47a6ae", "#b5596a", "#6a8051", "#6887a4"]


def default_measures(measures):
    """Keep counts and percentages off an INR scale by default."""
    rupees = [c for c in measures if "inr" in c.lower().split("_")]
    if rupees:
        return rupees[:2]
    # Keep side-by-side periods such as sales_2024 and sales_2025 together.
    if not measures:
        return []

    def series(name):
        return re.sub(r"\d{4}", "YYYY", name)

    return [c for c in measures if series(c) == series(measures[0])][:2]


def _identifier(name):
    return name.lower() == "id" or name.lower().endswith("_id") or name.endswith(("Id", "ID"))


def chart_options(frame):
    if frame.empty:
        return [], [], []
    measures = [c for c in frame.select_dtypes(include="number") if not _identifier(c)]
    dims = [c for c in frame.columns if c not in measures]
    if not measures:
        return [], [], []
    if len(frame) == 1:
        return ["KPI"], dims, measures
    if not dims and len(measures) > 1:
        return ["Scatter", "Bar", "Line"], list(frame.columns), measures
    if not dims:
        return [], [], measures
    dims.sort(key=lambda c: (_identifier(c), pd.api.types.is_numeric_dtype(frame[c])))
    temporal = any(t in dims[0].lower() for t in ("date", "month", "year", "day", "week"))
    styles = ["Line", "Bar"] if temporal else ["Bar", "Line"]
    if len(frame) <= 12:
        styles.append("Donut")
    if len(measures) > 1:
        styles.append("Scatter")
    return styles, dims, measures


def figure(frame, style, x, ys):
    data = frame.sort_values(x) if style == "Line" else frame
    fig = go.Figure()
    if style == "Donut":
        values = data[ys[0]]
        if values.isna().any() or values.min() < 0 or not values.sum() or not data[x].is_unique:
            raise ValueError(
                "Donut charts need unique labels and non-negative values with a positive total."
            )
        fig.add_pie(labels=data[x], values=values, hole=0.62, marker_colors=COLORS)
    else:
        for i, y in enumerate(ys):
            opts = {
                "x": data[x],
                "y": data[y],
                "name": label(y),
                "marker_color": COLORS[i % len(COLORS)],
            }
            if style == "Bar":
                fig.add_bar(**opts)
            else:
                fig.add_scatter(**opts, mode="markers" if style == "Scatter" else "lines+markers")
        fig.update_yaxes(
            gridcolor="#e6ebee",
            tickformat=",.2~f",
            automargin=True,
            title=label(ys[0]) if len(ys) == 1 else None,
        )
        fig.update_xaxes(title=label(x), automargin=True)
    fig.update_layout(
        height=345,
        margin={"t": 12, "b": 20, "l": 68, "r": 20},
        bargap=0.32,
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font={"family": "Arial", "color": "#33485a"},
        legend={"orientation": "h", "y": 1.12},
        showlegend=len(ys) > 1 or style == "Donut",
    )
    return fig


def csv_bytes(frame):
    # Guard formula-like string cells and user-controlled SQL column aliases.
    def safe(v):
        if isinstance(v, str) and re.match(r"^\s*[=+@\-\t\r]", v):
            return "'" + v
        return v

    output = frame.map(safe)
    output.columns = [safe(c) for c in frame.columns]
    return output.to_csv(index=False).encode("utf-8-sig")
