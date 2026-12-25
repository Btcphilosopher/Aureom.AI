"""Drawings of the network for paper."""

from __future__ import annotations

import io
from typing import Any

from genii_energy.model.components import (
    Bus,
    Component,
    ExternalGrid,
    Generator,
    Line,
    SolarFarm,
    Storage,
    Substation,
    WindFarm,
)
from genii_energy.model.system import EnergySystem
from genii_energy.reports.charts import INK, LOCK, SOFT

LOADING = ((50, "#84b9f3", "up to 50 %"), (80, "#257de0", "50 to 80 %"), (100, "#b57a00", "80 to 100 %"), (float("inf"), "#dc3c3d", "above 100 %"))
PLACES = (("Wind", WindFarm, "^", "#00b894"), ("Solar", SolarFarm, "s", "#f2a600"), ("Power station", Generator, "D", "#f47230"), ("Storage", Storage, "o", "#6a4ce2"), ("Wider grid", ExternalGrid, "P", "#191919"))


def network_map(system: EnergySystem, loading: dict[str, float], kind: str = "svg") -> bytes | None:
    """Lines at their place, coloured and widened by loading. None when the model has no positions."""
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    def at(x: Component) -> tuple[float, float] | None:
        if x.location:
            return x.location.lon, x.location.lat
        if isinstance(x, Bus) and x.substation and x.substation in system.components:
            return at(system.components[x.substation])
        bus = getattr(x, "bus", None)
        return at(system.components[bus]) if bus in system.components else None

    ends = [(ln, at(system.get(ln.bus_from)), at(system.get(ln.bus_to))) for ln in system.of(Line)]
    ends = [e for e in ends if e[1] and e[2] and e[1] != e[2]]
    if not ends:
        return None
    import math

    with LOCK, matplotlib.rc_context({"font.family": "DejaVu Sans", "font.size": 7.5, "svg.fonttype": "path"}):
        fig = Figure(figsize=(7.2, 5.2), dpi=200, facecolor="white")
        ax = fig.add_subplot(111)
        seen: dict[tuple[Any, Any], int] = {}
        for ln, a, b in ends:
            assert a and b
            key = (min(a, b), max(a, b))
            n = seen[key] = seen.get(key, -1) + 1
            v = loading.get(ln.id)
            colour = "#9a9a9a" if v is None else next(c for top, c, _ in LOADING if v <= top)
            dx, dy = b[0] - a[0], b[1] - a[1]
            size = math.hypot(dx, dy) or 1
            shift = 0.012 * n * (1 if a < b else -1)
            xs, ys = [a[0] - dy / size * shift, b[0] - dy / size * shift], [a[1] + dx / size * shift, b[1] + dx / size * shift]
            ax.plot(xs, ys, color=colour, linewidth=2.4 if system.get(ln.bus_from, Bus).v_nom_kv >= 200 else 1.4, zorder=1, solid_capstyle="round")
            if v is not None:
                f = (0.5, 0.3, 0.7)[n % 3] if a < b else (0.5, 0.7, 0.3)[n % 3]
                ax.annotate(f"{v:.0f} %", (xs[0] + f * (xs[1] - xs[0]), ys[0] + f * (ys[1] - ys[0])), ha="center", va="center", fontsize=6.5, color=INK, bbox={"boxstyle": "round,pad=0.15", "fc": "white", "ec": "none"}, zorder=2)
        handles = [Line2D([], [], color=c, linewidth=2.4, label=t) for _, c, t in LOADING] if loading else []
        for label, cls, marker, colour in PLACES:
            spots = [at(x) for x in system.of(cls)]
            spots = [s for s in spots if s]
            if spots:
                ax.plot([s[0] for s in spots], [s[1] for s in spots], marker, color=colour, markersize=6, markeredgecolor="white", markeredgewidth=0.8, zorder=3)
                handles.append(Line2D([], [], color=colour, marker=marker, linestyle="", label=label))
        for x in system.of(Substation):
            if spot := at(x):
                ax.plot(*spot, "s", color="white", markeredgecolor=INK, markeredgewidth=1.4, markersize=8, zorder=4)
                ax.annotate(x.name.removesuffix(" substation"), spot, xytext=(7, 7), textcoords="offset points", fontsize=8, color=INK, bbox={"boxstyle": "round,pad=0.1", "fc": "white", "ec": "none", "alpha": 0.85}, zorder=5)
        lat = sum(e[1][1] for e in ends) / len(ends)  # type: ignore[index]
        ax.set_aspect(1 / math.cos(math.radians(lat)))
        ax.margins(0.08)
        ax.tick_params(colors=SOFT, length=0, labelsize=6.5)
        ax.set_xlabel("Longitude", color=SOFT)
        ax.set_ylabel("Latitude", color=SOFT)
        for side in ax.spines.values():
            side.set_color("#e7e7e7")
        fig.legend(handles=handles, loc="lower center", ncols=5, frameon=False, fontsize=7, labelcolor=INK)
        fig.tight_layout(rect=(0, 0.09, 1, 1))
        out = io.BytesIO()
        fig.savefig(out, format=kind)
    return out.getvalue()
