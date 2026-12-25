"""Three-phase unbalanced distribution networks, solved by OpenDSS."""

from __future__ import annotations

import math
import threading
from dataclasses import dataclass, field, replace
from typing import Any

import numpy as np
import opendssdirect as dss

from genii_energy import catalogue as cat
from genii_energy.model.components import DistributionNetwork

# OpenDSS keeps one circuit for the whole process.
LOCK = threading.Lock()
PHASES = ("A", "B", "C")
LV_FEEDER_KW = 110.0
"""Load one low-voltage feeder is planned for; more load means more feeders in parallel."""


class DistributionError(RuntimeError):
    pass


@dataclass(frozen=True)
class FeederSpec:
    """One primary substation and its feeders. All feeders are alike."""

    peak_kw: float
    power_factor: float = 0.97
    v_kv: float = 11.0
    v_low_kv: float = 0.4
    primary_mva: float = 48.0
    primary_vk_percent: float = 24.0
    fault_level_mva: float = 750.0
    feeders: int = 6
    feeder_km: float = 4.0
    sections: int = 8
    feeder_type: str = "cable_11_300"
    transformer_kva: float = 500.0
    lv_type: str = "cable_04_185"
    lv_m: float = 200.0
    phase_split: tuple[float, float, float] = (0.36, 0.33, 0.31)
    pv_kw: float = 0.0
    ev_kw: float = 0.0
    battery_kw: float = 0.0
    """Discharging is positive."""
    v_target_pu: float = 1.01
    lv_no_load_pu: float = 1.0825
    """Secondary no-load voltage over nominal: 433 V on a 400 V system is usual in Great Britain."""
    extra_feeders: int = 0
    extra_transformers: int = 0


def from_component(d: DistributionNetwork) -> FeederSpec:
    n = d.primary_substations
    return FeederSpec(
        peak_kw=1000 * d.p_peak_mw / n, power_factor=d.power_factor, v_kv=d.v_primary_kv, v_low_kv=d.v_low_kv, primary_mva=d.primary_mva, feeders=d.feeders, feeder_km=d.feeder_length_km,
        sections=d.substations_per_feeder, feeder_type=d.feeder_type, transformer_kva=d.transformer_kva, lv_type=d.lv_type, lv_m=d.lv_length_m, phase_split=d.phase_split,
    )  # fmt: skip


@dataclass
class FeederFlow:
    converged: bool
    nodes: list[dict[str, Any]] = field(default_factory=list)
    """Each busbar: distance, level, phase voltages in pu, unbalance."""
    lines: list[dict[str, Any]] = field(default_factory=list)
    transformers: list[dict[str, Any]] = field(default_factory=list)
    losses_kw: float = 0.0
    losses_transformers_kw: float = 0.0
    source_kw: float = 0.0
    load_kw: float = 0.0
    imbalance_kw: float = 0.0
    """Power entering the modelled part, less its demand and losses. Zero when the solution is right."""
    primary_loading_percent: float = 0.0


def transformers_per_section(s: FeederSpec) -> int:
    per = s.peak_kw / s.power_factor / s.feeders / s.sections
    return max(1, math.ceil(per / (0.8 * s.transformer_kva))) + s.extra_transformers


def lv_feeders_per_section(s: FeederSpec) -> int:
    return max(1, math.ceil(s.peak_kw / s.feeders / s.sections / LV_FEEDER_KW))


