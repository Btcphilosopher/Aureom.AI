"""From commands to model operations: finds what a name means, sizes what was left open and says so."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from genii_energy import catalogue as cat
from genii_energy.fields import hints_of, unit_of
from genii_energy.model import build as mk
from genii_energy.model.components import (
    KINDS,
    Bus,
    Component,
    Electrolyser,
    ExternalGrid,
    Generator,
    HvdcLink,
    HydrogenNode,
    Line,
    Load,
    Shunt,
    SolarFarm,
    Storage,
    Substation,
    WindFarm,
)
from genii_energy.model.system import EnergySystem, ModelError, ModelOperation
from genii_energy.nlp import commands as c
from genii_energy.nlp.lexicon import BY_KEY, PLACES, Asset, mentions
from genii_energy.nlp.measured import Reader
from genii_energy.studies.core import StudyResult, fmt, get_study, low
from genii_energy.templates import TEMPLATES, Builder, template
from genii_energy.units import SPOKEN, UnitError, compatible, convert, dimension

POINTERS = {"it", "that", "this", "them", "these", "those", "the site", "the project", "the plant", "the facility", "everything"}
SMALL_WORDS = {"the", "a", "an", "of", "at", "our", "my", "this", "that", "new", "in", "on", "to", "and", "mw", "existing", "main", "all", "with"}
DEFAULT_MW = {"wind_farm": 100.0, "solar_farm": 50.0, "storage": 50.0, "electrolyser": 50.0, "load": 20.0, "generator": 100.0, "hvdc_link": 1000.0, "distribution_network": 30.0}
FAULT_MVA = {400.0: (20000.0, 10000.0), 275.0: (12000.0, 7000.0), 220.0: (9000.0, 5000.0), 132.0: (5000.0, 2500.0), 66.0: (2000.0, 1000.0), 33.0: (1000.0, 500.0), 11.0: (250.0, 150.0)}
MVA_SIZES = [5, 10, 16, 20, 25, 30, 40, 50, 60, 75, 90, 120, 150, 180, 240, 300, 360, 460, 600, 750, 1000]
# The field that takes a quantity of each dimension, by kind of component.
FIELDS: dict[str, dict[str, str]] = {
    "storage": {"power": "p_discharge_mw", "energy": "e_mwh", "time": "hours"},
    "wind_farm": {"power": "p_max_mw", "speed": "mean_wind_ms", "count": "turbines"},
    "solar_farm": {"power": "p_ac_mw", "angle": "tilt_deg"},
    "generator": {"power": "p_max_mw", "price of energy": "fuel_price_gbp_per_mwh", "reactive power": "q_max_mvar"},
    "load": {"power": "p_mw", "reactive power": "q_mvar"},
    "electrolyser": {"power": "p_max_mw", "mass flow": "p_max_mw", "kWh/kg": "kwh_per_kg", "pressure": "pressure_bar"},
    "external_grid": {"power": "import_max_mw", "apparent power": "s_sc_max_mva", "price of energy": "price_gbp_per_mwh"},
    "line": {"length": "length_km", "current": "max_i_ka", "count": "circuits", "power": "transfer_limit_mw"},
    "transformer": {"apparent power": "sn_mva", "power": "sn_mva", "count": "units"},
    "bus": {"voltage": "v_nom_kv", "current": "fault_rating_ka"},
    "shunt": {"reactive power": "q_mvar"},
    "hvdc_link": {"power": "p_max_mw", "length": "length_km", "price of energy": "market_price_gbp_per_mwh", "voltage": "v_dc_kv"},
    "hydrogen_node": {"mass flow": "demand_kg_per_h", "pressure": "p_max_bar"},
    "hydrogen_store": {"mass": "capacity_kg", "pressure": "p_max_bar", "mass flow": "max_rate_kg_per_h"},
    "hydrogen_pipeline": {"length": "length_km", "pressure": "p_max_bar"},
    "distribution_network": {"power": "p_peak_mw", "vehicles": "ev_chargers", "customers": "customers", "length": "feeder_length_km", "voltage": "v_primary_kv", "count": "feeders"},
}  # fmt: skip


class Unresolved(ValueError):
    """A name does not lead to one component."""

    def __init__(self, text: str, suggestions: list[str] | None = None):
        super().__init__(text)
        self.suggestions = suggestions or []


@dataclass
class Session:
    """What the conversation knows."""

    system: EnergySystem | None = None
    focus: list[str] = field(default_factory=list)
    """Components by the time of their last mention, the newest last."""
    last_study: c.StudyRequest | None = None
    results: list[StudyResult] = field(default_factory=list)
    readings: Reader | None = None
    """Looks up stored measurements. Without it there are none."""


def suitable_kv(p_mw: float, offshore: bool = False) -> float:
    if offshore:
        return 220.0 if p_mw > 180 else 132.0 if p_mw > 60 else 33.0
    return 11.0 if p_mw <= 8 else 33.0 if p_mw <= 110 else 132.0 if p_mw <= 350 else 400.0


def names(items: list[str], last: str = "and") -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} {last} {items[-1]}" if items else ""


def unit_label(unit: str) -> str:
    """An internal label for what somebody or a language model wrote."""
    text = unit.strip()
    from genii_energy.units import INTERNAL

    if text in INTERNAL or text in ("", "week", "month", "mile"):
        return text
    label = SPOKEN.get(text.lower().lstrip("£")) or SPOKEN.get(text.lower())
    if label is None:
        raise UnitError(f"Unknown unit '{unit}'")
    return label


class Compiler:
    """Applies commands one after another to a draft of the model. The draft becomes real only when all is valid."""

    def __init__(self, session: Session, interpreter: str = "rules"):
        self.session = session
        self.plan = c.Plan(interpreter=interpreter)  # type: ignore[arg-type]
        self.draft = Builder(system=session.system or EnergySystem(), source="user")
        self.focus = [i for i in session.focus if i in self.draft.system.components]

    @property
    def system(self) -> EnergySystem:
        return self.draft.system

    def run(self, commands: list[c.Command]) -> c.Plan:
        for command in commands:
            self.plan.commands.append(command)
            try:
                getattr(self, "do_" + command.do)(command)
            except Unresolved as e:
                self.plan.problems.append(str(e))
                self.plan.questions.append(c.Question(text=str(e), suggestions=e.suggestions))
            except (ModelError, UnitError, ValueError) as e:
                self.plan.problems.append(str(e))
        self.plan.operations = list(self.draft.operations)
        self.plan.focus = self.focus[-12:]
        return self.plan

    # --- Names ---

    def note(self, text: str, component: str | None = None, field_: str | None = None) -> None:
        self.plan.assumptions.append(c.Assumption(text=text, component=component, field=field_))

    def ask(self, text: str, component: str | None = None, field_: str | None = None, *suggestions: str) -> None:
        self.plan.questions.append(c.Question(text=text, component=component, field=field_, suggestions=list(suggestions)))

    def attend(self, id_: str) -> None:
        if id_ in self.focus:
            self.focus.remove(id_)
        self.focus.append(id_)

    def resolve(self, name: str | None, kinds: tuple[str, ...] = ()) -> Component:
        """The component a name means. Raises Unresolved with suggestions when none or several fit."""
        parts = self.system.components
        pool = [x for x in parts.values() if not kinds or x.kind in kinds]
        text = re.sub(r"\s+", " ", (name or "it").strip().strip(".'\"").lower())
        if text in POINTERS or not text:
            for id_ in reversed(self.focus):
                if id_ in parts and (not kinds or parts[id_].kind in kinds):
                    return parts[id_]
            if len(pool) == 1:
                return pool[0]
            raise Unresolved("It is not clear which component is meant. Please name it.", [x.name for x in pool[:4]])
        for x in pool:
            if text in (x.id, x.name.lower()) or re.sub(r"^the ", "", text) == x.name.lower():
                return x
        found = [m for m in mentions(text) if m.asset.key != "grid" or "grid" in text]
        words = set(re.findall(r"[a-z0-9]+", text)) - SMALL_WORDS
        if found:
            asset = found[-1].asset
            fits = [x for x in pool if self.is_a(x, asset)]
            rest = set(re.findall(r"[a-z0-9]+", text[: found[-1].start] + " " + text[found[-1].end :])) - SMALL_WORDS
            special = set(re.findall(r"[a-z0-9]+", found[-1].text.lower())) - set(re.findall(r"[a-z0-9]+", asset.label.lower()))
            if rest:
                close = [x for x in fits if all(self.says(x, w) for w in rest)]
                fits = close or ([] if any(self.says(y, w) for y in pool for w in rest) else fits)
            elif special and len(fits) > 1:
                fits = [x for x in fits if all(self.says(x, w) for w in special)] or fits
            if fits:
                recent = [i for i in reversed(self.focus) if i in {x.id for x in fits}]
                if len(fits) > 1 and recent and not rest:
                    return parts[recent[0]]
                if len(fits) == 1:
                    return fits[0]
                raise Unresolved(f"There are {len(fits)} that fit '{name}': {names([x.name for x in fits[:6]])}. Which one?", [x.name for x in fits[:6]])
        close = [x for x in pool if words and all(self.says(x, w) for w in words)]
        if len(close) > 1:
            buses = [x for x in close if isinstance(x, Substation)]
            close = buses or close
        if len(close) == 1:
            return close[0]
        if close:
            raise Unresolved(f"There are {len(close)} that fit '{name}': {names([x.name for x in close[:6]])}. Which one?", [x.name for x in close[:6]])
        raise Unresolved(f"There is no '{name}' in the model.", [x.name for x in pool[:4]])

    @staticmethod
    def says(x: Component, word: str) -> bool:
        return re.search(rf"\b{re.escape(word)}\b", f"{x.name} {x.id.replace('-', ' ')}".lower()) is not None

    @staticmethod
    def is_a(x: Component, asset: Asset) -> bool:
        if x.kind != asset.kind:
            return False
        if isinstance(x, WindFarm) and asset.key == "offshore_wind":
            return x.offshore
        if isinstance(x, Generator):
            gas = {"ccgt", "ocgt", "gas_engine"}
            return x.condenser == bool(asset.given.get("condenser")) and (x.technology == asset.technology or (asset.key == "ccgt" and x.technology in gas))
        if isinstance(x, Storage) and asset.key != "battery":
            return x.technology == asset.technology
        if isinstance(x, Storage):
            return x.technology not in ("pumped_hydro", "compressed_air", "thermal")
        if isinstance(x, Load) and asset.key not in ("load",):
            return x.sector == asset.given.get("sector") or bool(x.industry and x.industry == asset.given.get("industry"))
        return True

    def bus_of(self, x: Component, kv: float | None = None) -> Bus | None:
        """The busbar where a component is connected; for a substation the one with the voltage asked for, or the highest."""
        if isinstance(x, Bus):
            if kv and x.substation and abs(x.v_nom_kv - kv) > 0.02 * kv:
                return self.bus_of(self.system.get(x.substation), kv) or x
            return x
        if isinstance(x, Substation):
            buses = sorted((b for b in self.system.of(Bus) if b.substation == x.id), key=lambda b: -b.v_nom_kv)
            return next((b for b in buses if kv and abs(b.v_nom_kv - kv) <= 0.02 * kv), buses[0] if buses and not kv else None)
        id_ = getattr(x, "bus", None) or getattr(x, "bus_from", None) or getattr(x, "bus_hv", None)
        return self.system.get(id_, Bus) if id_ else None

    def capacity_at(self, bus: Bus) -> float:
        """Largest exchange of a busbar with the rest of the system, before anything is known about coincidence."""
        out = sum(x.p_max_mw for x in self.system.of(WindFarm, Generator) if x.bus == bus.id) + sum(x.p_ac_mw for x in self.system.of(SolarFarm) if x.bus == bus.id)
        out += sum(x.p_discharge_mw for x in self.system.of(Storage) if x.bus == bus.id)
        use = sum(x.p_mw for x in self.system.of(Load) if x.bus == bus.id) + sum(x.p_max_mw for x in self.system.of(Electrolyser) if x.bus == bus.id)
        use += sum(x.p_charge_mw for x in self.system.of(Storage) if x.bus == bus.id)
        return max(out, use, 1.0)

    # --- Commands ---

    def do_new_model(self, m: c.NewModel) -> None:
        if m.template and m.template not in TEMPLATES:
            raise Unresolved(f"There is no reference system '{m.template}'", list(TEMPLATES))
        self.plan.new_model, self.plan.template = True, m.template
        base = template(m.template) if m.template else EnergySystem(name=m.name or "New model")
        if m.name:
            base = base.model_copy(update={"name": m.name})
        self.plan.model_name = base.name
        self.draft = Builder(system=base, source="user")
        self.focus = []
        if m.template:
            self.plan.done.append(f"Opened the reference system {base.name} with {len(base.components)} components")
            self.note(f"{base.name} is a synthetic reference system. It represents no real network")

    def do_undo(self, _: c.Undo) -> None:
        self.plan.undo = True

    def do_unclear(self, u: c.Unclear) -> None:
        self.plan.questions.append(c.Question(text=u.question))
        self.plan.problems.append(u.question)

    def do_ask(self, a: c.Ask) -> None:
        from genii_energy.nlp.answers import answer

        self.plan.answers.append(answer(a, self))

    def do_study(self, s: c.RunStudy) -> None:
        if s.study == "assessment":
            from genii_energy.agents.core import assessment

            if not self.system.components:
                raise Unresolved("An assessment needs a model, and none is open.", ["Open the demonstration region"])
            self.plan.studies += [c.StudyRequest(study=i, inputs=x, why=why) for i, x, why in assessment(self.system)]
            return
        study = get_study(s.study)
        inputs = dict(s.inputs)
        fields = study.input.model_fields
        for key in list(inputs):
            if key not in fields:
                self.plan.problems.append(f"{study.title} has no input '{key}'")
                del inputs[key]
            elif isinstance(inputs[key], str) and key in REFERENCES and inputs[key] not in self.system.components:
                try:
                    target = self.resolve(inputs[key], REFERENCES[key])
                except Unresolved:
                    if key != "bus" and "bus" not in key:
                        raise
                    target = self.resolve(inputs[key])
                if REFERENCES[key] == ("bus",):
                    target = self.bus_of(target) or target
                inputs[key] = target.id
        if study.needs_model and not self.system.components:
            if self.plan.new_model:
                raise Unresolved(f"{study.title} needs a model with components.", ["Open the demonstration region"])
            self.do_new_model(c.NewModel(template="british_region"))
            self.note(f"{study.title} needs a model and none was open, so the synthetic demonstration region was opened")
        self.plan.studies.append(c.StudyRequest(study=study.id, inputs=inputs, why=s.why))

    def do_add(self, a: c.Add) -> None:
        asset = BY_KEY.get(a.asset)
        if asset is None:
            raise Unresolved(f"'{a.asset}' is not a known asset")
        sizes: dict[str, float] = {}
        for q in a.amounts:
            unit = unit_label(q.unit)
            kind = "count" if not unit else unit if unit in ("kWh/kg",) else dimension(unit)
            if unit == "t/day":
                kind = "mass flow"
            sizes.setdefault(kind, convert(q.value, unit, BASE[kind]) if kind in BASE else q.value)
        given = {**asset.given, **a.values}
        if a.place and a.place.lower() in PLACES:
            lon, lat = PLACES[a.place.lower()]
            given["location"] = {"lon": lon, "lat": lat}
            self.note(f"The position on the map is the approximate centre of {a.place.title()}")
        if a.name:
            given["name"] = a.name
        used = getattr(self, "_add_" + asset.kind)(asset, a, sizes, given)
        for kind in sizes.keys() - set(used):
            q = next((x for x in a.amounts if (dimension(unit_label(x.unit)) if x.unit else "count") == kind), None)
            if q:
                self.plan.unused.append(f"{q.value:g} {q.unit}".strip())

    def _finish(self, op: ModelOperation, text: str, ask: bool = True) -> str:
        id_ = self.draft.add(op)
        self.attend(id_)
        self.plan.done.append(text)
        x = self.system.get(id_)
        for name, reason in x.assumed.items():
            if ask and name in ASKED.get(x.kind, {}):
                self.note(f"{x.name}: {ASKED[x.kind][name][0]} {show(x, name)}. {reason}", id_, name)
        return id_

    def _new_bus(self, kv: float, *, name: str | None = None, substation: str | None = None, place: dict | None = None, assumed: bool = False) -> Bus:
        op = mk.bus(self.system, v_nom_kv=kv, name=name, substation=substation, location=place, id_=None)
        id_ = self.draft.add(op, **({"provenance": {"source": "assumed"}} if assumed else {}))
        return self.system.get(id_, Bus)

    def _site(self, p_mw: float, a: c.Add, given: dict, offshore: bool = False) -> Bus:
        """The busbar for a new asset."""
        if a.at:
            target = self.resolve(a.at)
            bus = self.bus_of(target, a.voltage_kv)
            if isinstance(target, Substation) and not a.voltage_kv:
                want = suitable_kv(p_mw, offshore)
                bus = min((b for b in self.system.of(Bus) if b.substation == target.id), key=lambda b: abs(math.log(b.v_nom_kv / want)), default=None)
            if bus is None:
                raise Unresolved(f"{target.name} has no busbar" + (f" at {a.voltage_kv:g} kV" if a.voltage_kv else ""), [b.name for b in self.system.of(Bus)][:4])
            return bus
        buses = list(self.system.of(Bus))
        if a.voltage_kv:
            fit = [b for b in buses if abs(b.v_nom_kv - a.voltage_kv) <= 0.02 * a.voltage_kv]
            if len(fit) == 1:
                return fit[0]
            if fit:
                self.note(f"Of {len(fit)} busbars at {a.voltage_kv:g} kV, {fit[0].name} was taken")
                self.ask(f"Which {a.voltage_kv:g} kV busbar should it join? I used {fit[0].name}.", None, "bus", *(f"Move it to {b.name}" for b in fit[1:4]))
                return fit[0]
            return self._new_bus(a.voltage_kv, place=given.get("location"))
        if not buses:
            kv = suitable_kv(p_mw, offshore)
            bus = self._new_bus(kv, name=f"Site {kv:g} kV", place=given.get("location"), assumed=True)
            self.note(f"The site has a {kv:g} kV busbar, usual for this size", bus.id, "v_nom_kv")
            return bus
        for id_ in reversed(self.focus):
            bus = self.bus_of(self.system.components[id_]) if id_ in self.system.components else None
            if bus:
                if len(buses) > 1:
                    self.note(f"It joins {bus.name}, where the conversation was last", None, "bus")
                return bus
        if len(buses) == 1:
            return buses[0]
        want = suitable_kv(p_mw)
        ends: dict[str, int] = {}
        for ln in self.system.of(Line):
            for b in (ln.bus_from, ln.bus_to):
                ends[b] = ends.get(b, 0) + ln.circuits
        best = min(buses, key=lambda b: (abs(math.log(b.v_nom_kv / want)), -ends.get(b.id, 0)))
        others = sorted((b for b in buses if b.v_nom_kv == best.v_nom_kv and b is not best), key=lambda b: -ends.get(b.id, 0))
        self.note(f"It joins {best.name}, the best connected busbar of a voltage usual for this size", None, "bus")
        self.ask(f"Where should it connect? I used {best.name}.", None, "bus", *(f"Move it to {b.name}" for b in others[:3]))
        return best

    def _power(self, asset: Asset, sizes: dict[str, float]) -> float:
        if "power" in sizes:
            return sizes["power"]
        # Next to something large, a small default would make no sense.
        p = max(DEFAULT_MW[asset.kind], float(f"{self.total_mw():.2g}") if len(self.system.components) <= 6 else 0.0)
        self.note(f"The size of the {low(asset.label)} was not given. {p:g} MW is assumed", None, "p_mw")
        self.ask(f"How large is the {low(asset.label)}? I assumed {p:g} MW.", None, "p_mw", f"Set the {low(asset.label)} to {2 * p:g} MW")
        return p

    def _add_wind_farm(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        p = self._power(asset, sizes)
        offshore = given.pop("offshore")
        if "count" in sizes and sizes["count"] >= 2:
            given["turbines"] = int(sizes["count"])
        if "speed" in sizes:
            given["mean_wind_ms"] = sizes["speed"]
        bus = self._site(p, a, given, offshore)
        self._finish(mk.wind_farm(self.system, bus=bus.id, p_max_mw=p, offshore=offshore, **given), f"Added {'an offshore' if offshore else 'an onshore'} wind farm of {fmt(p)} MW at {bus.name}")
        return ("power", "count", "speed")

    def _add_solar_farm(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        p = self._power(asset, sizes)
        if "angle" in sizes:
            given["tilt_deg"] = sizes["angle"]
        bus = self._site(p, a, given)
        self._finish(mk.solar_farm(self.system, bus=bus.id, p_ac_mw=p, **given), f"Added a solar farm of {fmt(p)} MW at {bus.name}")
        return ("power", "angle")

    def _add_storage(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        p, e, hours = sizes.get("power"), sizes.get("energy"), sizes.get("time")
        if hours and p and not e:
            e = p * hours
        elif hours and e and not p:
            p = e / hours
        if p is None and e is None:
            p = self._power(asset, sizes)
        guess = p or (e or 0) / cat.STORAGE[asset.technology].typical_hours
        bus = self._site(guess, a, given)
        op = mk.storage(self.system, bus=bus.id, p_mw=p, e_mwh=e, technology=asset.technology, **given)
        v = op.values
        label = asset.label[0].lower() + asset.label[1:]
        id_ = self._finish(op, f"Added a {label} of {fmt(v['p_discharge_mw'])} MW and {fmt(v['e_mwh'])} MWh at {bus.name}")
        if e is None and not hours:
            t = v["e_mwh"] / v["p_discharge_mw"]
            self.ask(f"How long should the {label} run at full power? I assumed {t:g} hours, which is {fmt(v['e_mwh'])} MWh.", id_, "e_mwh", "Assume four hours of storage", f"Set the {label} to {fmt(3 * v['p_discharge_mw'])} MWh")
        return ("power", "energy", "time")

    def _add_generator(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        if given.get("condenser"):
            q = sizes.get("reactive power") or sizes.get("apparent power") or 100.0
            bus = self._site(q, a, given)
            given |= {"q_max_mvar": q, "q_min_mvar": -0.6 * q, "p_min_mw": 0.0}
            self._finish(mk.generator(self.system, bus=bus.id, technology=asset.technology, p_max_mw=q, **given, **({} if given.get("name") else {"name": asset.label})), f"Added a synchronous condenser of {fmt(q)} Mvar at {bus.name}")
            return ("reactive power", "apparent power")
        p = self._power(asset, sizes)
        bus = self._site(p, a, given)
        given.setdefault("name", asset.label)
        self._finish(mk.generator(self.system, bus=bus.id, technology=asset.technology, p_max_mw=p, **given), f"Added a {low(asset.label)} of {fmt(p)} MW at {bus.name}")
        return ("power",)

    def _add_load(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        if "customers" in sizes and "power" not in sizes:
            sizes["power"] = sizes["customers"] * 1.5 / 1000
            self.note(f"{fmt(sizes['customers'])} homes draw 1.5 kW each at the peak, after diversity")
        p = self._power(asset, sizes)
        bus = self._site(p, a, given)
        given.setdefault("name", asset.label)
        self._finish(mk.load(self.system, bus=bus.id, p_mw=p, **given), f"Added {low(asset.label)} of {fmt(p)} MW at {bus.name}")
        return ("power", "customers")

    def _add_electrolyser(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        t = cat.ELECTROLYSERS[asset.technology]
        if "power" not in sizes and "mass flow" in sizes:
            sizes["power"] = round(sizes["mass flow"] * t.system_kwh_per_kg / 1000, 1)
            self.note(f"{fmt(sizes['mass flow'])} kg/h at {t.system_kwh_per_kg:g} kWh/kg needs {fmt(sizes['power'])} MW")
        p = self._power(asset, sizes)
        bus = self._site(p, a, given)
        if asset.key == "electrolyser":
            self.note("PEM is assumed for the electrolyser", None, "technology")
        self._finish(mk.electrolyser(self.system, bus=bus.id, p_max_mw=p, technology=asset.technology, **given), f"Added {'an' if asset.technology == 'alkaline' else 'a'} {t.label} electrolyser of {fmt(p)} MW at {bus.name}")
        return ("power", "mass flow")

    def _add_substation(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        kv = a.voltage_kv or sizes.get("voltage") or 132.0
        name = given.pop("name", None) or f"{kv:g} kV substation"
        id_ = self.draft.raw("substation", mk.slug(name), name, **given)
        self.attend(id_)
        bus = self._new_bus(kv, name=f"{self.system.get(id_).name} busbar", substation=id_, place=given.get("location"))
        self.attend(bus.id)
        self.plan.done.append(f"Added the {self.system.get(id_).name}")
        return ("voltage",)

    def _add_bus(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        bus = self._new_bus(a.voltage_kv or sizes.get("voltage") or 132.0, name=given.get("name"), place=given.get("location"))
        self.attend(bus.id)
        self.plan.done.append(f"Added {bus.name}")
        return ("voltage",)

    def _add_external_grid(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        if not any(self.system.of(Bus)) or (not a.at and not self.focus and len(list(self.system.of(Bus))) != 1):
            kv = a.voltage_kv or sizes.get("voltage") or 400.0
            bus = self._new_bus(kv, name=f"Grid connection {kv:g} kV", place=given.get("location"))
        else:
            bus = self._site(sizes.get("power", 0) or 1, a, given)
        self._grid(bus, sizes.get("power"), sizes.get("apparent power"))
        return ("power", "voltage", "apparent power")

    def _grid(self, bus: Bus, limit: float | None = None, fault_mva: float | None = None, name: str = "Grid connection") -> str:
        level = FAULT_MVA[min(FAULT_MVA, key=lambda v: abs(v - bus.v_nom_kv))]
        size = limit or max(10.0, 1.2 * self.total_mw())
        size = float(f"{size:.2g}") if not limit else size
        values = {"bus": bus.id, "import_max_mw": size, "export_max_mw": size, "s_sc_max_mva": fault_mva or level[0], "s_sc_min_mva": 0.5 * (fault_mva or level[0]) if fault_mva else level[1]}
        why = {}
        if not limit:
            why["import_max_mw"] = "1.2 times the capacity on site"
        if not fault_mva:
            why["s_sc_max_mva"] = f"Middle of the usual range at {bus.v_nom_kv:g} kV"
        id_ = self.draft.raw("external_grid", "grid", name, assumed=why, at=(bus.location.lon, bus.location.lat) if bus.location else None, **values)
        self.attend(id_)
        self.plan.done.append(f"Connected {bus.name} to the grid with a capacity of {fmt(size)} MW")
        if why:
            self.note(f"{name}: capacity {fmt(size)} MW, fault level {fmt(values['s_sc_max_mva'])} MVA", id_, "s_sc_max_mva")
            self.ask(f"What are the connection capacity and the fault level at {bus.name}? The network operator states them. I assumed {fmt(size)} MW and {fmt(values['s_sc_max_mva'])} MVA.", id_, "s_sc_max_mva", f"Set the grid connection to {fmt(size)} MW", f"Set the fault level of the grid connection to {fmt(values['s_sc_max_mva'])} MVA")
        return id_

    def total_mw(self) -> float:
        out = sum(x.p_max_mw for x in self.system.of(WindFarm, Generator)) + sum(x.p_ac_mw for x in self.system.of(SolarFarm)) + sum(x.p_discharge_mw for x in self.system.of(Storage))
        use = sum(x.p_mw for x in self.system.of(Load)) + sum(x.p_max_mw for x in self.system.of(Electrolyser)) + sum(x.p_charge_mw for x in self.system.of(Storage))
        return max(out, use, 1.0)

    def _add_hvdc_link(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        p = self._power(asset, sizes)
        bus = self._site(p, a, given)
        values = {"bus_from": bus.id, "p_max_mw": p, "market": given.pop("market", "neighbouring market"), **({"length_km": sizes["length"]} if "length" in sizes else {}), **{k: v for k, v in given.items() if k != "name"}}
        op = ModelOperation(op="add", kind="hvdc_link", id=self.system.free_id("interconnector"), values={"name": given.get("name") or "Interconnector", **values})
        self._finish(op, f"Added an interconnector of {fmt(p)} MW at {bus.name}")
        return ("power", "length")

    def _add_shunt(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        q = sizes.get("reactive power")
        if q is None:
            q = 50.0
            self.note(f"The size of the {low(asset.label)} was not given. 50 Mvar is assumed")
        bus = self._site(q, a, given)
        op = ModelOperation(op="add", kind="shunt", id=self.system.free_id(mk.slug(asset.label)), values={"name": given.get("name") or asset.label, "bus": bus.id, "q_mvar": -q if asset.key == "reactor" else q})
        self._finish(op, f"Added a {low(asset.label)} of {fmt(q)} Mvar at {bus.name}")
        return ("reactive power",)

    def _add_distribution_network(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        p = self._power(asset, sizes)
        bus = self._site(p, a, given)
        values = {"bus": bus.id, "p_peak_mw": p, **{f: int(sizes[k]) for k, f in (("vehicles", "ev_chargers"), ("customers", "customers")) if k in sizes}, **{k: v for k, v in given.items() if k != "name"}}
        op = ModelOperation(op="add", kind="distribution_network", id=self.system.free_id("distribution-network"), values={"name": given.get("name") or asset.label, **values})
        self._finish(op, f"Added a distribution network with a peak of {fmt(p)} MW at {bus.name}")
        return ("power", "vehicles", "customers")

    def _add_transformer(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        one, two = self._ends(a, given)
        hv, lv = (one, two) if one.v_nom_kv > two.v_nom_kv else (two, one)
        if hv.v_nom_kv == lv.v_nom_kv:
            raise ValueError("A transformer joins two voltages, but both busbars have the same")
        self._transformer(hv, lv, sizes.get("apparent power") or max(self.capacity_at(lv), 10.0), exact="apparent power" in sizes)
        return ("apparent power", "voltage")

    def _ends(self, a: c.Add, given: dict) -> tuple[Bus, Bus]:
        first, second = given.pop("from", None) or a.at, given.pop("to", None)
        if not first or not second:
            raise Unresolved("Between which two busbars or substations?", [b.name for b in self.system.of(Bus)][:4])
        one = self.bus_of(self.resolve(first), a.voltage_kv)
        two = self.bus_of(self.resolve(second), a.voltage_kv or (one.v_nom_kv if one and self.resolve(second).kind == "substation" else None))
        if one is None or two is None:
            raise Unresolved(f"No busbar of that voltage at {first if one is None else second}")
        return one, two

    def _add_line(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        one, two = self._ends(a, given)
        if abs(one.v_nom_kv - two.v_nom_kv) > 0.02 * one.v_nom_kv:
            raise ValueError(f"A line cannot join {one.v_nom_kv:g} kV and {two.v_nom_kv:g} kV. Use a transformer")
        cable = "cable" in given or given.pop("construction", "") == "cable"
        given.pop("cable", None)
        self._line(one, two, sizes.get("length"), sizes.get("power") or 0.0, cable, int(sizes.get("count", 0)) or None, given.get("name"))
        return ("length", "count", "voltage", "power")

    def _line(self, one: Bus, two: Bus, km: float | None, mw: float, cable: bool, circuits: int | None = None, name: str | None = None) -> str:
        assumed = {}
        if km is None:
            km = distance_km(one, two) or (60.0 if cable and one.v_nom_kv > 60 else 5.0)
            why = "1.2 times the straight distance between the two positions" if distance_km(one, two) else "The length was not given"
            assumed["length_km"] = why
        construction = "cable" if cable else "overhead"
        ka = mw / 0.95 / 3**0.5 / one.v_nom_kv
        t = cat.line_type_for(one.v_nom_kv, construction, ka)
        n = circuits or max(1, math.ceil(1.05 * ka / t.max_i_ka))
        op = mk.line(self.system, bus_from=one.id, bus_to=two.id, length_km=round(km, 2), v_nom_kv=one.v_nom_kv, min_ka=ka, construction=construction, circuits=n, name=name or f"{one.name}–{two.name}", assumed=assumed)
        text = f"Added a {one.v_nom_kv:g} kV {'cable' if cable else 'line'} of {fmt(km)} km from {one.name} to {two.name}" + (f" with {n} circuits" if n > 1 else "")
        id_ = self._finish(op, text)
        self._compensate(id_)
        if assumed:
            self.ask(f"How long is the {'cable' if cable else 'line'} from {one.name} to {two.name}? I assumed {fmt(km)} km.", id_, "length_km", f"Set the length of {self.system.get(id_).name} to {fmt(2 * km)} km")
        return id_

    def _compensate(self, line_id: str) -> None:
        """A long high-voltage cable makes more reactive power than its network can take: reactors at both ends absorb it."""
        x = self.system.get(line_id, Line)
        one, two = self.system.get(x.bus_from, Bus), self.system.get(x.bus_to, Bus)
        charging = 2 * math.pi * 50 * x.c_nf_per_km * 1e-9 * x.length_km * x.circuits * (one.v_nom_kv * 1e3) ** 2 / 1e6
        old = [s for s in self.system.of(Shunt) if s.name.startswith("Cable reactor") and s.bus in (one.id, two.id)]
        if one.v_nom_kv < 100 or charging < 40:
            return
        each = -float(max(5, round(0.45 * charging / 5) * 5))
        why = {"q_mvar": f"45 % at each end of the {fmt(charging)} Mvar that {x.name} produces"}
        if old:
            for s in old:
                self.draft.add(ModelOperation(op="update", id=s.id, values={"q_mvar": each, "assumed": why}))
            return
        for b in (one, two):
            name = f"Cable reactor {b.name}"
            self.draft.raw("shunt", self.system.free_id(mk.slug(name)), name, bus=b.id, q_mvar=each, assumed=why)
        self.plan.done.append(f"Added a reactor of {fmt(-each)} Mvar at each end of the cable")
        self.note(f"{x.name} produces {fmt(charging)} Mvar, so reactors absorb 90 % of it", line_id, "q_mvar")

    def _transformer(self, hv: Bus, lv: Bus, mw: float, exact: bool = False) -> str:
        mva = mw if exact else mw / 0.95
        units = 1 if exact or mva <= 40 else 2
        share = mva / units * (1.0 if units == 1 else 1.1)
        size = float(mw) if exact else float(next((x for x in MVA_SIZES if x >= share), MVA_SIZES[-1]))
        if not exact and size * units < mva:
            units = math.ceil(1.1 * mva / size)
        why = {} if exact else {"sn_mva": f"Sized for {fmt(mw)} MW at a power factor of 0.95", "units": "Two units from 40 MVA, so that one can fail"}
        op = mk.transformer(self.system, bus_hv=hv.id, bus_lv=lv.id, hv_kv=hv.v_nom_kv, lv_kv=lv.v_nom_kv, sn_mva=size, units=units, assumed=why)
        return self._finish(op, f"Added {'a transformer' if units == 1 else f'{units} transformers'} {hv.v_nom_kv:g}/{lv.v_nom_kv:g} kV of {fmt(size)} MVA{' each' if units > 1 else ''}")

    def _add_hydrogen_node(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        name = given.pop("name", None) or asset.label
        id_ = self.draft.raw("hydrogen_node", mk.slug(name), name, demand_kg_per_h=sizes.get("mass flow", 0.0), **given)
        self.attend(id_)
        self.plan.done.append(f"Added {name} with {fmt(sizes.get('mass flow', 0.0))} kg/h")
        return ("mass flow",)

    def _node(self) -> str:
        """The hydrogen node next to what was mentioned last; made when there is none."""
        for id_ in reversed(self.focus):
            x = self.system.components.get(id_)
            if isinstance(x, HydrogenNode):
                return x.id
            if isinstance(x, Electrolyser) and x.node:
                return x.node
        nodes = list(self.system.of(HydrogenNode))
        if nodes:
            return nodes[0].id
        id_ = self.draft.raw("hydrogen_node", "hydrogen-site", "Hydrogen site", demand_kg_per_h=0.0)
        for e in self.system.of(Electrolyser):
            if not e.node:
                self.draft.add(ModelOperation(op="update", id=e.id, values={"node": id_}))
        return id_

    def _add_hydrogen_store(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        kg = sizes.get("mass")
        if kg is None:
            kg = 10000.0
            self.note("The size of the hydrogen store was not given. 10 t is assumed", None, "capacity_kg")
            self.ask("How much hydrogen should the store hold? I assumed 10 t.", None, "capacity_kg", "Set the hydrogen store to 50 t")
        node = self.resolve(a.at, ("hydrogen_node",)).id if a.at else self._node()
        kind = given.pop("technology", None) or ("salt_cavern" if kg >= 200000 else "tank")
        name = given.pop("name", None) or asset.label
        id_ = self.draft.raw("hydrogen_store", mk.slug(name), name, node=node, capacity_kg=kg, technology=kind, **given)
        self.attend(id_)
        self.plan.done.append(f"Added a hydrogen store of {fmt(kg / 1000)} t ({kind.replace('_', ' ')})")
        return ("mass",)

    def _add_hydrogen_pipeline(self, asset: Asset, a: c.Add, sizes: dict, given: dict) -> tuple:
        first, second = given.pop("from", None) or a.at, given.pop("to", None)
        nodes = [x.id for x in self.system.of(HydrogenNode)]
        one = self.resolve(first, ("hydrogen_node",)).id if first else self._node()
        two = self.resolve(second, ("hydrogen_node",)).id if second else next((n for n in nodes if n != one), None)
        if two is None:
            two = self.draft.raw("hydrogen_node", "hydrogen-user", "Hydrogen user", demand_kg_per_h=sizes.get("mass flow", 0.0))
            self.note("The pipeline ends at a new hydrogen user, because the model had no second node")
        km = sizes.get("length")
        assumed = {}
        if km is None:
            km, assumed = 50.0, {"length_km": "The length was not given"}
            self.note("The length of the pipeline was not given. 50 km is assumed", None, "length_km")
        flow = max((n.demand_kg_per_h for n in self.system.of(HydrogenNode)), default=0.0) or 1000.0
        mm = given.pop("diameter_mm", None) or max(100.0, mk.pipeline_diameter_mm(1.3 * flow / 3600))
        assumed["diameter_mm"] = f"Sized for {fmt(1.3 * flow)} kg/h at 12 m/s"
        id_ = self.draft.raw("hydrogen_pipeline", "hydrogen-pipeline", given.pop("name", None) or "Hydrogen pipeline", node_from=one, node_to=two, length_km=km, diameter_mm=mm, assumed=assumed)
        self.attend(id_)
        self.plan.done.append(f"Added a hydrogen pipeline of {fmt(km)} km and {fmt(mm)} mm")
        return ("length", "mass flow")

    # --- Connections ---

    def do_connect(self, k: c.Connect) -> None:
        x = self.resolve(k.what)
        src = self.bus_of(x)
        if src is None:
            raise Unresolved(f"{x.name} has no electrical busbar")
        mw = self.capacity_at(src)
        offshore = any(w.offshore for w in self.system.of(WindFarm) if w.bus == src.id)
        grid = next(iter(self.system.of(ExternalGrid)), None)
        to = (k.to or "").strip().lower()
        wants_grid = to in ("grid", "the grid") or any(m.asset.key == "grid" for m in mentions(to))
        target: Bus | None = None
        if wants_grid and grid and not k.voltage_kv:
            target = self.system.get(grid.bus, Bus)
            if target.id == src.id:
                self.plan.done.append(f"{x.name} is already connected to the grid at {src.name}")
                return
        elif k.to and not wants_grid and not k.new_substation:
            y = self.resolve(k.to)
            target = self.bus_of(y, k.voltage_kv)
            if target is None and isinstance(y, Substation):
                target = self._new_bus(k.voltage_kv or src.v_nom_kv, name=f"{y.name} {k.voltage_kv or src.v_nom_kv:g} kV", substation=y.id)
        if target is None:
            kv = k.voltage_kv or (suitable_kv(mw) if not wants_grid else 400.0 if mw >= 150 else 132.0 if mw >= 20 else src.v_nom_kv)
            if not k.voltage_kv:
                self.note(f"The connection voltage was not given. {kv:g} kV is usual for {fmt(mw)} MW", None, "v_nom_kv")
            if abs(kv - src.v_nom_kv) <= 0.02 * kv and k.length_km is None and not offshore:
                target = src
            else:
                label = f"{kv:g} kV grid substation" if wants_grid else f"{kv:g} kV substation"
                sub = self.draft.raw("substation", mk.slug(label), label)
                target = self._new_bus(kv, name=f"{self.system.get(sub).name} busbar", substation=sub)
                self.plan.done.append(f"Added a {label}")
        if target.id != src.id:
            self._link(src, target, mw, k, offshore)
        if not grid and (wants_grid or k.new_substation or not k.to):
            self._grid(target)
            if not wants_grid:
                self.note(f"The substation is part of the wider grid, so {target.name} has a grid connection")
        self.attend(x.id)

    def _link(self, src: Bus, target: Bus, mw: float, k: c.Connect, offshore: bool) -> None:
        cable = bool(k.cable) or offshore
        if abs(src.v_nom_kv - target.v_nom_kv) <= 0.02 * src.v_nom_kv:
            self._line(src, target, k.length_km, mw, cable, k.circuits)
            return
        hv, lv = (src, target) if src.v_nom_kv > target.v_nom_kv else (target, src)
        if offshore:  # The export cable lands at the voltage of the platform.
            landing = self._new_bus(src.v_nom_kv, name=f"Onshore landing {src.v_nom_kv:g} kV", substation=target.substation)
            self._line(src, landing, k.length_km, mw, True, k.circuits)
            hv, lv = (landing, target) if landing.v_nom_kv > target.v_nom_kv else (target, landing)
        elif k.length_km is not None:
            near = self._new_bus(target.v_nom_kv, name=f"Site {target.v_nom_kv:g} kV")
            self._line(near, target, k.length_km, mw, cable, k.circuits)
            hv, lv = (near, src) if near.v_nom_kv > src.v_nom_kv else (src, near)
        else:
            self.note(f"{src.name} stands next to {target.name}, so no line lies between them", None, "length_km")
            self.ask(f"How far is the site from the {self.system.get(target.substation).name if target.substation else target.name}? I assumed it stands next to it.", None, "length_km", "The connection is 10 km long")
        self._transformer(hv, lv, mw)

    # --- Changes ---

    def do_change(self, k: c.Change) -> None:
        kinds: tuple[str, ...] = ()
        unit = unit_label(k.amount.unit) if k.amount else ""
        dim = dimension(unit) if unit else "count"
        if unit == "t/day":
            dim = "mass flow"
        if k.target.strip().lower() in POINTERS and k.mode == "set" and k.amount and not k.field:
            kinds = tuple(kind for kind, takes in FIELDS.items() if dim in takes)
            if dim == "time":
                kinds = ("storage",)
        x = self.resolve(k.target, kinds) if kinds else self.resolve(k.target)
        if isinstance(x, Substation) and not k.field:
            x = self.bus_of(x) or x
        # "Double it" and "20 % more" mean the size of the thing.
        relative = k.amount is not None and not k.field and (k.mode == "times" or unit == "%")
        name = (self._field(x, None, "power", True) if relative else None) or self._field(x, k.field, dim, bool(k.amount))
        if name is None:
            wanted = f"'{k.field}'" if k.field else f"a value in {unit or 'that unit'}"
            raise Unresolved(f"{x.name} has no field for {wanted}", [f"{f.title}" for f in type(x).model_fields.values() if unit_of(f)][:5])
        if name == "hours" and isinstance(x, Storage):
            assert k.amount
            hours = convert(k.amount.value, unit, "h") if unit else k.amount.value
            energy = hours * x.p_discharge_mw
            self._set(x, {"e_mwh": energy}, f"{x.name}: {fmt(hours)} hours at {fmt(x.p_discharge_mw)} MW gives {fmt(energy)} MWh (was {fmt(x.e_mwh)} MWh)")
            return
        info = type(x).model_fields[name]
        old = getattr(x, name)
        if k.text is not None and not k.amount:
            if name in x.references() and k.text in self.system.components:
                self._set(x, {name: k.text}, f"{x.name} now connects to {self.system.components[k.text].name}")
            else:
                self._set(x, {name: k.text}, f"{x.name}: {low(info.title or name.replace('_', ' '))} {show(x, name).replace('_', ' ')} → {k.text.replace('_', ' ')}")
            return
        assert k.amount
        target_unit = unit_of(info) or ""
        value = k.amount.value
        if k.mode == "times":
            new = float(old) * value
        elif k.mode == "by" and unit == "%" and target_unit != "%":
            new = float(old) * (1 + value / 100)
        else:
            if unit == "t/day" and name == "p_max_mw" and isinstance(x, Electrolyser):
                value = value * 1000 / 24 * x.kwh_per_kg / 1000
            elif dim == "mass flow" and name == "p_max_mw" and isinstance(x, Electrolyser):
                value = convert(value, unit, "kg/h") * x.kwh_per_kg / 1000
            elif unit == "%" and not target_unit:
                value = value / 100
            elif unit and target_unit:
                value = value if {unit, target_unit} == {"MW", "MVA"} else convert(value, unit, target_unit)
            new = float(old or 0) + value if k.mode == "by" else value
        if info.annotation is int:
            new = round(new)
        new = round(new, 6)
        self._resize(x, name, new, f"{x.name}: {low(info.title or name)} {fmt(old) if old is not None else 'not set'} → {fmt(new)} {target_unit}".rstrip())

    def _field(self, x: Component, words: str | None, dim: str, number: bool) -> str | None:
        fields = type(x).model_fields
        if words:
            key = words.strip().lower().replace(" ", "_")
            if key in fields:
                return key
            tokens = set(re.findall(r"[a-z]+", words.lower())) - SMALL_WORDS
            best, score = None, 0.0
            for f, info in fields.items():
                if f in ("id", "kind", "assumed", "provenance", "protection", "location"):
                    continue
                own = set(re.findall(r"[a-z]+", f"{info.title or ''} {f.replace('_', ' ')} {' '.join(hints_of(info))}".lower()))
                hit = len(tokens & own) / max(len(tokens), 1)
                if number and (u := unit_of(info)) and dim != "count" and dimension(u) != dim and dim != "percent" and {dim, dimension(u)} != {"power", "apparent power"}:
                    hit *= 0.2
                if hit > score:
                    best, score = f, hit
            if best and score >= 0.5:
                return best
        takes = FIELDS.get(x.kind, {})
        if dim in takes:
            return takes[dim]
        if dim in ("percent", "count"):  # "Increase it by 20 %" means its size.
            return next((f for f, i in fields.items() if isinstance(i.json_schema_extra, dict) and i.json_schema_extra.get("primary")), None)
        return None

    def _set(self, x: Component, values: dict[str, Any], text: str) -> None:
        self.draft.add(ModelOperation(op="update", id=x.id, values=values), provenance=x.provenance.model_dump())
        self.attend(x.id)
        self.plan.done.append(text)

    def _resize(self, x: Component, name: str, value: Any, text: str) -> None:
        """Set a field. What was assumed from it is worked out again; what somebody gave stays."""
        values: dict[str, Any] = {name: value}
        makers = {"storage": mk.storage, "wind_farm": mk.wind_farm, "solar_farm": mk.solar_farm, "generator": mk.generator, "electrolyser": mk.electrolyser}
        if x.kind in makers and name in {"p_discharge_mw", "p_max_mw", "p_ac_mw"}:
            keep = {f: v for f, v in x.model_dump(exclude={"id", "kind", "name", "assumed", "provenance", "status", "location", "tags", "notes", "protection"}).items() if f not in x.assumed and v is not None}
            keep[name] = value
            if x.kind == "wind_farm":
                keep.pop("turbines", None)
            if isinstance(x, SolarFarm) and "p_dc_mw" in keep:
                keep["p_dc_mw"] = round(value * x.p_dc_mw / x.p_ac_mw, 3)
            if isinstance(x, Generator):
                keep = {f: v for f, v in keep.items() if f not in ("p_min_mw", "q_min_mvar", "q_max_mvar", "ramp_mw_per_h", "start_cost_gbp")}
            if isinstance(x, Storage):
                keep = {f: v for f, v in keep.items() if f not in ("p_charge_mw", "auxiliary_mw")}
                keep["p_mw"] = keep.pop("p_discharge_mw")
                if "e_mwh" in x.assumed:
                    keep["e_mwh"] = x.e_mwh / x.p_discharge_mw * value
            op = makers[x.kind](**keep)  # type: ignore[operator]
            fresh = {f: v for f, v in op.values.items() if f in type(x).model_fields and f not in ("id", "name", "kind", "assumed", "bus") and getattr(x, f, None) != v}
            values |= fresh
            values["assumed"] = {**{f: r for f, r in x.assumed.items() if f != name}, **{f: r for f, r in op.values["assumed"].items() if f in x.assumed}}
        if isinstance(x, ExternalGrid) and name == "import_max_mw" and x.export_max_mw == x.import_max_mw:
            values["export_max_mw"] = value
        if isinstance(x, ExternalGrid) and name == "s_sc_max_mva":
            values["s_sc_min_mva"] = min(x.s_sc_min_mva, 0.6 * value) if value < x.s_sc_min_mva else x.s_sc_min_mva
        self._set(x, values, text)
        y = self.system.get(x.id)
        if isinstance(y, Line) and name in ("length_km", "circuits") and y.construction == "cable":
            self._compensate(y.id)
        if isinstance(y, Storage) and name == "p_discharge_mw":
            self.note(f"{y.name}: the energy {'follows, because it was assumed' if 'e_mwh' in x.assumed else 'stays'} {fmt(y.e_mwh)} MWh, which is {fmt(y.e_mwh / y.p_discharge_mw)} hours", y.id, "e_mwh")

    def do_remove(self, k: c.Remove) -> None:
        x = self.resolve(k.target)
        before = set(self.system.components)
        self.draft.add_plain(ModelOperation(op="remove", id=x.id, cascade=True))
        also = [i for i in before - set(self.system.components) if i != x.id]
        self.focus = [i for i in self.focus if i in self.system.components]
        self.plan.done.append(f"Removed {x.name}" + (f" and {len(also)} components connected to it" if also else ""))

    def do_rename(self, k: c.Rename) -> None:
        x = self.resolve(k.target)
        self._set(x, {"name": k.name.strip().strip("'\"")}, f"Renamed {x.name} to {k.name}")

    def do_switch(self, k: c.Switch) -> None:
        x = self.resolve(k.target)
        self._set(x, {"status": "in_service" if k.on else "out_of_service"}, f"{x.name} is {'back in service' if k.on else 'out of service'}")

    def do_move(self, k: c.Move) -> None:
        x = self.resolve(k.target)
        if "bus" not in type(x).model_fields:
            raise ValueError(f"{x.name} does not stand on a busbar")
        bus = self.bus_of(self.resolve(k.to, ("bus", "substation")))
        if bus is None:
            raise Unresolved(f"{k.to} has no busbar")
        self._set(x, {"bus": bus.id}, f"{x.name} now connects to {bus.name}")


BASE = {"power": "MW", "energy": "MWh", "time": "h", "voltage": "kV", "length": "km", "mass": "kg", "mass flow": "kg/h", "apparent power": "MVA", "reactive power": "Mvar", "speed": "m/s", "angle": "deg", "current": "kA", "pressure": "bar", "price of energy": "GBP/MWh", "vehicles": "vehicle", "customers": "customer"}
REFERENCES: dict[str, tuple[str, ...]] = {
    "farm": ("wind_farm", "solar_farm"), "battery": ("storage",), "unit": ("generator", "external_grid", "hvdc_link", "wind_farm"), "network": ("distribution_network",),
    "bus": ("bus",), "fault_bus": ("bus",), "source": ("bus",), "sink": ("bus",), "trip": ("line", "transformer", "generator"),
    "element": ("line", "transformer", "generator", "wind_farm", "hvdc_link", "storage"),
}  # fmt: skip
# Assumed fields worth a sentence, by kind: how to say it.
ASKED: dict[str, dict[str, tuple[str]]] = {
    "wind_farm": {"mean_wind_ms": ("mean wind speed",), "turbine": ("turbine",)},
    "solar_farm": {"tilt_deg": ("tilt",), "p_dc_mw": ("DC capacity",)},
    "storage": {"e_mwh": ("energy",), "p_discharge_mw": ("power",)},
    "electrolyser": {"kwh_per_kg": ("electricity use",)},
    "generator": {"efficiency": ("efficiency",)},
    "line": {"length_km": ("length",), "line_type": ("conductor",)},
    "transformer": {"sn_mva": ("rating",)},
    "load": {"power_factor": ("power factor",)},
}  # fmt: skip


def show(x: Component, name: str) -> str:
    value = getattr(x, name)
    unit = unit_of(type(x).model_fields[name]) or ""
    if name == "line_type":
        return cat.LINE_TYPES[value].label if value in cat.LINE_TYPES else str(value)
    if name == "turbine":
        return cat.TURBINES[value].label
    return f"{fmt(value)} {unit}".strip() if isinstance(value, int | float) else str(value)


def distance_km(a: Bus, b: Bus) -> float | None:
    if not a.location or not b.location:
        return None
    x = math.radians(b.location.lon - a.location.lon) * math.cos(math.radians((a.location.lat + b.location.lat) / 2))
    y = math.radians(b.location.lat - a.location.lat)
    return round(1.2 * 6371 * math.hypot(x, y), 1) or None


assert set(FIELDS) <= set(KINDS) and all(k in KINDS for k in ASKED) and HvdcLink and compatible
