"""Ready-made systems. All of them are invented: names, places and ratings stand for no real network."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from genii_energy.model import build as mk
from genii_energy.model.system import EnergySystem, ModelOperation

SYNTHETIC = "Synthetic system. It represents no real network, plant or company"


class Builder:
    """Collects operations and applies them one by one, so that each new component can refer to earlier ones."""

    def __init__(self, name: str = "", description: str = "", system: EnergySystem | None = None, source: str = "synthetic"):
        self.system = system or EnergySystem(name=name or "Untitled system", description=description, synthetic=source == "synthetic")
        self.operations: list[ModelOperation] = []
        self.source = source

    def add(self, op: ModelOperation, **values: Any) -> str:
        place = values.pop("at", None)
        extra = {k: v for k, v in values.items() if v is not None}
        if place:
            extra["location"] = {"lon": place[0], "lat": place[1]}
        extra.setdefault("provenance", {"source": self.source})
        op = op.model_copy(update={"values": {**op.values, **extra}})
        self.system = self.system.apply([op])
        self.operations.append(op)
        return op.id or ""

    def add_plain(self, op: ModelOperation) -> None:
        """Apply an operation as it is, for removals."""
        self.system = self.system.apply([op])
        self.operations.append(op)

    def raw(self, kind: str, id_: str, name: str, **values: Any) -> str:
        id_ = self.system.free_id(id_)
        return self.add(ModelOperation(op="add", kind=kind, id=id_, values={"name": name}), **values)

    def corridor(self, id_: str, name: str, a: str, z: str, km: float, n: int, kv: float = 400) -> None:
        """A 400 kV route with a secure transfer limit: one circuit may fail, and the angle between the ends stays below 30 degrees."""
        op = mk.line(self.system, bus_from=a, bus_to=z, length_km=km, v_nom_kv=kv, circuits=n, id_=id_, name=name)
        thermal = 3**0.5 * kv * op.values["max_i_ka"] * (n - 1)
        angle = kv**2 / (op.values["x_ohm_per_km"] * km / n) * 0.5
        self.add(op, transfer_limit_mw=round(min(thermal, angle), -1))

    def compensator(self, id_: str, name: str, bus: str, mvar: float, at: tuple[float, float]) -> None:
        self.add(mk.generator(self.system, bus=bus, technology="ocgt", p_max_mw=mvar, id_=id_, name=name, condenser=True, q_min_mvar=-0.8 * mvar, q_max_mvar=mvar, vm_pu=1.01), at=at)


def british_region() -> EnergySystem:
    """The demonstration: five substations, 1,000 MW of peak demand, every kind of plant and a hydrogen chain."""
    b = Builder("Demonstration region", f"{SYNTHETIC}. A region of British character with 1,000 MW of peak demand")
    places = {"northmoor": ("Northmoor", (-1.95, 55.02)), "eastharbour": ("Eastharbour", (-0.55, 54.35)), "midvale": ("Midvale", (-1.55, 53.95)), "southfield": ("Southfield", (-0.95, 53.35)), "westbridge": ("Westbridge", (-2.45, 53.75))}
    s = b.system
    for key, (name, at) in places.items():
        b.raw("substation", key, f"{name} substation", at=at, region="Demonstration region")
        for kv in (275, 132):
            b.add(mk.bus(b.system, v_nom_kv=kv, id_=f"{key}-{kv}", substation=key, name=f"{name} {kv} kV", fault_rating_ka=40 if kv == 275 else 31.5), at=(at[0], at[1] + (0.02 if kv == 275 else -0.02)))
        b.add(mk.transformer(b.system, bus_hv=f"{key}-275", bus_lv=f"{key}-132", hv_kv=275, lv_kv=132, id_=f"tr-{key}", name=f"{name} transformers", sn_mva=180, units=3 if key in ("midvale", "southfield") else 2, v_target_pu=1.01), at=at)

    def line(id_: str, a: str, z: str, kv: int, km: float, circuits: int, **kw: Any) -> None:
        b.add(mk.line(b.system, bus_from=f"{a}-{kv}", bus_to=f"{z}-{kv}", length_km=km, v_nom_kv=kv, circuits=circuits, id_=id_, name=f"{places[a][0]}–{places[z][0]} {kv} kV", **kw))

    line("l1", "northmoor", "midvale", 275, 122, 2)
    line("l2", "northmoor", "eastharbour", 275, 118, 1)
    line("l3", "eastharbour", "midvale", 275, 79, 2)
    line("l4", "midvale", "southfield", 275, 78, 2)
    line("l5", "midvale", "westbridge", 275, 63, 1)
    line("l6", "southfield", "eastharbour", 275, 114, 1)
    line("l7", "southfield", "westbridge", 275, 108, 1)
    line("l8", "midvale", "westbridge", 132, 63, 1)
    line("l9", "midvale", "southfield", 132, 78, 1)
    line("l10", "northmoor", "westbridge", 132, 146, 1)

    b.raw("external_grid", "national-grid", "Connection to the national grid", bus="southfield-275", import_max_mw=450.0, export_max_mw=450.0, price_gbp_per_mwh=88.0, s_sc_max_mva=15000.0, s_sc_min_mva=9000.0, vm_pu=1.01, at=(-0.80, 53.22))
    for id_, name, bus, mw, at in (("osw-dogger", "Skerry Bank offshore wind farm", "eastharbour-275", 120, (0.55, 54.62)), ("osw-haven", "Haven Reach offshore wind farm", "eastharbour-275", 100, (0.42, 54.18)), ("osw-north", "Coldstream Deep offshore wind farm", "northmoor-275", 80, (-0.95, 55.30))):
        b.add(mk.wind_farm(b.system, bus=bus, p_max_mw=mw, offshore=True, id_=id_, name=name, turbine="offshore_10" if mw < 110 else "offshore_15"), at=at)
    for id_, name, bus, mw, at in (("onw-fell", "High Fell wind farm", "northmoor-132", 60, (-2.35, 55.12)), ("onw-moor", "Long Moor wind farm", "westbridge-132", 50, (-2.30, 54.10)), ("onw-ridge", "Ridge Top wind farm", "midvale-132", 40, (-1.85, 54.12))):
        b.add(mk.wind_farm(b.system, bus=bus, p_max_mw=mw, offshore=False, id_=id_, name=name), at=at)
    for id_, name, bus, mw, at in (("pv-south", "Southfield solar farm", "southfield-132", 45, (-0.70, 53.28)), ("pv-vale", "Midvale solar farm", "midvale-132", 30, (-1.35, 53.82)), ("pv-west", "Westbridge solar farm", "westbridge-132", 25, (-2.60, 53.62))):
        b.add(mk.solar_farm(b.system, bus=bus, p_ac_mw=mw, id_=id_, name=name), at=at)
    b.add(mk.generator(b.system, bus="southfield-275", technology="ccgt", p_max_mw=200, id_="ccgt", name="Southfield combined-cycle station", vm_pu=1.01), at=(-1.12, 53.24))
    b.add(mk.generator(b.system, bus="westbridge-132", technology="ocgt", p_max_mw=100, id_="ocgt", name="Westbridge peaking station", vm_pu=1.01), at=(-2.62, 53.84))
    b.add(mk.generator(b.system, bus="eastharbour-275", technology="nuclear", p_max_mw=150, id_="nuclear", name="Eastharbour nuclear station", vm_pu=1.01), at=(-0.42, 54.42))
    b.add(mk.storage(b.system, bus="midvale-132", p_mw=60, e_mwh=240, id_="bess-vale", name="Midvale battery", grid_forming=True), at=(-1.62, 53.88))
    b.add(mk.storage(b.system, bus="eastharbour-132", p_mw=40, e_mwh=160, id_="bess-harbour", name="Eastharbour battery"), at=(-0.62, 54.28))
    b.add(mk.storage(b.system, bus="northmoor-132", p_mw=90, e_mwh=720, technology="pumped_hydro", id_="pumped", name="Glen Water pumped storage"), at=(-2.15, 55.22))
    b.raw("hydrogen_node", "h2-harbour", "Eastharbour hydrogen works", demand_kg_per_h=0.0, use="Production", p_max_bar=80.0, p_min_bar=30.0, at=(-0.48, 54.27))
    b.raw("hydrogen_node", "h2-steel", "Midvale steelworks hydrogen intake", demand_kg_per_h=360.0, use="Industry", p_max_bar=80.0, p_min_bar=20.0, at=(-1.42, 54.02))
    b.add(mk.electrolyser(b.system, bus="eastharbour-132", p_max_mw=40, id_="electrolyser", name="Eastharbour electrolyser", node="h2-harbour"), at=(-0.50, 54.30))
    b.raw("hydrogen_store", "h2-store", "Eastharbour salt cavern", node="h2-harbour", technology="salt_cavern", capacity_kg=60000.0, level_initial=0.5, max_rate_kg_per_h=1500.0, at=(-0.40, 54.22))
    b.raw("hydrogen_pipeline", "h2-pipe", "Hydrogen pipeline Eastharbour–Midvale", node_from="h2-harbour", node_to="h2-steel", length_km=70.0, diameter_mm=200.0)
    for id_, name, bus, mw, sector, industry, at in (("ind-steel", "Midvale steelworks", "midvale-132", 140, "industrial", "steel_eaf", (-1.40, 54.05)), ("ind-chem", "Eastharbour chemicals", "eastharbour-132", 90, "industrial", "chemicals", (-0.68, 54.38)), ("ind-data", "Southfield data centre", "southfield-132", 80, "data_centre", "data_centre", (-0.88, 53.45))):
        b.add(mk.load(b.system, bus=bus, p_mw=mw, sector=sector, id_=id_, name=name, industry=industry, flexible_share=0.08 if sector == "industrial" else 0.0), at=at)
    b.raw("distribution_network", "dno-west", "Westbridge distribution network", bus="westbridge-132", p_peak_mw=230.0, primary_substations=6, primary_mva=60.0, feeders=8, substations_per_feeder=9, transformer_kva=800.0, customers=115000, pv_mw=22.0, ev_chargers=9000, at=(-2.72, 53.72))
    for id_, name, bus, mw, at in (("city-south", "Southfield city", "southfield-132", 230, (-1.02, 53.42)), ("city-mid", "Midvale towns", "midvale-132", 150, (-1.70, 53.98)), ("city-north", "Northmoor towns", "northmoor-132", 80, (-1.80, 55.08))):
        b.add(mk.load(b.system, bus=bus, p_mw=mw, sector="mixed", id_=id_, name=name), at=at)
    b.raw("shunt", "cap-south", "Southfield capacitor bank", bus="southfield-132", q_mvar=60.0)
    b.raw("shunt", "cap-west", "Westbridge capacitor bank", bus="westbridge-132", q_mvar=60.0)
    del s
    return b.system


ZONES = {
    # key: name, lon, lat, demand GW, plant {technology: MW}
    "n-scot": ("North Scotland", -4.2, 57.4, 1.6, {"wind_offshore": 3200, "wind_onshore": 5600, "hydro": 1100, "pumped_hydro": 740, "solar": 300}),
    "s-scot": ("South Scotland", -3.7, 55.7, 3.6, {"wind_offshore": 1500, "wind_onshore": 5200, "nuclear": 1200, "hydro": 250, "pumped_hydro": 440, "solar": 500, "battery": 800}),
    "n-eng": ("North East England", -1.7, 54.8, 3.4, {"wind_offshore": 3700, "wind_onshore": 600, "nuclear": 1200, "ccgt": 1700, "solar": 900, "battery": 900}),
    "nw-eng": ("North West England", -2.6, 53.7, 6.4, {"wind_offshore": 2400, "nuclear": 0, "ccgt": 3400, "wind_onshore": 500, "solar": 1300, "battery": 1000, "ocgt": 300}),
    "humber": ("Yorkshire and Humber", -0.9, 53.6, 5.2, {"wind_offshore": 5800, "ccgt": 6400, "biomass": 2600, "wind_onshore": 700, "solar": 2300, "battery": 1100}),
    "mid": ("Midlands", -1.7, 52.6, 9.6, {"ccgt": 5200, "solar": 5200, "wind_onshore": 700, "battery": 1700, "ocgt": 600}),
    "wales": ("Wales", -3.7, 52.1, 3.0, {"ccgt": 4200, "wind_offshore": 700, "wind_onshore": 1500, "pumped_hydro": 1700, "solar": 1400, "hydro": 150}),
    "e-ang": ("East Anglia", 0.9, 52.5, 3.6, {"wind_offshore": 4900, "nuclear": 1200, "ccgt": 2000, "solar": 4200, "battery": 900}),
    "lon": ("London", -0.1, 51.5, 7.8, {"ccgt": 1300, "solar": 700, "battery": 800, "ocgt": 500}),
    "s-eng": ("South East England", 0.3, 51.0, 5.0, {"ccgt": 4300, "wind_offshore": 1700, "solar": 4600, "battery": 1100}),
    "sw-eng": ("South West England", -3.0, 50.9, 4.2, {"nuclear": 0, "ccgt": 1900, "solar": 4100, "wind_onshore": 600, "battery": 900, "ocgt": 400}),
}  # fmt: skip
CORRIDORS = [
    ("n-scot", "s-scot", 190, 4), ("s-scot", "n-eng", 150, 3), ("s-scot", "nw-eng", 230, 3), ("n-eng", "humber", 140, 4), ("nw-eng", "humber", 115, 3), ("nw-eng", "mid", 135, 4), ("nw-eng", "wales", 180, 2),
    ("humber", "mid", 125, 6), ("humber", "e-ang", 175, 2), ("mid", "wales", 145, 3), ("mid", "e-ang", 180, 3), ("mid", "lon", 160, 6), ("mid", "sw-eng", 210, 3), ("e-ang", "lon", 130, 4), ("lon", "s-eng", 65, 5), ("s-eng", "sw-eng", 230, 2), ("wales", "sw-eng", 130, 3),
]  # fmt: skip
LINKS = [("link-fr", "Interconnector to France", "s-eng", 4000, "FR", (1.55, 50.95), 76.0), ("link-no", "Interconnector to Norway", "n-eng", 1400, "NO", (0.6, 56.2), 62.0), ("link-ie", "Interconnector to Ireland", "wales", 1000, "IE", (-5.6, 52.9), 90.0), ("link-be", "Interconnector to Belgium", "s-eng", 1000, "BE", (2.3, 51.35), 80.0), ("link-dk", "Interconnector to Denmark", "humber", 1400, "DK", (2.4, 54.1), 70.0), ("link-nl", "Interconnector to the Netherlands", "s-eng", 1000, "NL", (2.8, 51.7), 79.0)]  # fmt: skip


def great_britain() -> EnergySystem:
    """Eleven zones at 400 kV with capacities of British proportions for studies at national scale."""
    b = Builder("Great Britain, simplified", f"{SYNTHETIC}. Eleven zones with round capacities of British proportions around 2030, for studies at national scale")
    for key, (name, lon, lat, gw, plant) in ZONES.items():
        b.raw("substation", key, name, at=(lon, lat), region=name)
        b.add(mk.bus(b.system, v_nom_kv=400, id_=f"{key}-400", substation=key, name=f"{name} 400 kV"), at=(lon, lat))
        b.add(mk.load(b.system, bus=f"{key}-400", p_mw=1000 * gw, sector="mixed", id_=f"demand-{key}", name=f"Demand, {name}", power_factor=0.995), at=(lon + 0.12, lat - 0.10))
        spread = {"wind_offshore": (1.1 if lon > -2 else -0.9, 0.35), "wind_onshore": (-0.35, 0.28), "solar": (0.30, -0.25), "nuclear": (0.40, 0.18), "ccgt": (-0.25, -0.22), "ocgt": (-0.42, 0.02), "battery": (0.10, 0.22), "biomass": (0.22, 0.05), "hydro": (-0.55, 0.42), "pumped_hydro": (-0.60, 0.12)}
        for tech, mw in plant.items():
            if not mw:
                continue
            at = (lon + spread[tech][0], lat + spread[tech][1])
            bus, id_ = f"{key}-400", f"{tech.replace('_', '-')}-{key}"
            if tech in ("wind_offshore", "wind_onshore"):
                off = tech == "wind_offshore"
                b.add(mk.wind_farm(b.system, bus=bus, p_max_mw=mw, offshore=off, id_=id_, name=f"{'Offshore' if off else 'Onshore'} wind, {name}", mean_wind_ms=9.0 if off else 6.6), at=at)
            elif tech == "solar":
                b.add(mk.solar_farm(b.system, bus=bus, p_ac_mw=mw, id_=id_, name=f"Solar, {name}"), at=at)
            elif tech == "battery":
                b.add(mk.storage(b.system, bus=bus, p_mw=mw, e_mwh=2 * mw, id_=id_, name=f"Batteries, {name}"), at=at)
            elif tech == "pumped_hydro":
                b.add(mk.storage(b.system, bus=bus, p_mw=mw, e_mwh=8 * mw, technology=tech, id_=id_, name=f"Pumped storage, {name}"), at=at)
            else:
                # A zone holds many units, so the group has no common minimum and no single start.
                b.add(mk.generator(b.system, bus=bus, technology=tech, p_max_mw=mw, id_=id_, p_min_mw=0.0, start_cost_gbp=0.0, name=f"{ {'ccgt': 'Gas, combined cycle', 'ocgt': 'Gas, peaking', 'nuclear': 'Nuclear', 'biomass': 'Biomass', 'hydro': 'Hydro'}[tech] }, {name}", vm_pu=1.01), at=at)
        b.compensator(f"syncon-{key}", f"Synchronous compensators, {name}", f"{key}-400", 1500.0, (lon - 0.05, lat + 0.05))
    for a, z, km, n in CORRIDORS:
        b.corridor(f"c-{a}-{z}", f"{ZONES[a][0]}–{ZONES[z][0]}", f"{a}-400", f"{z}-400", km, n)
    for id_, name, zone, mw, market, at, price in LINKS:
        b.raw("hvdc_link", id_, name, bus_from=f"{zone}-400", market=market, p_max_mw=float(mw), length_km=120.0, market_price_gbp_per_mwh=price, at=at)
    # A national system has no outside grid: one large station holds the angle reference.
    return b.system


def scotland() -> EnergySystem:
    """Integrated electricity and hydrogen network of Scottish character: wind in the north, electrolysers, pipelines, a cavern and demand in the south."""
    b = Builder("Scotland, integrated electricity and hydrogen", f"{SYNTHETIC}. An integrated electricity and hydrogen network of Scottish character")
    subs = {"shetland": ("Northern Isles", (-1.2, 60.3)), "beauly": ("Highland", (-4.4, 57.5)), "peterhead": ("North East coast", (-1.95, 57.5)), "tay": ("Tayside", (-3.2, 56.5)), "central": ("Central Belt", (-3.9, 55.95)), "fife": ("Forth", (-3.1, 56.08)), "borders": ("Borders", (-2.9, 55.5))}
    for key, (name, at) in subs.items():
        b.raw("substation", key, f"{name} substation", at=at, region="Scotland")
        b.add(mk.bus(b.system, v_nom_kv=400, id_=f"{key}-400", substation=key, name=f"{name} 400 kV"), at=at)
    for a, z, km, n in (("beauly", "peterhead", 160, 2), ("beauly", "tay", 150, 2), ("peterhead", "tay", 135, 3), ("tay", "fife", 55, 3), ("tay", "central", 80, 2), ("fife", "central", 50, 3), ("central", "borders", 80, 3), ("fife", "borders", 70, 2)):
        b.corridor(f"l-{a}-{z}", f"{subs[a][0]}–{subs[z][0]}", f"{a}-400", f"{z}-400", km, n)
    for key, mvar, at in (("beauly", 600.0, (-4.45, 57.42)), ("peterhead", 600.0, (-2.05, 57.55)), ("tay", 900.0, (-3.3, 56.55)), ("central", 900.0, (-3.95, 55.9))):
        b.compensator(f"syncon-{key}", f"Synchronous compensator, {subs[key][0]}", f"{key}-400", mvar, at)
    b.raw("hvdc_link", "hvdc-isles", "Link to the Northern Isles", bus_from="beauly-400", bus_to="shetland-400", p_max_mw=600.0, p_mw=0.0, length_km=260.0, at=(-2.6, 58.9))
    b.raw("external_grid", "england", "Border to England", bus="borders-400", import_max_mw=2500.0, export_max_mw=4000.0, price_gbp_per_mwh=82.0, s_sc_max_mva=25000.0, s_sc_min_mva=15000.0, at=(-2.6, 55.1))
    for id_, name, bus, mw, off, at in (("w-isles", "Northern Isles wind", "shetland-400", 450, False, (-1.35, 60.45)), ("w-moray", "Moray Firth offshore wind", "beauly-400", 1900, True, (-2.9, 58.1)), ("w-high", "Highland onshore wind", "beauly-400", 1600, False, (-4.8, 57.7)), ("w-east", "North East offshore wind", "peterhead-400", 2200, True, (-1.0, 57.6)), ("w-forth", "Outer Forth offshore wind", "tay-400", 1500, True, (-1.9, 56.5)), ("w-south", "Southern Uplands wind", "borders-400", 1800, False, (-3.4, 55.4))):
        b.add(mk.wind_farm(b.system, bus=bus, p_max_mw=mw, offshore=off, id_=id_, name=name), at=at)
    b.add(mk.solar_farm(b.system, bus="tay-400", p_ac_mw=400, id_="solar", name="Tayside solar farms"), at=(-3.0, 56.62))
    b.add(mk.generator(b.system, bus="fife-400", technology="nuclear", p_max_mw=1200, id_="nuclear", name="Forth nuclear station", vm_pu=1.01), at=(-2.6, 55.97))
    b.add(mk.generator(b.system, bus="beauly-400", technology="hydro", p_max_mw=900, id_="hydro", name="Highland hydro", vm_pu=1.01), at=(-5.0, 57.2))
    b.add(mk.generator(b.system, bus="peterhead-400", technology="ccgt", p_max_mw=900, id_="ccgt", name="North East gas station", vm_pu=1.01), at=(-1.8, 57.45))
    b.add(mk.storage(b.system, bus="tay-400", p_mw=700, e_mwh=7000, technology="pumped_hydro", id_="pumped", name="Tayside pumped storage", grid_forming=True), at=(-4.2, 56.4))
    b.add(mk.storage(b.system, bus="central-400", p_mw=600, e_mwh=1800, id_="battery", name="Central Belt batteries"), at=(-3.7, 55.85))
    for id_, name, bus, mw, sector, at in (("d-central", "Central Belt demand", "central-400", 2300, "mixed", (-4.2, 55.88)), ("d-fife", "Edinburgh and Fife demand", "fife-400", 900, "mixed", (-3.2, 55.98)), ("d-tay", "Tayside demand", "tay-400", 400, "mixed", (-3.0, 56.45)), ("d-ne", "North East demand", "peterhead-400", 450, "mixed", (-2.2, 57.2)), ("d-high", "Highland demand", "beauly-400", 250, "residential", (-4.2, 57.4)), ("d-isles", "Northern Isles demand", "shetland-400", 45, "residential", (-1.15, 60.15)), ("d-ind", "Forth industry", "fife-400", 350, "industrial", (-3.6, 56.05))):
        b.add(mk.load(b.system, bus=bus, p_mw=mw, sector=sector, id_=id_, name=name, power_factor=0.99), at=at)
    for id_, name, need, use, at in (("h-ne", "North East hydrogen hub", 600.0, "Export terminal", (-1.9, 57.42)), ("h-moray", "Cromarty hydrogen hub", 900.0, "Distilleries and industry", (-4.1, 57.7)), ("h-tay", "Tayside junction", 300.0, "Refuelling", (-3.1, 56.48)), ("h-forth", "Forth industrial cluster", 4200.0, "Industry", (-3.7, 56.02)), ("h-glasgow", "Clyde users", 1500.0, "Buses, ships and heat", (-4.4, 55.9))):
        b.raw("hydrogen_node", id_, name, demand_kg_per_h=need, use=use, p_min_bar=25.0, p_max_bar=80.0, at=at)
    for id_, name, bus, node, mw, tech, at in (("e-ne", "North East electrolyser", "peterhead-400", "h-ne", 350, "alkaline", (-1.85, 57.55)), ("e-moray", "Cromarty electrolyser", "beauly-400", "h-moray", 250, "pem", (-4.05, 57.62)), ("e-forth", "Forth electrolyser", "fife-400", "h-forth", 200, "pem", (-3.55, 56.10))):
        b.add(mk.electrolyser(b.system, bus=bus, p_max_mw=mw, technology=tech, id_=id_, name=name, node=node), at=at)
    b.raw("hydrogen_store", "s-ne", "Offshore store of the North East", node="h-ne", technology="salt_cavern", capacity_kg=1.5e6, level_initial=0.5, max_rate_kg_per_h=9000.0, at=(-1.4, 57.3))
    b.raw("hydrogen_store", "s-forth", "Forth tank farm", node="h-forth", technology="tank", capacity_kg=40000.0, level_initial=0.5, at=(-3.62, 55.98))
    for id_, a, z, km, d in (("p-ne-tay", "h-ne", "h-tay", 140, 400), ("p-moray-ne", "h-moray", "h-ne", 145, 300), ("p-tay-forth", "h-tay", "h-forth", 75, 400), ("p-forth-clyde", "h-forth", "h-glasgow", 50, 250)):
        b.raw("hydrogen_pipeline", id_, f"Pipeline {b.system.get(a).name}–{b.system.get(z).name}", node_from=a, node_to=z, length_km=float(km), diameter_mm=float(d))
    return b.system


def network_132kv() -> EnergySystem:
    """A 132 kV network that feeds 33 kV substations from one grid supply point."""
    b = Builder("132 kV network", f"{SYNTHETIC}. A 132 kV network with a grid supply point, a ring and 33 kV substations")
    b.raw("substation", "gsp", "Grid supply point", at=(-1.90, 52.48))
    b.add(mk.bus(b.system, v_nom_kv=400, id_="gsp-400", substation="gsp", name="Grid supply point 400 kV"), at=(-1.90, 52.50))
    b.add(mk.bus(b.system, v_nom_kv=132, id_="gsp-132", substation="gsp", name="Grid supply point 132 kV"), at=(-1.90, 52.47))
    b.raw("external_grid", "grid", "National transmission system", bus="gsp-400", import_max_mw=700.0, export_max_mw=700.0)
    b.add(mk.transformer(b.system, bus_hv="gsp-400", bus_lv="gsp-132", hv_kv=400, lv_kv=132, id_="sgt", name="Supergrid transformers", units=3, v_target_pu=1.02))
    towns = {"ashby": ("Ashby", (-1.62, 52.62), 70), "birley": ("Birley", (-1.45, 52.42), 85), "corwell": ("Corwell", (-1.75, 52.25), 60), "denholme": ("Denholme", (-2.18, 52.30), 75), "elmstead": ("Elmstead", (-2.25, 52.60), 55)}
    for key, (name, at, mw) in towns.items():
        b.raw("substation", key, f"{name} substation", at=at)
        b.add(mk.bus(b.system, v_nom_kv=132, id_=f"{key}-132", substation=key, name=f"{name} 132 kV"), at=(at[0], at[1] + 0.01))
        b.add(mk.bus(b.system, v_nom_kv=33, id_=f"{key}-33", substation=key, name=f"{name} 33 kV"), at=(at[0], at[1] - 0.01))
        b.add(mk.transformer(b.system, bus_hv=f"{key}-132", bus_lv=f"{key}-33", hv_kv=132, lv_kv=33, id_=f"tr-{key}", name=f"{name} transformers", units=2, v_target_pu=1.01))
        b.add(mk.load(b.system, bus=f"{key}-33", p_mw=mw, sector="mixed", id_=f"load-{key}", name=f"{name} demand"), at=(at[0] + 0.03, at[1] - 0.02))
    for k, (a, z, km) in enumerate((("gsp", "ashby", 27), ("ashby", "birley", 26), ("birley", "corwell", 29), ("corwell", "denholme", 32), ("denholme", "elmstead", 34), ("elmstead", "gsp", 29), ("gsp", "corwell", 30)), 1):
        name = lambda x: towns[x][0] if x in towns else "Grid supply point"  # noqa: E731
        b.add(mk.line(b.system, bus_from=f"{a}-132", bus_to=f"{z}-132", length_km=km, v_nom_kv=132, circuits=2 if "gsp" in (a, z) else 1, id_=f"l{k}", name=f"{name(a)}–{name(z)}"))
    b.add(mk.solar_farm(b.system, bus="corwell-33", p_ac_mw=35, id_="pv", name="Corwell solar farm"), at=(-1.70, 52.18))
    b.add(mk.wind_farm(b.system, bus="elmstead-33", p_max_mw=30, offshore=False, id_="wind", name="Elmstead wind farm"), at=(-2.35, 52.66))
    return b.system


TEMPLATES: dict[str, tuple[str, str, Callable[[], EnergySystem]]] = {
    "british_region": ("Demonstration region", "Five substations, 1,000 MW of peak demand, wind, solar, nuclear, gas, storage and hydrogen", british_region),
    "great_britain": ("Great Britain, simplified", "Eleven zones at 400 kV with interconnectors, for national studies", great_britain),
    "scotland": ("Scotland, electricity and hydrogen", "Wind, electrolysers, pipelines and storage in one model", scotland),
    "network_132kv": ("132 kV network", "A grid supply point, a ring and five towns", network_132kv),
}


def template(key: str) -> EnergySystem:
    if key not in TEMPLATES:
        raise KeyError(f"There is no template '{key}'")
    return TEMPLATES[key][2]()