def script(s: FeederSpec, load_scale: float = 1.0) -> list[str]:
    """The network as OpenDSS commands. One feeder is modelled in full; the others load the primary transformer."""
    hv, lv = cat.LINE_TYPES[s.feeder_type], cat.LINE_TYPES[s.lv_type]
    ln = s.v_kv / math.sqrt(3)
    n_tx, n_lv = transformers_per_section(s), lv_feeders_per_section(s)
    circuits = 1 + s.extra_feeders
    q = math.sqrt(1 / s.power_factor**2 - 1)
    out = [
        "Clear", "Set DefaultBaseFrequency=50",
        f"New Circuit.source basekv=33 pu=1.0 phases=3 bus1=grid MVAsc3={s.fault_level_mva} MVAsc1={s.fault_level_mva * 0.7}",
        f"New Transformer.primary phases=3 windings=2 buses=(grid, primary) conns=(delta, wye) kvs=(33, {s.v_kv}) kvas=({s.primary_mva * 1000}, {s.primary_mva * 1000}) xhl={s.primary_vk_percent} %loadloss=0.6 %noloadloss=0.06 %imag=0.3 mintap=0.8 maxtap=1.1 numtaps=24",
        f"New RegControl.oltc transformer=primary winding=2 vreg={120 * s.v_target_pu} band=2.0 ptratio={ln * 1000 / 120:.5f}",
        f"New LineCode.hv nphases=3 r1={hv.r_ohm_per_km} x1={hv.x_ohm_per_km} r0={hv.r0_ohm_per_km} x0={hv.x0_ohm_per_km} c1={hv.c_nf_per_km} c0={hv.c0_nf_per_km} units=km normamps={hv.max_i_ka * 1000}",
        f"New LineCode.lv nphases=3 r1={lv.r_ohm_per_km / n_lv} x1={lv.x_ohm_per_km / n_lv} r0={lv.r0_ohm_per_km / n_lv} x0={lv.x0_ohm_per_km / n_lv} c1=0 c0=0 units=km normamps={lv.max_i_ka * 1000 * n_lv}",
    ]  # fmt: skip
    share = s.peak_kw * load_scale / s.feeders
    other = share * (s.feeders - 1)
    if other > 0:
        out.append(
            f"New Load.others bus1=primary phases=3 conn=wye kv={s.v_kv} kw={other} kvar={other * q} model=1 vminpu=0.7"
        )
        net = (s.ev_kw - s.pv_kw - s.battery_kw) * (s.feeders - 1) / s.feeders
        if net:
            out.append(
                f"New Load.others_der bus1=primary phases=3 conn=wye kv={s.v_kv} kw={net} kvar=0 model=1 vminpu=0.7 vmaxpu=1.3"
            )
    seg = s.feeder_km / s.sections
    prev = "primary"
    for k in range(1, s.sections + 1):
        out.append(
            f"New Line.hv{k} bus1={prev} bus2=ss{k} linecode=hv length={seg} units=km"
            + (f" ! {circuits} circuits" if circuits > 1 else "")
        )
        for c in range(2, circuits + 1):
            out.append(f"New Line.hv{k}_{c} bus1={prev} bus2=ss{k} linecode=hv length={seg} units=km")
        kva = s.transformer_kva * n_tx
        out.append(
            f"New Transformer.tx{k} phases=3 windings=2 buses=(ss{k}, lv{k}) conns=(delta, wye) kvs=({s.v_kv}, {s.v_low_kv * s.lv_no_load_pu}) kvas=({kva}, {kva}) xhl=4.6 %loadloss=1.1 %noloadloss=0.13 %imag=0.3"
        )
        out.append(f"New Line.lva{k} bus1=lv{k} bus2=mid{k} linecode=lv length={s.lv_m / 2000} units=km")
        out.append(f"New Line.lvb{k} bus1=mid{k} bus2=end{k} linecode=lv length={s.lv_m / 2000} units=km")
        kw = share / s.sections
        ev, pv, bat = (x / s.feeders / s.sections for x in (s.ev_kw, s.pv_kw, s.battery_kw))
        for place in ("mid", "end"):
            for ph, w in enumerate(s.phase_split, 1):
                base = f"bus1={place}{k}.{ph} phases=1 conn=wye kv={s.v_low_kv / math.sqrt(3):.6f} model=1 vminpu=0.7 vmaxpu=1.3"
                out.append(f"New Load.d_{place}{k}_{ph} {base} kw={kw * w / 2} kvar={kw * w / 2 * q}")
                if ev:
                    out.append(f"New Load.ev_{place}{k}_{ph} {base} kw={ev * w / 2} kvar=0")
                if pv:
                    out.append(f"New Load.pv_{place}{k}_{ph} {base} kw={-pv * w / 2} kvar=0")
        if bat:
            out.append(
                f"New Load.bat{k} bus1=lv{k} phases=3 conn=wye kv={s.v_low_kv} kw={-bat} kvar=0 model=1 vminpu=0.7 vmaxpu=1.3"
            )
        prev = f"ss{k}"
    out += [
        f"Set VoltageBases=[33, {s.v_kv}, {s.v_low_kv}]",
        "CalcVoltageBases",
        "Set MaxControlIter=60",
        "Set Tolerance=1e-7",
        "Set MaxIterations=500",
        "Solve mode=snap",
    ]
    return out


