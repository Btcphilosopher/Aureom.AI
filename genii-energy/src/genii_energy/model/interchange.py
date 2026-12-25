"""Import and export of network files."""

from __future__ import annotations

import csv
import io
import json
import math
import re
import zipfile
from typing import Any

from genii_energy.model.components import Bus, ExternalGrid, Generator, Line, Load, Provenance, Shunt, Transformer
from genii_energy.model.system import EnergySystem, ModelError


def from_json(text: str) -> EnergySystem:
    try:
        return EnergySystem.model_validate_json(text)
    except ValueError as e:
        raise ModelError(f"This is not a GENII ENERGY model file: {e}") from None


COLUMNS = {"bus": 13, "gen": 8, "branch": 11}  # The fewest a row of each table must have.


def _matrix(text: str, name: str) -> list[list[float]]:
    m = re.search(rf"mpc\.{name}\s*=\s*\[(.*?)\]\s*;", text, re.S)
    if not m:
        return []
    rows = []
    for raw in re.split(r"[;\n]", re.sub(r"%[^\n]*", "", m.group(1))):
        values = raw.replace(",", " ").split()
        if values:
            try:
                rows.append([float(v) for v in values])
            except ValueError:
                raise ModelError(f"mpc.{name} holds something that is not a number: '{raw.strip()[:60]}'") from None
            if len(values) < COLUMNS[name]:
                raise ModelError(f"Row {len(rows)} of mpc.{name} is incomplete: it has {len(values)} of at least {COLUMNS[name]} columns")
    return rows


def from_matpower(text: str, name: str = "Imported network", frequency_hz: float = 50.0) -> EnergySystem:
    """Read a MATPOWER version 2 case. Impedances are turned into ohm per km on a nominal length of 1 km."""
    base_match = re.search(r"mpc\.baseMVA\s*=\s*([\d.eE+]+)", text)
    buses, gens, branches = _matrix(text, "bus"), _matrix(text, "gen"), _matrix(text, "branch")
    if not base_match or not buses or not branches:
        raise ModelError("The file has no mpc.baseMVA, mpc.bus or mpc.branch, so it is not a MATPOWER case")
    base = float(base_match.group(1))
    prov = Provenance(source="imported", reference=name)
    c: list[Any] = []
    kv: dict[int, float] = {}
    note = {"v_nom_kv": "The file gives no base voltage; 132 kV was taken. Per-unit results do not depend on it"}
    for b in buses:
        n = int(b[0])
        kv[n] = b[9] if b[9] > 0 else 132.0
        high, low = b[11] if b[11] > 0 else 1.1, b[12] if b[12] > 0 else 0.9
        assumed = {} if b[9] > 0 else dict(note)
        if low >= high:  # Some files fix the voltage of a generator through its limits.
            high, low = 1.1, 0.9
            assumed |= dict.fromkeys(("v_max_pu", "v_min_pu"), "The file gives no range between the limits, so 0.9 to 1.1 was taken")
        c.append(
            Bus(
                id=f"bus-{n}",
                name=f"Bus {n}",
                v_nom_kv=kv[n],
                v_max_pu=high,
                v_min_pu=low,
                provenance=prov,
                assumed=assumed,
            )
        )
        if b[2] or b[3]:
            c.append(Load(id=f"load-{n}", name=f"Load {n}", bus=f"bus-{n}", p_mw=b[2], q_mvar=b[3], provenance=prov))
        if b[5]:
            c.append(Shunt(id=f"shunt-{n}", name=f"Shunt {n}", bus=f"bus-{n}", q_mvar=b[5], provenance=prov))
    slack = {int(b[0]) for b in buses if b[1] == 3}
    for k, g in enumerate(gens, 1):
        n = int(g[0])
        if len(g) > 7 and g[7] <= 0:
            continue
        if n in slack:
            c.append(
                ExternalGrid(
                    id=f"slack-{n}",
                    name=f"Reference {n}",
                    bus=f"bus-{n}",
                    vm_pu=g[5],
                    import_max_mw=max(g[8], 1.0) if len(g) > 8 else 1e4,
                    export_max_mw=1e4,
                    provenance=prov,
                )
            )
            slack.discard(n)
        else:
            top = max(g[8] if len(g) > 8 else 0.0, g[1], 1.0)
            c.append(
                Generator(
                    id=f"gen-{k}",
                    name=f"Generator {k}",
                    bus=f"bus-{n}",
                    technology="ccgt",
                    p_max_mw=top,
                    p_mw=g[1],
                    condenser=g[1] == 0,
                    ramp_mw_per_h=top,
                    vm_pu=g[5],
                    q_max_mvar=g[3],
                    q_min_mvar=g[4],
                    fuel="natural_gas",
                    inertia_h_s=5.0,
                    provenance=prov,
                    assumed={"technology": "The file does not say; combined cycle was taken"},
                )
            )
    w = 2 * math.pi * frequency_hz
    for k, br in enumerate(branches, 1):
        f, t, r, x, b, rate, ratio = int(br[0]), int(br[1]), br[2], br[3], br[4], br[5], br[8]
        shift = br[9]
        if len(br) > 10 and br[10] <= 0:
            continue
        if shift:
            raise ModelError(f"Branch {k} is a phase shifter, which this model cannot represent")
        limit = rate if rate > 0 else 9999.0
        why = {} if rate > 0 else {"max_i_ka": "The file gives no rating, so loading has no meaning"}
        if ratio in (0, 1) and kv[f] == kv[t]:  # Some programs write a ratio of 1 for a line.
            zb = kv[f] ** 2 / base
            c.append(
                Line(
                    id=f"line-{k}",
                    name=f"Line {f}-{t}",
                    bus_from=f"bus-{f}",
                    bus_to=f"bus-{t}",
                    length_km=1.0,
                    r_ohm_per_km=r * zb,
                    x_ohm_per_km=x * zb,
                    c_nf_per_km=b / zb / w * 1e9,
                    max_i_ka=limit / (math.sqrt(3) * kv[f]),
                    provenance=prov,
                    assumed=why,
                )
            )
        else:
            a = ratio or 1.0
            for n, q in ((f, b * base / 2 / a**2), (t, b * base / 2)) if b else ():  # The charging of the branch stands beside it, half at each end.
                c.append(Shunt(id=f"charging-{k}-{n}", name=f"Charging of branch {k} at {n}", bus=f"bus-{n}", q_mvar=q, provenance=prov))
            hv_first = kv[f] >= kv[t]
            step = 100 * abs((a if hv_first else 1 / a) - 1)
            z = math.hypot(r, x) * (1.0 if hv_first else a**2)
            rr = r * (1.0 if hv_first else a**2)
            sn = limit if rate > 0 else base
            size = {} if rate > 0 else {"sn_mva": "The file gives no rating; the base power was taken"}
            if 100 * z * sn / base > 40:  # Ratings such as 9900 MVA stand for "no limit".
                sn = 0.12 * base / z
                size = {"sn_mva": f"The file's rating of {limit:g} MVA does not fit the impedance. The size that gives 12 % was taken"}
            c.append(
                Transformer(
                    id=f"trafo-{k}",
                    name=f"Transformer {f}-{t}",
                    bus_hv=f"bus-{f if hv_first else t}",
                    bus_lv=f"bus-{t if hv_first else f}",
                    sn_mva=sn,
                    vk_percent=100 * z * sn / base,
                    vkr_percent=100 * rr * sn / base,
                    tap_step_percent=step,
                    tap_pos=(1 if (a if hv_first else 1 / a) > 1 else -1) if step else 0,
                    regulates_lv=False,
                    vector_group="YNyn0",
                    provenance=prov,
                    assumed=size,
                )
            )
    return EnergySystem(name=name, frequency_hz=frequency_hz, base_mva=base, components={x.id: x for x in c})


