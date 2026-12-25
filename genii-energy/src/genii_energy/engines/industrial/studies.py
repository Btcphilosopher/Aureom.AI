"""Industrial energy: site balance, conversion to electricity or hydrogen, steam, waste heat, cogeneration, drives and heat networks."""

from __future__ import annotations

from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
from genii_energy.engines.lp import Programme
from genii_energy.engines.profiles import NOTE, demand_shape, price_shape, year_weather
from genii_energy.fields import P, Q
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
    StudyError,
    StudyInput,
    StudyResult,
    Table,
    Trace,
    cols,
    engine,
    fmt,
    gbp,
    low,
    study,
)

IndustryKey = Literal["steel_bf", "steel_eaf", "aluminium", "chemicals", "fertiliser", "cement", "glass", "food", "data_centre", "port", "railway", "district_heat"]
GAS, COAL = cat.EMISSION_FACTORS["natural_gas"].value, cat.EMISSION_FACTORS["coal"].value
TYPICAL = {"steel_bf": 3.5e6, "steel_eaf": 1.2e6, "aluminium": 50e3, "chemicals": 800e3, "fertiliser": 400e3, "cement": 1.0e6, "glass": 200e3, "food": 150e3, "data_centre": 0, "port": 2000, "railway": 20, "district_heat": 300e3}


def water(out: str, a: str, x: float, b: str, y: float) -> float:
    from CoolProp.CoolProp import PropsSI

    return float(PropsSI(out, a, x, b, y, "Water"))


def steam(p_bar: float, t_c: float | None = None) -> tuple[float, float, float]:
    """Enthalpy kJ/kg, entropy kJ/kg/K and temperature of steam at an absolute pressure; saturated when `t_c` is None or lower."""
    sat = water("T", "P", p_bar * 1e5, "Q", 1) - 273.15
    if t_c is None or t_c <= sat + 0.05:
        return water("H", "P", p_bar * 1e5, "Q", 1) / 1000, water("S", "P", p_bar * 1e5, "Q", 1) / 1000, sat
    return water("H", "P", p_bar * 1e5, "T", t_c + 273.15) / 1000, water("S", "P", p_bar * 1e5, "T", t_c + 273.15) / 1000, t_c


def liquid(t_c: float) -> float:
    return water("H", "P", 5e5, "T", t_c + 273.15) / 1000


