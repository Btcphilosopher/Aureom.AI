"""Static charts for Word, PowerPoint and PDF reports."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
INK, MUTED, GRID = "#191919", "#666666", "#e4e4e4"


def compact(value: float, _pos: object = None) -> str:
    size = abs(value)
    for limit, suffix in ((1e9, "B"), (1e6, "M"), (1e4, "K")):
        if size >= limit:
            scaled = value / {"B": 1e9, "M": 1e6, "K": 1e3}[suffix]
            return f"{scaled:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{value:,.0f}"


def _axes(title: str, width: float, height: float):  # type: ignore[no-untyped-def]
    plt.rcParams["font.family"] = ["DejaVu Sans"]
    fig, ax = plt.subplots(figsize=(width, height), dpi=200)
    fig.patch.set_facecolor("white")
    ax.set_title(title, loc="left", fontsize=11, color=INK, fontweight="bold", pad=12)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8.5, length=0)
    ax.set_axisbelow(True)
    return fig, ax


def bar_chart(
    path: Path, title: str, labels: list[str], values: list[float], *, prefix: str = "", target: float | None = None
) -> Path:
    """Ranked horizontal bars in one hue with the value at each tip."""
    height = 0.75 + 0.42 * max(len(labels), 2)
    fig, ax = _axes(title, 6.6, height)
    top = max([*values, target or 0, 1e-9])
    ax.set_xlim(min(0.0, *values) * 1.12, top * 1.16)
    ax.set_ylim(len(labels) - 0.4, -0.6)
    for i, v in enumerate(values):
        ax.barh(i, v, height=0.52, color=SERIES[0], linewidth=0)
        ax.annotate(f"{prefix}{compact(v)}", (max(v, 0), i), xytext=(5, 0), textcoords="offset points", va="center",
                    fontsize=8.5, color=INK)  # fmt: skip
    if target is not None:
        ax.axvline(target, color=MUTED, linewidth=1.2, linestyle=(0, (6, 4)))
    ax.set_yticks(range(len(labels)), labels)
    ax.tick_params(axis="y", labelcolor=INK)
    ax.xaxis.set_visible(False)
    ax.spines["bottom"].set_visible(False)
    return _save(fig, path)


def line_chart(path: Path, title: str, labels: list[str], series: dict[str, list[float]], *, prefix: str = "") -> Path:
    fig, ax = _axes(title, 6.6, 3.1)
    x = range(len(labels))
    for i, (name, ys) in enumerate(list(series.items())[: len(SERIES)]):
        ax.plot(x, ys, color=SERIES[i], linewidth=2, solid_capstyle="round", solid_joinstyle="round", label=name)
        ax.plot(len(ys) - 1, ys[-1], "o", color=SERIES[i], markersize=7, markeredgecolor="white", markeredgewidth=1.6)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, p: f"{prefix}{compact(v)}"))
    values = [v for ys in series.values() for v in ys]
    if values and min(values) > 0.6 * max(values):  # movement would be invisible against a zero baseline
        pad = (max(values) - min(values)) * 0.25 or max(values) * 0.05
        ax.set_ylim(min(values) - pad, max(values) + pad)
    else:
        ax.set_ylim(bottom=min(0, *values))
    ax.set_xticks(list(x), labels)
    ax.margins(x=0.03)
    if len(series) > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=min(4, len(series)), frameon=False, fontsize=8.5,
                  labelcolor=INK, handlelength=1.4)  # fmt: skip
    return _save(fig, path)


def grouped_bars(
    path: Path, title: str, labels: list[str], series: dict[str, list[float]], *, prefix: str = ""
) -> Path:
    fig, ax = _axes(title, 6.6, 3.1)
    n = len(series)
    width = min(0.72 / n, 0.3)
    for i, (name, ys) in enumerate(series.items()):
        offsets = [j + (i - (n - 1) / 2) * (width + 0.025) for j in range(len(labels))]
        ax.bar(offsets, ys, width=width, color=SERIES[i], label=name, linewidth=0)
    ax.yaxis.grid(True, color=GRID, linewidth=0.8)
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, p: f"{prefix}{compact(v)}"))
    ax.set_xticks(range(len(labels)), labels)
    if n > 1:
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.12), ncol=min(4, n), frameon=False, fontsize=8.5,
                  labelcolor=INK, handlelength=1, handleheight=1)  # fmt: skip
    return _save(fig, path)


def _save(fig, path: Path) -> Path:  # type: ignore[no-untyped-def]
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(path, facecolor="white", bbox_inches="tight", pad_inches=0.12)
    plt.close(fig)
    return path


__all__ = ["SERIES", "bar_chart", "compact", "grouped_bars", "line_chart"]