def to_matpower(system: EnergySystem) -> str:
    """Write the present set points as a MATPOWER case. Parts MATPOWER has no place for are listed in comments."""
    from genii_energy.engines.grid.operating_point import operating_point

    op = operating_point(system)
    buses = [b for b in system.of(Bus) if b.current == "ac"]
    number = {b.id: i for i, b in enumerate(buses, 1)}
    slack = {x.bus for x in system.of(ExternalGrid)}
    if not slack:
        raise ModelError("The model has no external grid to serve as the reference bus")
    machines = [g for g in system.of(Generator) if op.p_mw.get(g.id, 0) > 0 or g.condenser]
    pv = {g.bus for g in machines} - slack
    pd: dict[str, complex] = {b.id: 0j for b in buses}
    bs: dict[str, float] = {b.id: 0.0 for b in buses}
    for i, p in op.p_mw.items():
        comp = system.get(i)
        if comp.kind in ("load", "distribution_network", "electrolyser"):
            pd[comp.bus] += complex(p, op.q_mvar.get(i, 0.0))  # type: ignore[attr-defined]
        elif comp.kind in ("wind_farm", "solar_farm", "storage"):
            pd[comp.bus] -= p  # type: ignore[attr-defined]
        elif comp.kind == "hvdc_link":
            pd[comp.bus_from] -= p  # type: ignore[attr-defined]
            if comp.bus_to:  # type: ignore[attr-defined]
                pd[comp.bus_to] += p  # type: ignore[attr-defined]
    for s in system.of(Shunt):
        bs[s.bus] += s.q_mvar * s.steps
    n = lambda *v: "\t" + "\t".join(f"{x:.9g}" if isinstance(x, float) else str(x) for x in v) + ";"  # noqa: E731
    out = [
        "function mpc = genii_case",
        f"% {system.name}, exported by GENII ENERGY",
        "% Transformer no-load branches are left out; inverters are negative demand",
        "mpc.version = '2';",
        f"mpc.baseMVA = {system.base_mva:g};",
        "mpc.bus = [",
    ]
    out += [
        n(
            number[b.id],
            3 if b.id in slack else 2 if b.id in pv else 1,
            pd[b.id].real,
            pd[b.id].imag,
            0,
            bs[b.id],
            1,
            1.0,
            0.0,
            b.v_nom_kv,
            1,
            b.v_max_pu,
            b.v_min_pu,
        )
        + f" % {b.name}"
        for b in buses
    ]
    out += ["];", "mpc.gen = ["]
    out += [
        n(number[x.bus], 0.0, 0.0, 9999.0, -9999.0, x.vm_pu, system.base_mva, 1, x.import_max_mw, -x.export_max_mw)
        for x in system.of(ExternalGrid)
    ]
    out += [
        n(
            number[g.bus],
            op.p_mw[g.id],
            0.0,
            g.q_max_mvar or 0.5 * g.p_max_mw,
            g.q_min_mvar or -0.3 * g.p_max_mw,
            g.vm_pu,
            g.sn_mva,
            1,
            g.p_max_mw,
            g.p_min_mw,
        )
        for g in machines
    ]
    out += ["];", "mpc.branch = ["]
    for ln in system.of(Line):
        v = system.get(ln.bus_from, Bus).v_nom_kv
        zb = v**2 / system.base_mva
        rate = math.sqrt(3) * v * ln.max_i_ka * ln.circuits
        out.append(
            n(
                number[ln.bus_from],
                number[ln.bus_to],
                ln.r_ohm_per_km * ln.length_km / ln.circuits / zb,
                ln.x_ohm_per_km * ln.length_km / ln.circuits / zb,
                2 * math.pi * system.frequency_hz * ln.c_nf_per_km * 1e-9 * ln.length_km * ln.circuits * zb,
                rate,
                rate,
                rate,
                0,
                0,
                1,
                -360,
                360,
            )
        )
    for t in system.of(Transformer):
        zk, rk = (q / 100 * system.base_mva / t.sn_mva / t.units for q in (t.vk_percent, t.vkr_percent))
        rate = t.sn_mva * t.units
        out.append(
            n(
                number[t.bus_hv],
                number[t.bus_lv],
                rk,
                math.sqrt(zk**2 - rk**2),
                0,
                rate,
                rate,
                rate,
                1 + t.tap_pos * t.tap_step_percent / 100,
                0,
                1,
                -360,
                360,
            )
        )
    return "\n".join([*out, "];", ""])