def unbalance_percent(mags: list[float], angs: list[float]) -> float:
    """Negative-sequence voltage over positive-sequence voltage."""
    v = np.array(mags) * np.exp(1j * np.radians(angs))
    a = np.exp(2j * np.pi / 3)
    pos, neg = abs(v[0] + a * v[1] + a**2 * v[2]) / 3, abs(v[0] + a**2 * v[1] + a * v[2]) / 3
    return float(100 * neg / pos) if pos else 0.0


def solve(s: FeederSpec, load_scale: float = 1.0) -> FeederFlow:
    with LOCK:
        for command in script(s, load_scale):
            dss.Text.Command(command)
            if dss.Error.Number():
                raise DistributionError(f"OpenDSS: {dss.Error.Description()}")
        if not dss.Solution.Converged():
            return FeederFlow(False)
        flow = FeederFlow(True)
        seg = s.feeder_km / s.sections
        for name in dss.Circuit.AllBusNames():
            dss.Circuit.SetActiveBus(name)
            va = dss.Bus.puVmagAngle()
            mags, angs = list(va[0::2]), list(va[1::2])
            if len(mags) < 3 or name == "grid":
                continue
            if name == "primary":
                level, k = "primary", 0
            else:
                prefix = name.rstrip("0123456789")
                k = int(name[len(prefix) :])
                level = {"ss": "feeder", "lv": "transformer", "mid": "lv_middle", "end": "lv_end"}[prefix]
            km = k * seg + {"lv_middle": s.lv_m / 2000, "lv_end": s.lv_m / 1000}.get(level, 0.0)
            flow.nodes.append(
                {
                    "node": name,
                    "level": level,
                    "section": k,
                    "km": km,
                    "a": mags[0],
                    "b": mags[1],
                    "c": mags[2],
                    "min": min(mags[:3]),
                    "max": max(mags[:3]),
                    "unbalance_percent": unbalance_percent(mags[:3], angs[:3]),
                }
            )
        dss.Lines.First()
        while True:
            name = dss.Lines.Name()
            if not name:
                break
            dss.Circuit.SetActiveElement(f"Line.{name}")
            amps = dss.CktElement.CurrentsMagAng()[0:6:2]
            losses = dss.CktElement.Losses()[0] / 1000
            flow.lines.append(
                {
                    "line": name,
                    "ia": amps[0],
                    "ib": amps[1],
                    "ic": amps[2],
                    "loading_percent": 100 * max(amps) / dss.Lines.NormAmps(),
                    "loss_kw": losses,
                }
            )
            if not dss.Lines.Next():
                break
        dss.Transformers.First()
        while True:
            name = dss.Transformers.Name()
            dss.Circuit.SetActiveElement(f"Transformer.{name}")
            powers = dss.CktElement.Powers()
            kva = math.hypot(sum(powers[0:6:2]), sum(powers[1:6:2]))
            rating = s.primary_mva * 1000 if name == "primary" else s.transformer_kva * transformers_per_section(s)
            flow.transformers.append(
                {
                    "transformer": name,
                    "kva": kva,
                    "rating_kva": rating,
                    "loading_percent": 100 * kva / rating,
                    "loss_kw": dss.CktElement.Losses()[0] / 1000,
                }
            )
            if name == "primary":
                flow.primary_loading_percent = 100 * kva / rating
            if not dss.Transformers.Next():
                break
        flow.source_kw = -dss.Circuit.TotalPower()[0]
        # Losses of the modelled feeder, times the number of feeders, and the primary transformer once.
        tx = sum(t["loss_kw"] for t in flow.transformers if t["transformer"] != "primary")
        primary = next(t["loss_kw"] for t in flow.transformers if t["transformer"] == "primary")
        flow.losses_transformers_kw = s.feeders * tx + primary
        flow.losses_kw = s.feeders * (tx + sum(x["loss_kw"] for x in flow.lines)) + primary
        flow.load_kw = s.peak_kw * load_scale + s.ev_kw - s.pv_kw - s.battery_kw
        flow.imbalance_kw = flow.source_kw - flow.load_kw - tx - primary - sum(x["loss_kw"] for x in flow.lines)
    return flow


