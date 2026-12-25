"""Charts for paper: light surface, thin marks, one axis, names and numbers in ink rather than in the colour of the data."""

from __future__ import annotations

import io
import threading
from datetime import datetime
from typing import Any

import numpy as np

from genii_energy.studies.core import Chart

SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647")
INK, SOFT, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
LOCK = threading.Lock()


def _times(x: list[Any]) -> list[Any]:
    if x and isinstance(x[0], str) and len(x[0]) >= 10 and x[0][4:5] == "-":
        try:
            return [datetime.fromisoformat(v) for v in x]
        except ValueError:
            return x
    return x


def draw(chart: Chart, kind: str = "svg", width: float = 7.2, height: float = 2.9) -> bytes:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.dates as md
    from matplotlib.figure import Figure

    x = _times(chart.x)
    names = bool(x) and isinstance(x[0], str)
    at: Any = np.arange(len(x)) if names else x
    with LOCK, matplotlib.rc_context({"font.family": "DejaVu Sans", "font.size": 8, "svg.fonttype": "path"}):
        fig = Figure(figsize=(width, height), dpi=200, facecolor="white")
        ax = fig.add_subplot(111)
        traces = [t for t in chart.traces if t.style not in ("band_low", "band_high", "limit")]
        for t in (t for t in chart.traces if t.style == "limit"):
            ax.plot(at, _n(t.values), color=SOFT, linewidth=1.0, linestyle=(0, (6, 4)), label=t.label)
        low = next((t for t in chart.traces if t.style == "band_low"), None)
        high = next((t for t in chart.traces if t.style == "band_high"), None)
        if low and high:
            ax.fill_between(at, _n(low.values), _n(high.values), color=SERIES[0], alpha=0.12, linewidth=0, label=high.label or low.label)
        shown, rest = traces[:8], traces[8:]
        stacked = [t for t in shown if t.stack]
        bars = [t for t in shown if t.style == "bar"]
        if stacked:
            if rest:
                shown, stacked = shown[:7], [t for t in shown[:7] if t.stack]
            up, down = np.zeros(len(x)), np.zeros(len(x))
            groups = [(t.label, _n(t.values), SERIES[i]) for i, t in enumerate(shown) if t.stack]
            other = [t for t in traces if t.stack and t not in shown]
            if other:
                groups.append(("Other", np.sum([_n(t.values) for t in other], axis=0), "#9a9a9a"))
            for label, values, colour in groups:
                v = np.nan_to_num(values)
                p, n = np.clip(v, 0, None), np.clip(v, None, 0)
                if bars:
                    ax.bar(at, p, bottom=up, color=colour, width=_bar(at), label=label, edgecolor="white", linewidth=0.6)
                    ax.bar(at, n, bottom=down, color=colour, width=_bar(at), edgecolor="white", linewidth=0.6)
                else:
                    ax.fill_between(at, up, up + p, color=colour, label=label, edgecolor="white", linewidth=0.4, step=None)
                    ax.fill_between(at, down, down + n, color=colour, edgecolor="white", linewidth=0.4)
                up, down = up + p, down + n
        for i, t in enumerate(shown):
            if t.stack:
                continue
            c, v = INK if stacked else SERIES[i % 8], _n(t.values)
            if t.style == "bar":
                k = bars.index(t)
                w = _bar(at) / max(1, len(bars))
                ax.bar(np.asarray(at) + (k - (len(bars) - 1) / 2) * w if names else at, v, width=w * 0.94, color=c, label=t.label)
            elif t.style == "points":
                ax.plot(at, v, "o", color=c, markersize=4, label=t.label)
            elif t.style == "step":
                ax.step(at, v, where="post", color=c, linewidth=1.4, label=t.label)
            else:
                ax.plot(at, v, color=c, linewidth=1.4, label=t.label, solid_joinstyle="round")
                if t.style == "area":
                    ax.fill_between(at, 0, v, color=c, alpha=0.1, linewidth=0)
        for line in chart.limits:
            ax.axhline(float(line["value"]), color=SOFT, linewidth=1.0, linestyle=(0, (6, 4)))
            ax.annotate(str(line.get("label", "")), (1, float(line["value"])), xycoords=("axes fraction", "data"), xytext=(-2, 2), textcoords="offset points", ha="right", va="bottom", color=SOFT, fontsize=7)
        if names:
            ax.set_xticks(at, [str(v)[:22] for v in x], rotation=0 if len(x) <= 8 and max(len(str(v)) for v in x) < 14 else 35, ha="center" if len(x) <= 8 and max(len(str(v)) for v in x) < 14 else "right")
        elif x and isinstance(x[0], datetime):
            days = (x[-1] - x[0]).total_seconds() / 86400
            locator = md.HourLocator(byhour=range(0, 24, 6 if days <= 2 else 12)) if days <= 4 else md.DayLocator(interval=1 + int(days // 8)) if days <= 40 else md.AutoDateLocator(maxticks=9)
            ax.xaxis.set_major_locator(locator)
            ax.xaxis.set_major_formatter(md.ConciseDateFormatter(locator))
        ax.set_ylabel(f"{chart.y_label}, {chart.y_unit}" if chart.y_unit else chart.y_label, color=SOFT)
        if not (x and isinstance(x[0], datetime)):
            ax.set_xlabel(f"{chart.x_label}, {chart.x_unit}" if chart.x_unit else chart.x_label, color=SOFT)
        ax.grid(axis="y", color=GRID, linewidth=0.7)
        ax.set_axisbelow(True)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(AXIS)
        ax.tick_params(colors=SOFT, length=0)
        ax.margins(x=0.01)
        handles, labels = ax.get_legend_handles_labels()
        if len(labels) > 1:
            fig.legend(handles, labels, loc="upper left", ncols=min(4, len(labels)), frameon=False, fontsize=7, labelcolor=INK, bbox_to_anchor=(0.0, 1.0), borderaxespad=0.2)
        rows = -(-len(labels) // 4) if len(labels) > 1 else 0
        fig.tight_layout(rect=(0, 0, 1, 1 - 0.065 * rows * 2.9 / height))
        out = io.BytesIO()
        fig.savefig(out, format=kind, metadata={"Date": None} if kind == "svg" else None)
    return out.getvalue()


def _n(values: list[Any]) -> np.ndarray:
    return np.array([np.nan if v is None else float(v) for v in values])


def _bar(at: Any) -> Any:
    if len(at) > 1 and isinstance(at[0], datetime):
        return (at[1] - at[0]).total_seconds() / 86400 * 0.85
    if isinstance(at, np.ndarray) or not len(at) > 1:
        return 0.6
    return abs(float(at[1]) - float(at[0])) * 0.8