def to_csv_zip(system: EnergySystem) -> bytes:
    """One CSV file for each kind of component; units are part of the column names."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for comp in system.components.values():
        row = comp.model_dump(mode="json")
        loc = row.pop("location") or {}
        row |= {
            "lon": loc.get("lon"),
            "lat": loc.get("lat"),
            "source": row.pop("provenance")["source"],
            "assumed": "; ".join(row.pop("assumed")),
        }
        groups.setdefault(comp.kind, []).append(
            {k: json.dumps(v) if isinstance(v, dict | list) else v for k, v in row.items()}
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        for kind, rows in groups.items():
            text = io.StringIO()
            writer = csv.DictWriter(text, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
            z.writestr(f"{kind}.csv", text.getvalue())
    return buffer.getvalue()


def to_pandapower(system: EnergySystem) -> str:
    """The network as a pandapower JSON file at the default operating point."""
    import pandapower as pp

    from genii_energy.engines.grid.network import build
    from genii_energy.engines.grid.operating_point import operating_point

    return pp.to_json(build(system, operating_point(system)).net, None)


def to_geojson(system: EnergySystem) -> dict[str, Any]:
    """Everything with a position. Branches run between the positions of their ends."""

    def where(id_: str | None) -> list[float] | None:
        comp = system.components.get(id_ or "")
        if comp is None:
            return None
        if comp.location:
            return [comp.location.lon, comp.location.lat]
        for field in ("substation", "bus"):
            if target := getattr(comp, field, None):
                return where(target)
        return None

    features = []
    for comp in system.components.values():
        ends = next(
            (
                (getattr(comp, a), getattr(comp, b))
                for a, b in (("bus_from", "bus_to"), ("node_from", "node_to"))
                if hasattr(comp, a)
            ),
            None,
        )
        props = {
            "id": comp.id,
            "kind": comp.kind,
            "name": comp.name,
            "status": comp.status,
            "source": comp.provenance.source,
        }
        if ends:
            a, b = where(ends[0]), where(ends[1])
            if b is None and comp.location:
                b = [comp.location.lon, comp.location.lat]
            if a and b and a != b:
                v = getattr(system.components.get(ends[0]), "v_nom_kv", None)
                features.append(
                    {
                        "type": "Feature",
                        "id": comp.id,
                        "properties": {**props, "v_nom_kv": v},
                        "geometry": {"type": "LineString", "coordinates": [a, b]},
                    }
                )
        elif comp.kind not in ("bus", "transformer", "switch", "shunt") and (pos := where(comp.id)):
            features.append(
                {
                    "type": "Feature",
                    "id": comp.id,
                    "properties": props,
                    "geometry": {"type": "Point", "coordinates": pos},
                }
            )
    return {"type": "FeatureCollection", "features": features}