class FacilityInput(StudyInput):
    industry: IndustryKey = P("steel_eaf", "Industry")
    output_t: float | None = P(None, "Product in a year, tonnes (a typical site when empty)", gt=0, hints=("tonnes", "output", "production"))
    it_mw: float = Q(50.0, "MW", "Data centre: computing load", gt=0, primary=True, hints=("data centre", "it load"))
    pue: float = P(1.3, "Data centre: power usage effectiveness", ge=1, le=3)
    electricity_price: float = Q(90.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    grid_factor: float = P(cat.EMISSION_FACTORS["grid_gb_2026"].value, "Grid emission factor, tCO2e/MWh", ge=0, advanced=True)


def fuel_price(key: str, gas: float) -> float:
    return gas if key == "natural_gas" else cat.FUELS[key].price_gbp_per_mwh if key in cat.FUELS else 0.0


def routes(t: cat.Industry, tonnes: float, power: float, gas: float, h2: float, carbon: float, grid: float) -> list[dict]:
    """Energy, cost and emissions in a year of the present process and its electric and hydrogen alternatives."""
    ef = cat.EMISSION_FACTORS.get(t.fuel)
    fuel_ef = ef.value if ef else 0.0
    ammonia = t.hydrogen_kg_per_t
    out = []

    def row(key: str, label: str, mwh_e: float, mwh_f: float, kg: float, process: float) -> None:
        direct = mwh_f * fuel_ef + process
        cost = mwh_e * power + mwh_f * fuel_price(t.fuel, gas) + kg * h2 + direct * carbon
        out.append({"key": key, "route": label, "electricity": mwh_e / 1000, "fuel": mwh_f / 1000, "hydrogen": kg / 1e6, "direct": direct / 1000, "indirect": mwh_e * grid / 1000, "total": (direct + mwh_e * grid) / 1000, "cost": cost / 1e6, "unit": cost / tonnes, "demand": mwh_e / 8760 / t.load_factor})

    e, f, pr = t.electricity_mwh_per_t * tonnes, t.heat_mwh_per_t * tonnes, t.process_t_per_t * tonnes
    row("now", "Present process", e, f, 0, pr)
    if t.electric_route_mwh_per_t is not None:
        keep = pr if t.key in ("cement", "glass", "food", "chemicals") else 0.03 * tonnes if t.key == "steel_bf" else 0.0
        row("electric", "Electric", e * (0.6 if t.key == "steel_bf" else 1) + t.electric_route_mwh_per_t * tonnes, 0, 0, keep)
    if t.hydrogen_route_kg_per_t is not None:
        extra = 0.75 * tonnes if t.key == "steel_bf" else 0.0
        keep = pr if t.key in ("cement", "glass", "food", "chemicals") else 0.05 * tonnes if t.key == "steel_bf" else 0.0
        row("hydrogen", "Hydrogen", e + extra, 0, t.hydrogen_route_kg_per_t * tonnes, keep)
    if ammonia:
        # Hydrogen from outside replaces the reformer: most process carbon and the feed go away.
        row("hydrogen", "Electrolytic hydrogen feed", e + 0.35 * tonnes, 0.1 * f, ammonia * tonnes, 0.0)
    return out


@study("industrial.facility", "Industrial site energy balance", agent="industrial", input=FacilityInput,
       patterns=(r"(energy|electricity|power) (use|consumption|balance|demand|intensity|cost) .*(steel|alumini?um|chemical|fertili[sz]er|ammonia|cement|glass|food|data cent|port|railway|factory|plant|site|facility)", r"(steel|alumini?um|cement|glass|chemical|fertili[sz]er|food|smelter|data cent\w+|port|railway) (plant|works|site|factory|facility)?.*(energy|emission|intensity|cost)", r"industrial (energy|site|facility)"),
       examples=("What is the energy intensity of a 1.2 Mt electric arc furnace steel plant?", "Model the energy use of a 50 MW data centre"))  # fmt: skip
def facility(ctx: Context, p: FacilityInput) -> StudyResult:
    """Electricity, heat, load, cost, energy intensity and emissions of a site in twelve industries, with the split of the cost."""
    t = cat.INDUSTRIES[p.industry]
    if p.industry == "data_centre":
        mwh = p.it_mw * t.load_factor * 8760
        total = mwh * p.pue
        parts = [{"use": "Computing", "energy": mwh / 1000, "share": 100 / p.pue}, {"use": "Cooling", "energy": 0.75 * (total - mwh) / 1000, "share": 75 * (1 - 1 / p.pue)}, {"use": "Power conversion and lighting", "energy": 0.25 * (total - mwh) / 1000, "share": 25 * (1 - 1 / p.pue)}]
        heat = 0.9 * total
        cost, em = total * p.electricity_price, total * p.grid_factor
        return StudyResult(
            engine=engine("genii-energy industrial", "Yearly energy balance"), title="Data centre energy balance", summary=f"A data centre with {fmt(p.it_mw)} MW of computing load draws {fmt(p.it_mw * p.pue)} MW at full load and {fmt(total / 1000)} GWh a year. The electricity costs {gbp(cost / 1e6)}m and causes {fmt(em / 1000)} kt of CO2e. About {fmt(heat / 1000)} GWh of heat at low temperature leaves the site.",
            kpis=[Kpi(key="electricity_gwh", label="Electricity in a year", value=total / 1000, unit="GWh"), Kpi(key="peak_mw", label="Peak demand", value=p.it_mw * p.pue, unit="MW"), Kpi(key="pue", label="Power usage effectiveness", value=p.pue, unit="ratio"), Kpi(key="cost_m", label="Energy cost in a year", value=cost / 1e6, unit="£m"), Kpi(key="scope2_kt", label="Emissions from electricity", value=em / 1000, unit="ktCO2e"), Kpi(key="waste_heat_gwh", label="Waste heat", value=heat / 1000, unit="GWh")],
            tables=[Table(key="uses", title="Energy by use", columns=cols(("use", "Use"), ("energy", "Energy", "GWh"), ("share", "Share", "%")), rows=parts)], assumptions=["Load factor of 80 %", "90 % of the electricity leaves as heat that can be recovered at about 35 °C", "DESNZ 2026 grid factor unless given"],
        )  # fmt: skip
    tonnes = p.output_t or TYPICAL[p.industry]
    r = routes(t, tonnes, p.electricity_price, p.gas_price, 5.0, p.carbon_price, p.grid_factor)[0]
    e, f = r["electricity"] * 1000, r["fuel"] * 1000
    ef = cat.EMISSION_FACTORS.get(t.fuel)
    fuel_t = f * (ef.value if ef else 0)
    costs = {"Electricity": e * p.electricity_price, "Fuel": f * fuel_price(t.fuel, p.gas_price), "Carbon": (fuel_t + t.process_t_per_t * tonnes) * p.carbon_price}
    fuel_name = cat.FUELS[t.fuel].label.lower() if t.fuel in cat.FUELS else "fuel"
    checks = Checks()
    checks.add("emissions", "Emissions add up", abs(fuel_t + t.process_t_per_t * tonnes + e * p.grid_factor - 1000 * r["total"]) < 1e-3 * max(1000 * r["total"], 1), f"{fmt(r['total'])} ktCO2e")
    unit = t.product
    return StudyResult(
        engine=engine("genii-energy industrial", "Yearly energy balance from specific energy use"), title=f"{t.label}: energy balance",
        summary=f"At {fmt(tonnes)} {unit} a year the site uses {fmt(e / 1000)} GWh of electricity and {fmt(f / 1000)} GWh of {fuel_name}, a mean load of {fmt(e / 8760)} MW. Energy and carbon cost {gbp(sum(costs.values()) / 1e6)}m a year and emissions are {fmt(r['total'])} kt of CO2e.",
        kpis=[Kpi(key="electricity_gwh", label="Electricity in a year", value=e / 1000, unit="GWh"), Kpi(key="fuel_gwh", label="Fuel in a year", value=f / 1000, unit="GWh"), Kpi(key="intensity", label="Energy intensity", value=(e + f) / tonnes, unit=f"MWh per {unit}"), Kpi(key="demand_mw", label="Peak electrical demand", value=r["demand"], unit="MW"), Kpi(key="cost_m", label="Energy and carbon cost in a year", value=sum(costs.values()) / 1e6, unit="£m"), Kpi(key="emissions_kt", label="Emissions in a year", value=r["total"], unit="ktCO2e"), Kpi(key="carbon_intensity", label="Emissions intensity", value=1000 * r["total"] / tonnes, unit=f"tCO2e per {unit}")],
        tables=[Table(key="energy", title="Energy, cost and emissions", columns=cols(("item", "Source"), ("energy", "Energy", "GWh"), ("cost", "Cost", "£m"), ("emissions", "Emissions", "ktCO2e"), ("scope", "Scope")), rows=[{"item": "Electricity", "energy": e / 1000, "cost": costs["Electricity"] / 1e6, "emissions": e * p.grid_factor / 1000, "scope": "2"}, *([{"item": fuel_name.capitalize(), "energy": f / 1000, "cost": costs["Fuel"] / 1e6, "emissions": fuel_t / 1000, "scope": "1"}] if f else []), *([{"item": "Process", "energy": 0.0, "cost": 0.0, "emissions": t.process_t_per_t * tonnes / 1000, "scope": "1"}] if t.process_t_per_t else []), {"item": "Carbon price", "energy": 0.0, "cost": costs["Carbon"] / 1e6, "emissions": 0.0, "scope": ""}])],
        charts=[Chart(key="cost", title="Cost by part", x_label="Part", x=list(costs), y_label="Cost in a year", y_unit="£m", traces=[Trace(key="c", label="Cost", values=[v / 1e6 for v in costs.values()], style="bar")])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}", *([t.notes] if t.notes else []), *([] if p.output_t else [f"Output of {fmt(tonnes)} {unit} a year: a typical site, assumed"]), "DESNZ 2026 grid factor unless given"], limitations=["Specific energy use of a typical plant, not of the user's plant"],
    )  # fmt: skip


class ConversionInput(StudyInput):
    industry: Literal["steel_bf", "chemicals", "fertiliser", "cement", "glass", "food", "port", "district_heat"] = P("steel_bf", "Industry")
    output_t: float | None = P(None, "Product in a year, tonnes (a typical site when empty)", gt=0, hints=("tonnes", "output", "production"))
    electricity_price: float = Q(65.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    hydrogen_price: float = Q(4.0, "GBP/kg", "Hydrogen price", ge=0, primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    carbon_price: float = Q(90.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    grid_factor: float = P(0.05, "Emission factor of the electricity supply, tCO2e/MWh", ge=0, hints=("grid",))


@study("industrial.conversion", "Conversion to electricity or hydrogen", agent="industrial", input=ConversionInput,
       patterns=(r"electrif\w+ .*(steel|cement|glass|chemical|food|industr|heat|plant|site|port)", r"(hydrogen|electric) (route|conversion|substitution|dri)", r"(replace|substitute|switch) .*(coal|gas|fuel).*(hydrogen|electric)", r"decarboni[sz]\w* .*(steel|cement|glass|chemical|ammonia|fertili[sz]er|industr|food)", r"green (steel|ammonia)"),
       examples=("Compare hydrogen and electric routes for a 3 Mt steelworks", "What happens to electricity demand if we electrify a glass factory?"))  # fmt: skip
def conversion(ctx: Context, p: ConversionInput) -> StudyResult:
    """Present process against electric and hydrogen routes: added electrical load, hydrogen, electrolyser size, running cost, emissions, cost of abatement and the carbon price at which each pays."""
    t = cat.INDUSTRIES[p.industry]
    tonnes = p.output_t or TYPICAL[p.industry]
    rows = routes(t, tonnes, p.electricity_price, p.gas_price, p.hydrogen_price, p.carbon_price, p.grid_factor)
    now = rows[0]
    if len(rows) < 2:
        raise StudyError(f"The catalogue has no other route for {low(t.label)}")
    el = cat.ELECTROLYSERS["alkaline"]
    for r in rows:
        r["electrolyser"] = r["hydrogen"] * 1e6 * el.system_kwh_per_kg / 1000 / 6000
        cut = 1000 * (now["total"] - r["total"])
        plain = 1e6 * (r["cost"] - now["cost"]) - p.carbon_price * 1000 * (r["direct"] - now["direct"])
        r["abatement"] = plain / cut if cut > 1 and r is not now else None
        r["cut"] = 100 * (1 - r["total"] / now["total"]) if now["total"] else None
    others = [r for r in rows[1:]]
    best = min(others, key=lambda r: r["cost"])
    x = list(range(0, 301, 25))
    lines = [Trace(key=r["key"], label=r["route"], values=[r["cost"] + (c - p.carbon_price) * r["direct"] * 1000 / 1e6 for c in x]) for r in rows]
    checks = Checks()
    checks.add("cut", "Every route lowers emissions", all((r["cut"] or 0) > 0 for r in others), "; ".join(f"{r['route']}: {r['cut']:.0f} %" for r in others), bad="warning")
    return StudyResult(
        engine=engine("genii-energy industrial", "Yearly energy, cost and emission balance of process routes"), title=f"{t.label}: conversion routes",
        summary=f"{best['route']} is the cheaper alternative at {gbp(best['cost'])}m a year, against {gbp(now['cost'])}m today. It cuts emissions by {best['cut']:.0f} % and " + (f"raises the peak electrical demand from {fmt(now['demand'])} MW to {fmt(best['demand'])} MW" + (f", plus {fmt(best['electrolyser'])} MW of electrolysers if hydrogen is made with 6,000 full-load hours" if best["electrolyser"] > 0 else "")) + ". " + (f"Without a carbon price the change costs {gbp(best['abatement'])} for each tonne avoided." if best["abatement"] is not None and best["abatement"] > 0 else "Its energy costs less even without a carbon price."),
        kpis=[Kpi(key="best", label="Cheapest alternative", value=best["route"]), Kpi(key="cost_change_m", label="Change in yearly cost", value=best["cost"] - now["cost"], unit="£m"), Kpi(key="cut_percent", label="Emission cut", value=best["cut"], unit="%"), Kpi(key="demand_change_mw", label="Change in peak demand", value=best["demand"] - now["demand"], unit="MW"), Kpi(key="abatement", label="Cost of avoided carbon", value=best["abatement"], unit="GBP/tCO2e")],
        tables=[Table(key="routes", title="Routes", columns=cols(("route", "Route"), ("electricity", "Electricity", "GWh"), ("fuel", "Fuel", "GWh"), ("hydrogen", "Hydrogen", "kt"), ("demand", "Peak demand", "MW"), ("electrolyser", "Electrolyser", "MW"), ("direct", "Direct emissions", "ktCO2e"), ("indirect", "Emissions from electricity", "ktCO2e"), ("cost", "Running cost", "£m"), ("abatement", "Abatement cost", "GBP/tCO2e")), rows=rows)],
        charts=[Chart(key="carbon", title="Running cost by carbon price", x_label="Carbon price", x_unit="GBP/tCO2e", x=x, y_label="Cost in a year", y_unit="£m", traces=lines), Chart(key="emissions", title="Emissions by route", x_label="Route", x=[r["route"] for r in rows], y_label="Emissions", y_unit="ktCO2e", traces=[Trace(key="direct", label="Direct", values=[r["direct"] for r in rows], style="bar", stack=True), Trace(key="indirect", label="Electricity", values=[r["indirect"] for r in rows], style="bar", stack=True)])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}", *([t.notes] if t.notes else []), *([] if p.output_t else [f"Output of {fmt(tonnes)} {t.product} a year: a typical site, assumed"]), "Hydrogen counts as free of emissions here; use its own factor when it is made from gas or grid power"], limitations=["Energy and carbon only: investment in new plant and raw materials are left out. Scrap for an arc furnace costs more than iron ore"],
    )  # fmt: skip


class SteamInput(StudyInput):
    steam_t_per_h: float = P(50.0, "Steam demand, t/h", gt=0, hints=("steam", "t/h", "tonnes per hour"))
    pressure_bar: float = Q(11.0, "bar", "Steam pressure, absolute", gt=1.1, le=160, primary=True)
    superheat_c: float = P(0.0, "Superheat, K", ge=0, le=300)
    condensate_percent: float = Q(70.0, "%", "Condensate returned", ge=0, le=100, hints=("condensate",))
    flue_c: float = Q(180.0, "degC", "Flue gas temperature", gt=50, le=450, hints=("flue", "stack"))
    excess_air_percent: float = Q(15.0, "%", "Excess air", ge=0, le=200, hints=("excess air",))
    blowdown_percent: float = Q(3.0, "%", "Blowdown", ge=0, le=30, hints=("blowdown",))
    fuel: Literal["natural_gas", "hydrogen", "electric"] = P("natural_gas", "Fuel")
    hours: float = P(7000, "Operating hours a year", gt=0, le=8760)
    fuel_price: float | None = Q(None, "GBP/MWh", "Fuel or electricity price (catalogue when empty)", ge=0, hints=("fuel", "gas", "electricity"))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)


def boiler(p: SteamInput) -> dict:
    """Heat balance with steam properties and the indirect method for losses (net calorific value)."""
    sat = steam(p.pressure_bar)[2]
    h, _, t = steam(p.pressure_bar, sat + p.superheat_c if p.superheat_c else None)
    m = p.steam_t_per_h / 3.6
    back = p.condensate_percent / 100
    makeup = 1 - back + p.blowdown_percent / 100
    h_feed = (back * liquid(85) + makeup * liquid(15)) / (1 + p.blowdown_percent / 100)
    h_drum = water("H", "P", p.pressure_bar * 1e5, "Q", 0) / 1000
    useful = m * (h - h_feed) / 1000
    blow = m * p.blowdown_percent / 100 * (h_drum - h_feed) / 1000
    # The deaerator brings the mix to 105 degC with steam that the boiler makes; this heat is inside `useful`.
    if p.fuel == "electric":
        stack, wall = 0.0, 0.01
    else:
        # Flue gas heat for each MWh of fuel: dry gas and water vapour above 20 degC, net calorific value.
        base = 0.0375 if p.fuel == "natural_gas" else 0.034
        stack = base * (1 + 0.93 * p.excess_air_percent / 100) * (p.flue_c - 20) / 100
        wall = 0.015 * (20 / max(useful, 1)) ** 0.3
    eff = 1 - stack - wall
    fuel = (useful + blow) / eff
    return {"useful": useful, "blow": blow, "stack": stack * fuel, "wall": wall * fuel, "fuel": fuel, "eff": eff, "t": t, "h": h, "feed": h_feed, "sat": sat, "water": makeup * p.steam_t_per_h}


@study("industrial.steam", "Steam system and boiler", agent="industrial", input=SteamInput, patterns=(r"\bsteam\b", r"\bboilers?\b", r"condensate", r"blowdown"), examples=("Calculate the gas needed for 40 t/h of steam at 11 bar",))  # fmt: skip
def steam_system(ctx: Context, p: SteamInput) -> StudyResult:
    """Fuel, efficiency and losses of a boiler from steam properties and the indirect method, and the saving from condensate return, an economiser and less excess air."""
    r = boiler(p)
    if p.flue_c < 60 and p.fuel != "electric":
        raise StudyError("Flue gas below 60 °C condenses: this method does not cover it")
    price = p.fuel_price if p.fuel_price is not None else {"natural_gas": 33.0, "hydrogen": 120.0, "electric": 90.0}[p.fuel]
    ef = {"natural_gas": GAS, "hydrogen": 0.0, "electric": cat.EMISSION_FACTORS["grid_gb_2026"].value}[p.fuel]
    unit = price + p.carbon_price * (ef if p.fuel == "natural_gas" else 0)
    fuel_mwh = r["fuel"] * p.hours
    options = []
    if p.fuel != "electric":
        if p.flue_c > 130:
            options.append(("Economiser: flue gas at 120 °C", {"flue_c": 120.0}, 90e3 * r["useful"] ** 0.6))
        if p.excess_air_percent > 10:
            options.append(("Oxygen trim: 10 % excess air", {"excess_air_percent": 10.0}, 45e3))
    if p.condensate_percent < 90:
        options.append(("Return 90 % of the condensate", {"condensate_percent": 90.0}, 6e3 * p.steam_t_per_h ** 0.8))
    if p.blowdown_percent > 1.5:
        options.append(("Blowdown control: 1.5 %", {"blowdown_percent": 1.5}, 30e3))
    rows = []
    for label, change, cost in options:
        q = boiler(p.model_copy(update=change))
        gain = (r["fuel"] - q["fuel"]) * p.hours
        rows.append({"measure": label, "saving": gain, "money": gain * unit / 1e3, "carbon": gain * ef, "cost": cost / 1e3, "payback": cost / (gain * unit) if gain > 0 else None})
    rows.sort(key=lambda x: x["payback"] or 1e9)
    checks = Checks()
    checks.add("balance", "Fuel equals steam plus losses", abs(r["fuel"] - r["useful"] - r["blow"] - r["stack"] - r["wall"]) < 1e-6 * r["fuel"], f"{fmt(r['fuel'])} MW")
    checks.add("efficiency", "Efficiency in the range of real boilers", 0.6 < r["eff"] <= 1.0, f"{100 * r['eff']:.1f} % on net calorific value", bad="warning")
    return StudyResult(
        engine=engine("CoolProp with genii-energy", "Steam enthalpies from IAPWS-95; losses by the indirect method", "CoolProp"), summary=f"{fmt(p.steam_t_per_h)} t/h of steam at {fmt(p.pressure_bar)} bar and {fmt(r['t'])} °C needs {fmt(r['fuel'])} MW of {'electricity' if p.fuel == 'electric' else 'fuel'}. The boiler efficiency is {100 * r['eff']:.1f} % and the energy costs {gbp(fuel_mwh * unit / 1e6)}m a year with carbon.",
        kpis=[Kpi(key="fuel_mw", label="Fuel" if p.fuel != "electric" else "Electricity", value=r["fuel"], unit="MW"), Kpi(key="heat_mw", label="Heat in the steam", value=r["useful"], unit="MW"), Kpi(key="efficiency", label="Boiler efficiency", value=100 * r["eff"], unit="%"), Kpi(key="temperature", label="Steam temperature", value=r["t"], unit="degC"), Kpi(key="energy_gwh", label="Energy in a year", value=fuel_mwh / 1000, unit="GWh"), Kpi(key="cost_m", label="Cost in a year", value=fuel_mwh * unit / 1e6, unit="£m"), Kpi(key="emissions_kt", label="Emissions in a year", value=fuel_mwh * ef / 1000, unit="ktCO2e"), Kpi(key="water_t_h", label="Fresh water", value=r["water"], unit="t/h")],
        tables=[Table(key="balance", title="Heat balance", columns=cols(("part", "Part"), ("mw", "Heat", "MW"), ("share", "Share of fuel", "%")), rows=[{"part": k, "mw": v, "share": 100 * v / r["fuel"]} for k, v in (("Steam", r["useful"]), ("Flue gas", r["stack"]), ("Walls", r["wall"]), ("Blowdown", r["blow"]))]), Table(key="measures", title="Measures", columns=cols(("measure", "Measure"), ("saving", "Fuel saved", "MWh"), ("money", "Saving in a year", "£k"), ("carbon", "Carbon saved", "tCO2e"), ("cost", "Investment", "£k"), ("payback", "Payback", "years")), rows=rows)],
        checks=checks.items, assumptions=["Condensate returns at 85 °C and fresh water enters at 15 °C", "Wall loss of 1.5 % at 20 MW, less for larger boilers", "Costs of measures are illustrative"], limitations=["Condensing operation is left out"],
    )  # fmt: skip


class RecoveryInput(StudyInput):
    flow_kg_s: float = P(30.0, "Waste gas flow, kg/s", gt=0, hints=("flow", "kg/s"))
    source_c: float = Q(350.0, "degC", "Waste heat temperature", gt=20, le=1200, primary=True, hints=("waste", "source", "exhaust"))
    exit_c: float = Q(150.0, "degC", "Lowest exit temperature", gt=5, hints=("exit", "leaving"))
    sink_in_c: float = Q(60.0, "degC", "Water inlet", ge=0, hints=("inlet",))
    sink_out_c: float = Q(110.0, "degC", "Water outlet", gt=0, hints=("outlet", "supply"))
    u_w_m2k: float = P(60.0, "Overall heat transfer coefficient, W/m2/K", gt=0)
    hours: float = P(7000, "Operating hours a year", gt=0, le=8760)
    heat_price: float = Q(48.0, "GBP/MWh", "Value of the heat", ge=0, primary=True)
    electricity_price: float = Q(90.0, "GBP/MWh", "Electricity price", ge=0, hints=("electricity",))


@study("industrial.heat_recovery", "Waste heat recovery", agent="industrial", input=RecoveryInput, patterns=(r"recover\w* .*heat|heat .*recover\w*", r"waste heat", r"heat (recovery|exchanger)", r"\bheat pumps?\b", r"\borc\b|organic rankine"), examples=("How much heat can we recover from 30 kg/s of exhaust at 350 °C?",))  # fmt: skip
def recovery(ctx: Context, p: RecoveryInput) -> StudyResult:
    """Heat and exchanger area by the logarithmic mean and effectiveness methods, and the best use of the heat: directly, upgraded by a heat pump, or turned into electricity."""
    if p.exit_c >= p.source_c:
        raise StudyError("The exit temperature must be below the source temperature")
    if p.sink_out_c <= p.sink_in_c:
        raise StudyError("The water must leave warmer than it enters")
    cp = 1.08
    direct = p.source_c > p.sink_out_c + 5 and p.exit_c > p.sink_in_c + 5
    q = p.flow_kg_s * cp * (p.source_c - p.exit_c) / 1000
    checks = Checks()
    rows = []
    area = lmtd = eff = None
    if direct:
        d1, d2 = p.source_c - p.sink_out_c, p.exit_c - p.sink_in_c
        lmtd = (d1 - d2) / np.log(d1 / d2) if abs(d1 - d2) > 1e-6 else d1
        area = q * 1e6 / (p.u_w_m2k * lmtd)
        water_c = q * 1000 / (p.sink_out_c - p.sink_in_c)
        gas_c = p.flow_kg_s * cp
        c_min, c_max = min(water_c, gas_c), max(water_c, gas_c)
        ntu, cr = p.u_w_m2k * area / (c_min * 1000), c_min / c_max
        eff = (1 - np.exp(-ntu * (1 - cr))) / (1 - cr * np.exp(-ntu * (1 - cr))) if cr < 0.9999 else ntu / (1 + ntu)
        q2 = eff * c_min * (p.source_c - p.sink_in_c) / 1000
        checks.add("ntu", "Effectiveness method gives the same heat", abs(q2 - q) < 1e-6 * q, f"{fmt(q2)} MW against {fmt(q)} MW")
        capex = 0.30 * q**0.75 + 420 * area / 1e6
        rows.append({"use": "Direct use of the heat", "heat": q, "power": 0.0, "income": q * p.hours * p.heat_price / 1e6, "capex": capex})
    # Heat pump: Lorenz efficiency of 50 % between the mean temperatures.
    t_source = (p.source_c + p.exit_c) / 2 if not direct else p.sink_in_c
    t_sink = (p.sink_in_c + p.sink_out_c) / 2 + 273.15
    if p.source_c <= 110 and p.sink_out_c <= 160 and not direct:
        lift = max(t_sink - (t_source + 273.15) + 10, 5)
        cop = min(0.5 * t_sink / lift, 8.0)
        heat = q * cop / (cop - 1)
        rows.append({"use": f"Heat pump with a performance of {cop:.1f}", "heat": heat, "power": -heat / cop, "income": (heat * p.heat_price - heat / cop * p.electricity_price) * p.hours / 1e6, "capex": 0.65 * heat})
    if p.source_c >= 120:
        carnot = 1 - (25 + 273.15) / ((p.source_c + p.exit_c) / 2 + 273.15)
        w = q * 0.45 * carnot
        rows.append({"use": "Electricity by organic Rankine cycle", "heat": 0.0, "power": w, "income": w * p.electricity_price * p.hours / 1e6, "capex": 2.6 * w})
        checks.add("carnot", "Below the Carnot limit", w < q * carnot, f"{100 * w / q:.1f} % against {100 * carnot:.1f} %")
    if not rows:
        raise StudyError("The source is too cool for direct use and too hot or too cold for the other options")
    for r in rows:
        r["payback"] = r["capex"] / r["income"] if r["income"] > 0 else None
        r["carbon"] = (r["heat"] * GAS / 0.9 + r["power"] * cat.EMISSION_FACTORS["grid_gb_2026"].value) * p.hours / 1000
    best = min(rows, key=lambda r: r["payback"] or 1e9)
    return StudyResult(
        engine=engine("genii-energy industrial", "Counter-flow exchanger by logarithmic mean and effectiveness methods"), summary=f"{fmt(q)} MW can be taken from the waste stream" + (f" with {fmt(area)} m² of exchanger" if area else "") + f". The best use is {best['use'][0].lower() + best['use'][1:]}: it earns {gbp(best['income'])}m a year" + (f" and pays back in {fmt(best['payback'])} years." if best["payback"] else "."),
        kpis=[Kpi(key="heat_mw", label="Heat recovered", value=q, unit="MW"), Kpi(key="area_m2", label="Exchanger area", value=area, unit="m2"), Kpi(key="lmtd", label="Mean temperature difference", value=lmtd, unit="K"), Kpi(key="effectiveness", label="Effectiveness", value=None if eff is None else 100 * float(eff), unit="%"), Kpi(key="income_m", label="Income in a year", value=best["income"], unit="£m"), Kpi(key="payback", label="Payback", value=best["payback"], unit="years")],
        tables=[Table(key="options", title="Uses of the heat", columns=cols(("use", "Use"), ("heat", "Useful heat", "MW"), ("power", "Electricity", "MW"), ("income", "Income in a year", "£m"), ("capex", "Investment", "£m"), ("payback", "Payback", "years"), ("carbon", "Carbon avoided", "ktCO2e")), rows=rows)],
        checks=checks.items, assumptions=["Specific heat of the waste gas: 1.08 kJ/kg/K", "Organic Rankine cycle at 45 % and heat pump at 50 % of the ideal cycle", "Recovered heat replaces a gas boiler of 90 % efficiency", "Investment figures are illustrative"], limitations=["Fouling and acid dew point need a check: keep sulphurous gas above 130 °C"],
    )  # fmt: skip


class ChpInput(StudyInput):
    heat_mw: float = Q(20.0, "MW", "Peak heat demand", gt=0, primary=True, hints=("heat", "thermal"))
    power_mw: float = Q(12.0, "MW", "Peak electricity demand", gt=0, hints=("electricity", "electrical", "power"))
    chp_mw: float | None = Q(None, "MW", "Electrical size of the engine (the best size when empty)", ge=0, hints=("chp", "engine", "cogeneration"))
    electric_efficiency: float = P(0.42, "Electrical efficiency", gt=0.1, lt=0.65)
    thermal_efficiency: float = P(0.43, "Thermal efficiency", gt=0.1, lt=0.8)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    electricity_price: float = Q(105.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    store_hours: float = P(3.0, "Heat store, hours of the engine's heat", ge=0, le=48)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("industrial.chp", "Combined heat and power", agent="industrial", input=ChpInput, patterns=(r"\bchp\b", r"combined heat and power", r"co-?generation", r"trigeneration"), examples=("Size a CHP plant for a site with 20 MW heat and 12 MW electricity",))  # fmt: skip
def chp(ctx: Context, p: ChpInput) -> StudyResult:
    """Best size and hourly operation of a cogeneration engine with a heat store against boiler and grid: running hours, primary energy saving, value and emissions."""
    if p.electric_efficiency + p.thermal_efficiency > 0.95:
        raise StudyError("Electrical and thermal efficiency together cannot exceed 95 %")
    hours = np.concatenate([np.arange(168) + d * 24 for d in range(3, 364, 52)]) % 8760
    n, scale = len(hours), 8760 / len(hours)
    weeks = n // 168
    weather = year_weather(2030, 1)
    cold = np.clip(16 - weather.temperature_c, 0, None)
    heat = (0.45 + 0.55 * cold / cold.max()) * (0.9 + 0.1 * demand_shape("industrial", 0.7, 2030, 1))
    heat = (heat / heat.max() * p.heat_mw)[hours]
    load = (demand_shape("industrial", 0.7, 2030, 1) * p.power_mw)[hours]
    price = np.maximum(p.electricity_price * (0.5 + 0.5 * price_shape(2030, 1)), 0)[hours]
    gas = p.gas_price + p.carbon_price * GAS
    boiler_eff = 0.9
    capital = 1000 * 950 * fin.annuity(p.discount_percent / 100, 15)

    def run(size: float | None) -> dict | None:
        m = Programme()
        k = m.var("size", 1, lo=size or 0.0, hi=np.inf if size is None else size, cost=capital)
        e = m.var("e", n, cost=(gas / p.electric_efficiency + 10) * scale)
        b = m.var("b", n, cost=gas / boiler_eff * scale)
        imp, exp = m.var("imp", n, cost=price * scale), m.var("exp", n, cost=-0.6 * price * scale)
        s, dump = m.var("s", n), m.var("dump", n)
        ratio = p.thermal_efficiency / p.electric_efficiency
        m.add([(e, 1), (k, -0.95)], hi=0)
        m.add([(e, 1), (imp, 1), (exp, -1)], load, load)
        prev = np.roll(np.arange(n).reshape(weeks, 168), 1, axis=1).ravel()
        m.add([(e, ratio), (b, 1), (s, -1), (s[prev], 0.998), (dump, -1)], heat, heat)
        m.add([(s, 1), (k, -p.store_hours * ratio)], hi=0)
        q = m.solve()
        return {"cost": q.objective, **{name: q.x[at] for name, at in m.blocks.items()}} if q.ok else None

    got, none = run(p.chp_mw), run(0.0)
    if got is None or none is None:
        raise StudyError("The schedule could not be found")
    size = float(got["size"][0])
    e_mwh, heat_used = float(got["e"].sum()) * scale, float((got["e"] * p.thermal_efficiency / p.electric_efficiency - got["dump"]).sum()) * scale
    fuel = e_mwh / p.electric_efficiency
    pes = 100 * (1 - 1 / (heat_used / fuel / 0.90 + e_mwh / fuel / 0.53)) if fuel > 0 else None
    saving = none["cost"] - got["cost"]
    grid = cat.EMISSION_FACTORS["grid_gb_2026"].value
    emis = lambda r: ((r["e"].sum() / p.electric_efficiency + r["b"].sum() / boiler_eff) * GAS + (r["imp"].sum() - r["exp"].sum()) * grid) * scale / 1000  # noqa: E731
    sizes = np.linspace(0, max(1.8 * size, 1.2 * p.power_mw), 9)
    curve = [run(float(x)) for x in sizes]
    checks = Checks()
    err = float(np.abs(got["e"] + got["imp"] - got["exp"] - load).max())
    checks.add("balance", "Electricity balance in every hour", err < 1e-6 * p.power_mw, f"Largest difference {err:.1e} MW")
    if pes is not None:
        checks.add("pes", "Primary energy saving of 10 % or more", pes >= 10, f"{pes:.1f} % against separate generation at 53 % and 90 %", bad="warning")
    checks.add("carbon", "Emissions fall", emis(got) <= emis(none) + 1e-9, f"{fmt(emis(got))} kt against {fmt(emis(none))} kt a year", bad="warning")
    week = slice(0, 168)
    return StudyResult(
        engine=engine("SciPy with HiGHS", "Linear programme over seven weeks spread across the year", "scipy"),
        summary=(f"The {'best' if p.chp_mw is None else 'chosen'} engine has {fmt(size)} MW of electrical output, runs {fmt(e_mwh / size)} full-load hours a year and saves {gbp(saving / 1e6)}m a year after its capital cost. Emissions go from {fmt(emis(none))} to {fmt(emis(got))} kt a year with the present grid." if size > 0.01 else "No engine pays at these prices: the boiler and the grid are cheaper."),
        kpis=[Kpi(key="size_mw", label="Electrical size", value=size, unit="MW"), Kpi(key="heat_mw", label="Heat output", value=size * p.thermal_efficiency / p.electric_efficiency, unit="MW"), Kpi(key="hours", label="Full-load hours", value=e_mwh / size if size > 0.01 else None, unit="h"), Kpi(key="saving_m", label="Saving in a year", value=saving / 1e6, unit="£m"), Kpi(key="pes", label="Primary energy saving", value=pes, unit="%"), Kpi(key="emission_change_kt", label="Change in emissions", value=emis(got) - emis(none), unit="ktCO2e")],
        charts=[Chart(key="size", title="Yearly cost by engine size", x_label="Electrical size", x_unit="MW", x=sizes, y_label="Cost in a year", y_unit="£m", traces=[Trace(key="c", label="Cost with capital", values=[c["cost"] / 1e6 for c in curve])]), Chart(key="week", title="A January week", x_label="Hour", x=list(range(168)), y_label="Heat", y_unit="MW", traces=[Trace(key="chp", label="Engine", values=got["e"][week] * p.thermal_efficiency / p.electric_efficiency, style="area", stack=True), Trace(key="b", label="Boiler", values=got["b"][week], style="area", stack=True), Trace(key="heat", label="Heat demand", values=heat[week])])],
        checks=checks.items, assumptions=[NOTE, "Engine cost of £950/kW over 15 years, illustrative", "Exports earn 60 % of the import price"], limitations=["Minimum load and starts are left out"],
    )  # fmt: skip


class DriveInput(StudyInput):
    equipment: Literal["pump", "fan", "air_compressor", "refrigeration"] = P("pump", "Equipment")
    motor_mw: float = Q(1.0, "MW", "Motor power at full load", gt=0, le=200, primary=True, hints=("motor", "pump", "fan", "compressor"))
    mean_flow_percent: float = Q(70.0, "%", "Mean flow, share of full flow", gt=10, le=100, hints=("flow", "load"))
    hours: float = P(6500, "Operating hours a year", gt=0, le=8760)
    electricity_price: float = Q(90.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    evaporating_c: float = Q(-10.0, "degC", "Refrigeration: evaporating temperature", ge=-60, le=20, hints=("evaporating",))
    condensing_c: float = Q(35.0, "degC", "Refrigeration: condensing temperature", ge=0, le=70, hints=("condensing",))
    pressure_bar: float = Q(8.0, "bar", "Air: discharge pressure, absolute", gt=1.2, le=40, hints=("air", "discharge"))
    leak_percent: float = Q(25.0, "%", "Air: leakage", ge=0, le=80, hints=("leak", "leakage"))


@study("industrial.drives", "Motors, compressed air and refrigeration", agent="industrial", input=DriveInput, patterns=(r"\bmotors?\b", r"variable[- ]speed|\bvsd\b|inverter drive", r"compressed[- ]air (system|leak)", r"refrigerat\w+|chillers?", r"\bfans?\b|\bpumps?\b"), examples=("How much does a variable speed drive save on a 2 MW pump at 70% flow?",))  # fmt: skip
def drives(ctx: Context, p: DriveInput) -> StudyResult:
    """Energy saving of variable speed for pumps and fans by the affinity laws, of lower pressure and less leakage for compressed air, and of better temperatures for refrigeration."""
    q = p.mean_flow_percent / 100
    checks = Checks()
    rows: list[dict] = []
    charts: list[Chart] = []
    notes = ["Investment figures are illustrative"]
    method = ""
    now = p.motor_mw * p.hours
    if p.equipment in ("pump", "fan"):
        static = 0.35 if p.equipment == "pump" else 0.0
        method = "Affinity laws on a quadratic system curve"
        # Pump curve H = 1.3 - 0.3 q²; efficiency peaks at full flow. Throttling follows the pump curve, speed control the system curve.
        eta = lambda x: 1 - 0.65 * (1 - x) ** 2  # noqa: E731
        throttle = lambda x: x * (1.3 - 0.3 * x * x) / eta(x)  # noqa: E731

        def speed(x: float) -> float:
            head = static + (1 - static) * x * x
            # Speed n solves 1.3 n² - 0.3 x² = head; the efficiency belongs to x / n.
            n = np.sqrt((head + 0.3 * x * x) / 1.3)
            return x * head / eta(x / n) / (0.97 - 0.02 * (1 - x))

        before, after = p.motor_mw * throttle(q) * p.hours, p.motor_mw * speed(q) * p.hours
        now = before
        rows = [{"case": "Throttled at constant speed", "energy": before, "cost": before * p.electricity_price / 1e3, "capex": 0.0}, {"case": "Variable speed", "energy": after, "cost": after * p.electricity_price / 1e3, "capex": 110 * p.motor_mw}]
        x = np.linspace(0.3, 1.0, 15)
        charts = [Chart(key="curve", title="Power by flow", x_label="Flow", x_unit="%", x=100 * x, y_label="Power", y_unit="MW", traces=[Trace(key="t", label="Throttled", values=[p.motor_mw * throttle(v) for v in x]), Trace(key="s", label="Variable speed", values=[p.motor_mw * speed(v) for v in x])])]
        checks.add("cube", "Without static head the power follows the cube of the flow", abs((0.5 * 0.25) / eta(0.5 / np.sqrt(0.25)) - 0.125) < 1e-9, "Affinity law at half flow")
        notes.append(f"Static head of {100 * static:.0f} % of the head at full flow")
    elif p.equipment == "air_compressor":
        from CoolProp.CoolProp import PropsSI

        method = "Isentropic compression with real-gas properties of air"

        def work(bar: float) -> float:  # kWh/kg at 70 % isentropic efficiency with intercooling to 35 degC above 4 bar.
            stages = 1 if bar <= 4 else 2
            ratio, total, pin, tin = bar ** (1 / stages), 0.0, 1.0, 293.15
            for _ in range(stages):
                h, s = PropsSI("H", "P", pin * 1e5, "T", tin, "Air"), PropsSI("S", "P", pin * 1e5, "T", tin, "Air")
                total += (PropsSI("H", "P", pin * ratio * 1e5, "S", s, "Air") - h) / 0.70
                pin, tin = pin * ratio, 308.15
            return total / 3.6e6

        base = p.motor_mw * q * p.hours
        now = base
        lower = max(p.pressure_bar - 1, 1.3)
        fix = p.leak_percent / 100
        better = (1 - fix) / (1 - min(fix, 0.08))
        cut_p = work(lower) / work(p.pressure_bar)
        rows = [{"case": "Now", "energy": base, "capex": 0.0}, {"case": "Pressure 1 bar lower", "energy": base * cut_p, "capex": 5.0}, {"case": "Leakage cut to 8 %", "energy": base * better, "capex": 25 * p.motor_mw}, {"case": "Both measures", "energy": base * better * cut_p, "capex": 5 + 25 * p.motor_mw}]
        for r in rows:
            r["cost"] = r["energy"] * p.electricity_price / 1e3
        notes.append(f"Specific work of {1000 * work(p.pressure_bar) * 1.204:.0f} Wh for a cubic metre of free air at {fmt(p.pressure_bar)} bar")
        checks.add("work", "Specific work in the range of real machines", 0.05 < work(p.pressure_bar) * 1.204 < 0.25, f"{work(p.pressure_bar) * 1.204:.3f} kWh/m³", bad="warning")
    else:
        from CoolProp.CoolProp import PropsSI

        if p.condensing_c <= p.evaporating_c + 5:
            raise StudyError("The condensing temperature must be well above the evaporating temperature")
        method = "Vapour-compression cycle with ammonia"

        def cop(te: float, tc: float) -> float:
            f = "Ammonia"
            pe, pc = PropsSI("P", "T", te + 273.15, "Q", 1, f), PropsSI("P", "T", tc + 273.15, "Q", 0, f)
            h1, s1 = PropsSI("H", "P", pe, "Q", 1, f), PropsSI("S", "P", pe, "Q", 1, f)
            h2 = h1 + (PropsSI("H", "P", pc, "S", s1, f) - h1) / 0.72
            return float((h1 - PropsSI("H", "P", pc, "Q", 0, f)) / (h2 - h1))

        base = p.motor_mw * q * p.hours
        now = base
        c0 = cop(p.evaporating_c, p.condensing_c)
        cases = [("Now", p.evaporating_c, p.condensing_c, 0.0), ("Condensing 5 K lower", p.evaporating_c, p.condensing_c - 5, 40 * p.motor_mw), ("Evaporating 3 K higher", p.evaporating_c + 3, p.condensing_c, 10.0), ("Both measures", p.evaporating_c + 3, p.condensing_c - 5, 10 + 40 * p.motor_mw)]
        rows = [{"case": k, "cop": cop(a, b), "energy": base * c0 / cop(a, b), "cost": base * c0 / cop(a, b) * p.electricity_price / 1e3, "capex": c} for k, a, b, c in cases]
        carnot = (p.evaporating_c + 273.15) / (p.condensing_c - p.evaporating_c)
        checks.add("carnot", "Below the Carnot limit", c0 < carnot, f"{c0:.2f} against {carnot:.2f}")
    for r in rows:
        r["saving"] = rows[0]["cost"] - r["cost"]
        r["payback"] = r["capex"] / r["saving"] if r["saving"] > 0 else None
    best = min(rows, key=lambda r: r["energy"])
    return StudyResult(
        engine=engine("CoolProp with genii-energy" if p.equipment in ("air_compressor", "refrigeration") else "genii-energy industrial", method), summary=f"The {p.equipment.replace('_', ' ')} uses {fmt(now)} MWh a year. With {best['case'][0].lower() + best['case'][1:]} it needs {fmt(best['energy'])} MWh, which saves {gbp(best['saving'])}k a year" + (f", paid back in {fmt(best['payback'])} years." if best["payback"] else "."),
        kpis=[Kpi(key="energy_mwh", label="Energy in a year now", value=now, unit="MWh"), Kpi(key="after_mwh", label="Energy after the measure", value=best["energy"], unit="MWh"), Kpi(key="saving_percent", label="Saving", value=100 * (1 - best["energy"] / now), unit="%"), Kpi(key="saving_k", label="Saving in a year", value=best["saving"], unit="£k"), Kpi(key="payback", label="Payback", value=best["payback"], unit="years")],
        tables=[Table(key="cases", title="Cases", columns=cols(("case", "Case"), *([("cop", "Performance")] if p.equipment == "refrigeration" else []), ("energy", "Energy", "MWh"), ("cost", "Cost", "£k"), ("saving", "Saving", "£k"), ("capex", "Investment", "£k"), ("payback", "Payback", "years")), rows=rows)],
        charts=charts, checks=checks.items, assumptions=notes,
    )  # fmt: skip


class HeatNetworkInput(StudyInput):
    heat_mw: float = Q(30.0, "MW", "Peak heat demand", gt=0, primary=True, hints=("heat", "demand"))
    trench_km: float = Q(12.0, "km", "Trench length", gt=0, primary=True)
    supply_c: float = Q(80.0, "degC", "Supply temperature", gt=30, le=150, hints=("supply", "flow"))
    return_c: float = Q(50.0, "degC", "Return temperature", gt=10, hints=("return",))
    load_factor: float = P(0.32, "Mean over peak heat demand", gt=0.05, le=1)
    source_c: float = Q(10.0, "degC", "Heat pump source temperature", ge=-10, le=60, hints=("source", "river"))
    electricity_price: float = Q(90.0, "GBP/MWh", "Electricity price", ge=0, hints=("electricity",))
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    discount_percent: float = Q(6.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("industrial.heat_network", "District heating network", agent="industrial", input=HeatNetworkInput, patterns=(r"district (heat\w*|energy)", r"heat network", r"heating network"), examples=("Design a district heating network for 30 MW with 12 km of trench",))  # fmt: skip
def heat_network(ctx: Context, p: HeatNetworkInput) -> StudyResult:
    """Pipe size, pressure drop, pumping and heat loss of a district heating network, and the cost of heat from gas boilers, cogeneration-free heat pumps or both."""
    if p.return_c >= p.supply_c:
        raise StudyError("The return must be cooler than the supply")
    dt = p.supply_c - p.return_c
    rho, mu = water("D", "P", 1e6, "T", (p.supply_c + p.return_c) / 2 + 273.15), water("V", "P", 1e6, "T", (p.supply_c + p.return_c) / 2 + 273.15)
    m = p.heat_mw * 1e6 / (4186 * dt)
    dn = [50, 65, 80, 100, 125, 150, 200, 250, 300, 350, 400, 450, 500, 600, 700, 800]

    def drop(flow: float, d: float) -> tuple[float, float]:
        from genii_energy.engines.hydrogen.gas import friction_factor

        v = flow / rho / (np.pi * d * d / 4)
        return friction_factor(rho * v * d / mu, 5e-5 / d) * rho * v * v / 2 / d, v

    # A main that tapers: four sections with a falling share of the flow; at most 150 Pa/m.
    sections, total_drop, loss_kw, capex = [], 0.0, 0.0, 0.0
    ground = 10.0
    for share, part in ((1.0, 0.15), (0.6, 0.20), (0.25, 0.30), (0.06, 0.35)):
        flow = m * share
        d = next((x for x in dn if drop(flow, x / 1000)[0] <= 150), dn[-1])
        pa, v = drop(flow, d / 1000)
        km = part * p.trench_km
        k_pair = 2 * np.pi * 0.027 / np.log((d / 1000 + 0.12) / (d / 1000)) * 0.95  # W/m/K for each pipe
        q = k_pair * ((p.supply_c - ground) + (p.return_c - ground)) * km
        total_drop += 2 * pa * km * 1000 * 1.1
        loss_kw += q
        cost = (350 + 3.2 * d) * km * 1000 / 1e6
        capex += cost
        sections.append({"section": f"{100 * share:.0f} % of the flow", "dn": d, "km": km, "velocity": v, "gradient": pa, "loss": q, "cost": cost})
    pump_kw = m / rho * (total_drop + 1.0e5) / 0.72 / 1000
    delivered = p.heat_mw * 8760 * p.load_factor
    loss = loss_kw / 1000 * 8760
    made = delivered + loss
    lift = (p.supply_c - p.source_c) + 8
    cop = 0.48 * (p.supply_c + 273.15) / lift
    pump_mwh = pump_kw / 1000 * 8760 * 0.45
    r = p.discount_percent / 100
    net_year = capex * 1e6 * (fin.annuity(r, 40) + 0.01) + pump_mwh * p.electricity_price
    grid = cat.EMISSION_FACTORS["grid_gb_2026"].value
    gas_unit = (p.gas_price + p.carbon_price * GAS) / 0.92
    rows = []
    for name, share in (("Gas boilers", 0.0), ("Heat pump and gas peak boilers", 0.9), ("Heat pump only", 1.0)):
        size = {0.0: 0.0, 0.9: 0.45, 1.0: 1.0}[share] * p.heat_mw
        fuel = made * (1 - share) * gas_unit + made * share / cop * p.electricity_price
        plant = size * 1000 * 750 * (fin.annuity(r, 20) + 0.02) + (p.heat_mw * 1000 * 70 * (fin.annuity(r, 20) + 0.02) if share < 1 else 0)
        rows.append({"source": name, "cost": (fuel + plant + net_year) / delivered, "energy": fuel / delivered, "plant": plant / delivered, "network": net_year / delivered, "emissions": 1e6 * (made * (1 - share) / 0.92 * GAS + (made * share / cop + pump_mwh) * grid) / delivered / 1000})
    best = min(rows, key=lambda x: x["cost"])
    checks = Checks()
    checks.limit("loss", "Heat loss below 20 % of production", 100 * loss / made, 20, "%", warn=15)
    checks.limit("velocity", "Water velocity", max(s["velocity"] for s in sections), 3.5, "m/s", warn=3.0)
    checks.add("density", "Enough heat for each metre of trench", delivered / (p.trench_km * 1000) > 2, f"{delivered / (p.trench_km * 1000):.1f} MWh/m a year; below 2 is rarely economic", bad="warning")
    return StudyResult(
        engine=engine("CoolProp with genii-energy", "Darcy friction, steady heat loss of buried pre-insulated pipes", "CoolProp"), summary=f"The network needs a main of {sections[0]['dn']} mm and costs {gbp(capex)}m. It loses {100 * loss / made:.1f} % of its heat and {fmt(pump_kw)} kW drive the pumps at peak. The cheapest heat comes from {low(best['source'])} at {gbp(best['cost'])}/MWh.",
        kpis=[Kpi(key="main_mm", label="Diameter of the main", value=sections[0]["dn"], unit="mm"), Kpi(key="flow_kg_s", label="Water flow at peak", value=m, unit="kg/s"), Kpi(key="loss_percent", label="Heat loss", value=100 * loss / made, unit="%"), Kpi(key="pump_kw", label="Pump power at peak", value=pump_kw, unit="kW"), Kpi(key="capex_m", label="Cost of the network", value=capex, unit="£m"), Kpi(key="cop", label="Heat pump performance", value=cop, unit="ratio"), Kpi(key="heat_cost", label="Cost of heat", value=best["cost"], unit="GBP/MWh")],
        tables=[Table(key="pipes", title="Pipes", columns=cols(("section", "Section"), ("dn", "Diameter", "mm"), ("km", "Trench", "km"), ("velocity", "Velocity", "m/s"), ("gradient", "Pressure gradient", "Pa/m"), ("loss", "Heat loss", "kW"), ("cost", "Cost", "£m")), rows=sections), Table(key="sources", title="Cost of heat", columns=cols(("source", "Source"), ("cost", "Total", "GBP/MWh"), ("energy", "Energy", "GBP/MWh"), ("plant", "Plant", "GBP/MWh"), ("network", "Network", "GBP/MWh"), ("emissions", "Emissions", "kgCO2e/MWh")), rows=rows)],
        checks=checks.items, assumptions=["Pre-insulated pipes with 60 mm of foam, ground at 10 °C", "Heat pump at 48 % of the ideal cycle, £750/kW; pipes at £350 + £3.2 per mm for each metre; illustrative"], limitations=["A branching network drawn as four sections, not a map"],
    )  # fmt: skip