@dataclass
class Limits:
    hv_low: float = 0.94
    hv_high: float = 1.06
    lv_low: float = 0.94 * 230 / (400 / math.sqrt(3))
    lv_high: float = 1.10 * 230 / (400 / math.sqrt(3))
    unbalance: float = 2.0
    loading: float = 100.0


def judge(flow: FeederFlow, lim: Limits | None = None) -> dict[str, float]:
    """The extreme values, and by how much each limit is exceeded (0 when it is kept)."""
    lim = lim or Limits()
    hv = [n for n in flow.nodes if n["level"] in ("primary", "feeder")]
    lv = [n for n in flow.nodes if n["level"] not in ("primary", "feeder")]
    hv_lines = [x for x in flow.lines if x["line"].startswith("hv")]
    lv_lines = [x for x in flow.lines if x["line"].startswith("lv")]
    tx = [t for t in flow.transformers if t["transformer"] != "primary"]
    out = {
        "hv_min": min(n["min"] for n in hv), "hv_max": max(n["max"] for n in hv), "lv_min": min(n["min"] for n in lv), "lv_max": max(n["max"] for n in lv),
        "unbalance": max(n["unbalance_percent"] for n in flow.nodes), "feeder_loading": max(x["loading_percent"] for x in hv_lines), "lv_loading": max(x["loading_percent"] for x in lv_lines),
        "transformer_loading": max(t["loading_percent"] for t in tx), "primary_loading": flow.primary_loading_percent,
    }  # fmt: skip
    out["low_voltage"] = max(0.0, lim.hv_low - out["hv_min"], lim.lv_low - out["lv_min"])
    out["high_voltage"] = max(0.0, out["hv_max"] - lim.hv_high, out["lv_max"] - lim.lv_high)
    return out


def problems(j: dict[str, float], lim: Limits | None = None) -> list[str]:
    lim = lim or Limits()
    found = []
    if j["feeder_loading"] > lim.loading:
        found.append("feeder")
    if j["transformer_loading"] > lim.loading:
        found.append("transformer")
    if j["lv_loading"] > lim.loading:
        found.append("lv")
    if j["primary_loading"] > lim.loading:
        found.append("primary")
    if j["low_voltage"] > 0:
        found.append("low_voltage")
    if j["high_voltage"] > 0:
        found.append("high_voltage")
    if j["unbalance"] > lim.unbalance:
        found.append("unbalance")
    return found


__all__ = [
    "DistributionError",
    "FeederFlow",
    "FeederSpec",
    "Limits",
    "from_component",
    "judge",
    "problems",
    "replace",
    "script",
    "solve",
]
