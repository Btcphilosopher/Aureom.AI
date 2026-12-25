"""Generation and storage expansion over decades: what to build and when, at the lowest cost, within a carbon limit."""

from __future__ import annotations

from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
from genii_energy.engines.lp import Programme
from genii_energy.engines.markets.stack import Fleet, simulate
from genii_energy.fields import P, Q
from genii_energy.studies.core import (
    Chart,
    Checks,
    Context,
    Kpi,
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

TECHS = ("nuclear", "wind_offshore", "wind_onshore", "solar_pv", "biomass", "ccgt", "ocgt", "hydrogen_turbine")
DERATE = {"nuclear": 0.80, "wind_offshore": 0.10, "wind_onshore": 0.08, "solar_pv": 0.02, "biomass": 0.88, "ccgt": 0.91, "ocgt": 0.95, "hydrogen_turbine": 0.93, "battery": 0.35, "import": 0.60}
ROOM = {"nuclear": 24000, "wind_offshore": 100000, "wind_onshore": 35000, "solar_pv": 90000, "biomass": 4000, "ccgt": 45000, "ocgt": 30000, "hydrogen_turbine": 40000}
"""Largest capacity in a system with 50 GW of peak demand."""
PACE = {"nuclear": 700, "wind_offshore": 5000, "wind_onshore": 2500, "solar_pv": 6000, "biomass": 300, "ccgt": 3000, "ocgt": 3000, "hydrogen_turbine": 2500}
"""Largest build in a year, MW, in the same system."""


def representative_days(count: int, seed: int) -> dict[str, np.ndarray]:
    """Days that stand for a year: cluster centres among real days of the synthetic year, plus the hardest day."""
    from sklearn.cluster import KMeans

    m = simulate(Fleet(seed=seed))
    d, w, s = m.demand / m.demand.max(), m.wind / m.wind.max(), m.solar / m.solar.max()
    days = [x.reshape(365, 24) for x in (d, w, s)]
    features = np.hstack([days[0], 0.8 * days[1], 0.8 * days[2]])
    hardest = int(np.argmax((days[0] - 0.9 * days[1] - 0.3 * days[2]).max(axis=1) + (days[0] - 0.9 * days[1]).mean(axis=1)))
    km = KMeans(count, n_init=4, random_state=seed).fit(features)
    chosen, weight = [], []
    for k in range(count):
        members = np.nonzero(km.labels_ == k)[0]
        middle = members[np.argmin(((features[members] - km.cluster_centers_[k]) ** 2).sum(axis=1))]
        chosen.append(int(middle))
        weight.append(len(members))
    if hardest not in chosen:
        chosen.append(hardest)
        weight.append(1)
        weight[int(np.argmax(weight))] -= 1
    out = {"demand": days[0][chosen], "wind": days[1][chosen], "solar": days[2][chosen]}
    # Keep the yearly means of wind, sun and demand.
    ws = np.array(weight, float)
    for key, full in (("demand", d), ("wind", w), ("solar", s)):
        mean = float((out[key].mean(axis=1) * ws).sum() / ws.sum())
        if key != "demand":
            out[key] = np.clip(out[key] * full.mean() / mean, 0, 1)
    return {**out, "weight": ws, "mean_wind": np.array([m.wind.mean() / m.wind.max()]), "mean_solar": np.array([m.solar.mean() / m.solar.max()])}


class ExpansionInput(StudyInput):
    peak_demand_mw: float | None = Q(None, "MW", "Peak demand now (from the open model, or 50 GW)", gt=0, primary=True, hints=("peak", "demand"))
    growth_percent: float = Q(2.0, "%", "Demand growth a year", ge=-5, le=15, hints=("growth", "grows"))
    horizon_years: Literal[5, 10, 15, 20, 25, 30] = P(20, "Years to plan for", hints=("horizon", "years"))
    carbon_now: float = Q(130.0, "gCO2e/kWh", "Carbon intensity now", ge=0, hints=("now", "today"))
    carbon_target: float = Q(15.0, "gCO2e/kWh", "Carbon intensity at the end", ge=0, hints=("target", "limit"))
    reserve_margin_percent: float = Q(8.0, "%", "De-rated capacity above the peak", ge=0, le=60, hints=("margin", "reserve"))
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price now, rising by £4 a year", ge=0, primary=True)
    discount_percent: float = Q(6.0, "%", "Discount rate", ge=0, le=20, hints=("discount",))
    from_model: bool = P(True, "Start from the plant in the open model when there is one")
    sensitivities: bool = P(True, "Also solve with other growth, gas price, interest and without the carbon limit")
    seed: int = P(1, "Synthetic weather", ge=0, advanced=True)


def existing_fleet(ctx: Context, p: ExpansionInput) -> tuple[dict[str, float], float, float, str]:
    from genii_energy.model.components import (
        DistributionNetwork,
        ExternalGrid,
        Generator,
        HvdcLink,
        Load,
        SolarFarm,
        Storage,
        WindFarm,
    )

    s = ctx.open_model
    if p.from_model and s is not None and any(s.of(Generator, WindFarm, SolarFarm)) and any(s.of(Load, DistributionNetwork)):
        ctx.uses(s)
        have = dict.fromkeys((*TECHS, "battery", "import"), 0.0)
        for g in s.of(Generator):
            if not g.condenser:
                have[g.technology if g.technology in TECHS else "ccgt" if g.fuel == "natural_gas" else "biomass"] += g.p_max_mw
        for w in s.of(WindFarm):
            have["wind_offshore" if w.offshore else "wind_onshore"] += w.p_max_mw
        have["solar_pv"] = sum(x.p_ac_mw for x in s.of(SolarFarm))
        have["battery"] = sum(x.p_discharge_mw for x in s.of(Storage))
        have["import"] = sum(x.import_max_mw or 0 for x in s.of(ExternalGrid)) + sum(h.p_max_mw for h in s.of(HvdcLink) if h.bus_to is None)
        peak = sum(x.p_mw for x in s.of(Load)) + sum(d.p_peak_mw for d in s.of(DistributionNetwork))
        return have, p.peak_demand_mw or peak, peak / 50000, f"The start is the plant of the open model “{s.name}”"
    f = Fleet()
    peak = p.peak_demand_mw or f.peak_demand
    k = peak / f.peak_demand
    have = {"nuclear": f.nuclear * k, "wind_offshore": 15000 * k, "wind_onshore": 15500 * k, "solar_pv": 18000 * k, "biomass": f.biomass * k, "ccgt": 30000 * k, "ocgt": 3000 * k, "hydrogen_turbine": 0.0, "battery": 6000 * k, "import": f.interconnector * k}
    return have, peak, k, "The start is a synthetic fleet of British proportions"


def optimise(p: ExpansionInput, have: dict[str, float], peak: float, scale: float, days: dict[str, np.ndarray], **change) -> dict | None:
    q = p.model_copy(update=change)
    r = q.discount_percent / 100
    span = 5
    stages = list(range(span, q.horizon_years + 1, span))
    d_n = len(days["weight"])
    h = 24 * d_n
    wt = np.repeat(days["weight"], 24)
    shape = days["demand"].ravel()
    avail = {"wind_offshore": np.clip(1.12 * days["wind"].ravel(), 0, 0.95), "wind_onshore": 0.78 * days["wind"].ravel(), "solar_pv": 0.88 * days["solar"].ravel()}
    firm = {"nuclear": 0.86, "biomass": 0.85, "ccgt": 0.92, "ocgt": 0.94, "hydrogen_turbine": 0.93}
    li = cat.STORAGE["lithium_ion"]
    m = Programme()
    builds: dict[tuple[str, int], np.ndarray] = {}
    gen: dict[tuple[str, int], np.ndarray] = {}
    df = [sum((1 + r) ** -(y - k) for k in range(span)) for y in stages]
    keep = lambda key, y: max(0.0, 1 - y / (30 if key in ("nuclear", "import") else 25 if key in ("ccgt", "wind_offshore") else 20)) if key != "import" else 1.0  # noqa: E731
    left = {(t, i): have[t] * keep(t, y) for t in (*TECHS, "battery", "import") for i, y in enumerate(stages)}
    for t in (*TECHS, "battery"):
        g = cat.GENERATION.get(t)
        learn = {"wind_offshore": 0.985, "solar_pv": 0.98, "battery": 0.96, "wind_onshore": 0.992}.get(t, 1.0)
        for i, y in enumerate(stages):
            if t == "battery":
                yearly = 1000 * ((li.capex_gbp_per_kw + 4 * li.capex_gbp_per_kwh) * learn**y * fin.annuity(r, 15) + li.fixed_opex_gbp_per_kw_year)
                top = 4000 * scale * span
            else:
                yearly = 1000 * (g.capex_gbp_per_kw * fin.interest_during_construction(r, g.build_years) * learn**y * fin.annuity(r, g.life_years) + g.fixed_opex_gbp_per_kw_year)
                top = PACE[t] * scale * span if g.build_years <= y else 0.0
            builds[t, i] = m.var(f"b_{t}_{i}", 1, hi=top, cost=yearly * sum(df[i:]))
    for i, y in enumerate(stages):
        load = peak * (1 + q.growth_percent / 100) ** y
        carbon = q.carbon_price + 4 * y
        w = wt * df[i]
        terms, emit = [], []
        for t in TECHS:
            g = cat.GENERATION[t]
            fuel = cat.FUELS[g.fuel]
            price = q.gas_price if g.fuel == "natural_gas" else fuel.price_gbp_per_mwh
            ef = fuel.emission_t_per_mwh / g.efficiency
            cost = (price + carbon * fuel.emission_t_per_mwh) / g.efficiency + g.variable_opex_gbp_per_mwh
            x = m.var(f"g_{t}_{i}", h, cost=cost * w)
            gen[t, i] = x
            share = avail.get(t, np.full(h, firm.get(t, 0.9)))
            earlier = [(builds[t, j], -share) for j in range(i + 1)]
            m.add([(x, 1), *earlier], hi=share * left[t, i])
            m.add([(builds[t, j], 1) for j in range(i + 1)], hi=max(ROOM[t] * scale - left[t, i], 0))
            terms.append((x, 1))
            if ef:
                emit.append((x[None, :], ef * wt))
        imp = m.var(f"imp_{i}", h, hi=0.85 * left["import", i], cost=95 * w)
        uns = m.var(f"uns_{i}", h, cost=6000 * w)
        cut = m.var(f"cut_{i}", h)
        c, d, s = m.var(f"c_{i}", h, cost=0.01 * w), m.var(f"d_{i}", h, cost=6 * w), m.var(f"s_{i}", h)
        bat = [(builds["battery", j], -1.0) for j in range(i + 1)]
        have_b = left["battery", i]
        m.add([(c, 1), *bat], hi=have_b)
        m.add([(d, 1), *bat], hi=have_b)
        m.add([(s, 1), *[(b, 4 * k) for b, k in bat]], hi=4 * have_b)
        prev = np.roll(np.arange(h).reshape(d_n, 24), 1, axis=1).ravel()
        m.add([(s, 1), (s[prev], -1), (c, -0.93), (d, 1 / 0.93)], 0, 0)
        m.add([*terms, (imp, 1), (uns, 1), (cut, -1), (d, 1), (c, -1)], load * shape, load * shape, f"balance_{i}")
        if q.carbon_target < 900:
            cap = q.carbon_now + (q.carbon_target - q.carbon_now) * y / q.horizon_years
            m.add([*emit, (imp[None, :], 0.10 * wt)], hi=cap / 1000 * float((load * shape * wt).sum()))
        derated = [(builds[t, j], DERATE[t]) for t in (*TECHS, "battery") for j in range(i + 1)]
        m.add(derated, lo=load * (1 + q.reserve_margin_percent / 100) - sum(left[t, i] * DERATE[t] for t in (*TECHS, "battery", "import")))
    z = m.solve(time_limit=60)
    if not z.ok:
        return None
    rows = []
    for i, y in enumerate(stages):
        load = peak * (1 + q.growth_percent / 100) ** y
        cap = {t: left[t, i] + sum(float(z.x[builds[t, j]][0]) for j in range(i + 1)) for t in (*TECHS, "battery")}
        energy = {t: float((z.x[gen[t, i]] * wt).sum()) for t in TECHS}
        energy["import"] = float((z.x[m.blocks[f"imp_{i}"]] * wt).sum())
        need = float((load * shape * wt).sum())
        em = sum(energy[t] * cat.FUELS[cat.GENERATION[t].fuel].emission_t_per_mwh / cat.GENERATION[t].efficiency for t in TECHS) + 0.10 * energy["import"]
        dual = z.duals[f"balance_{i}"] / (wt * df[i])
        rows.append({"year": y, "peak": load, "capacity": cap, "built": {t: float(z.x[builds[t, i]][0]) for t in (*TECHS, "battery")}, "energy": energy, "need": need, "intensity": 1e6 * em / need / 1000, "unserved": float((z.x[m.blocks[f"uns_{i}"]] * wt).sum()), "curtailed": float((z.x[m.blocks[f"cut_{i}"]] * wt).sum()), "price": float((dual * shape * wt).sum() / (shape * wt).sum()), "derated": sum(cap[t] * DERATE[t] for t in (*TECHS, "battery")) + left["import", i] * DERATE["import"]})
    invest = 0.0
    for i, y in enumerate(stages):
        for t in (*TECHS, "battery"):
            g = cat.GENERATION.get(t)
            unit = g.capex_gbp_per_kw if g else li.capex_gbp_per_kw + 4 * li.capex_gbp_per_kwh
            learn = {"wind_offshore": 0.985, "solar_pv": 0.98, "battery": 0.96, "wind_onshore": 0.992}.get(t, 1.0)
            invest += rows[i]["built"][t] * 1000 * unit * learn**y
    demand_pv = sum(row["need"] * df[i] for i, row in enumerate(rows))
    return {"rows": rows, "objective": z.objective, "invest": invest, "unit": z.objective / demand_pv, "residual": max(abs(sum(row["energy"].values()) + row["unserved"] - row["curtailed"] - row["need"]) / row["need"] for row in rows)}


LABEL = {**{t: cat.GENERATION[t].label for t in TECHS}, "battery": "Batteries, four hours", "import": "Interconnectors"}


@study("planning.expansion", "Long-term generation and storage plan", agent="planning", input=ExpansionInput, long=True,
       patterns=(r"(generation|capacity) (expansion|planning|mix|plan)", r"(long[- ]term|20[- ]year|30[- ]year|10[- ]year) .*(plan|energy|capacity|generation|system)", r"(what|how much) (should|to) (we )?(build|invest)", r"(net[- ]zero|energy) (transition|plan|strategy|pathway) .*(system|country|national|grid|power)?", r"optimal (mix|portfolio|generation)", r"national energy (planning|plan|strategy)"),
       examples=("Plan the generation mix for the next 20 years with a carbon target of 15 g/kWh",))  # fmt: skip
def expansion(ctx: Context, p: ExpansionInput) -> StudyResult:
    """Cheapest building programme of generation and storage in five-year steps, with hourly operation on representative days, retirement, reserve margin, a falling carbon limit and building rates, and how it changes under other assumptions."""
    have, peak, scale, origin = existing_fleet(ctx, p)
    days = representative_days(8, p.seed)
    got = optimise(p, have, peak, scale, days)
    eng = engine("SciPy with HiGHS", "Linear programme of investment and hourly operation on representative days", "scipy")
    if got is None:
        return StudyResult(status="infeasible", engine=eng, summary="No building programme meets the carbon limit and the reserve margin within the building rates and the room allowed")
    rows = got["rows"]
    keys = [t for t in (*TECHS, "battery") if any(r["capacity"][t] > 1e-3 * r["peak"] for r in rows)]
    built = {t: sum(r["built"][t] for r in rows) for t in keys}
    top = sorted((t for t in keys if built[t] > 1e-3 * peak), key=lambda t: -built[t])
    unit = lambda mw: f"{fmt(mw / 1000)} GW" if peak > 5000 else f"{fmt(mw)} MW"  # noqa: E731
    sens = []
    if p.sensitivities:
        fewer = representative_days(5, p.seed)
        ref = optimise(p, have, peak, scale, fewer)
        for label, change in (("Reference", {}), ("Demand growth 1 % higher", {"growth_percent": p.growth_percent + 1}), ("Gas price 50 % higher", {"gas_price": 1.5 * p.gas_price}), ("Discount rate 3 % higher", {"discount_percent": p.discount_percent + 3}), ("No carbon limit", {"carbon_target": 999.0})):
            z = ref if not change else optimise(p, have, peak, scale, fewer, **change)
            if z is None:
                sens.append({"case": label, "unit": None, "note": "No solution"})
                continue
            last = z["rows"][-1]
            sens.append({"case": label, "unit": z["unit"], "invest": z["invest"] / 1e9, "intensity": last["intensity"], "wind": (last["capacity"]["wind_offshore"] + last["capacity"]["wind_onshore"]) / 1000, "solar": last["capacity"]["solar_pv"] / 1000, "nuclear": last["capacity"]["nuclear"] / 1000, "gas": (last["capacity"]["ccgt"] + last["capacity"]["ocgt"]) / 1000, "battery": last["capacity"]["battery"] / 1000})
    checks = Checks()
    checks.add("balance", "Energy balances on every representative day", got["residual"] < 0.03, f"Largest difference {100 * got['residual']:.2f} % of demand, storage losses included")
    checks.add("served", "All demand is served", all(r["unserved"] < 1e-5 * r["need"] for r in rows), "On the representative days", bad="warning")
    checks.add("margin", "Reserve margin in every step", all(r["derated"] >= r["peak"] * (1 + p.reserve_margin_percent / 100) * (1 - 1e-6) for r in rows), "; ".join(f"year {r['year']}: {100 * (r['derated'] / r['peak'] - 1):.0f} %" for r in rows))
    checks.add("carbon", "Carbon limit at the end", rows[-1]["intensity"] <= p.carbon_target * (1 + 1e-6), f"{fmt(rows[-1]['intensity'])} g/kWh against {fmt(p.carbon_target)}")
    return StudyResult(
        engine=eng, summary=f"The cheapest plan for {p.horizon_years} years builds " + ", ".join(f"{unit(built[t])} of {low(LABEL[t])}" for t in top[:4]) + f". It takes {gbp(got['invest'] / 1e9)}bn of investment, and power costs {gbp(got['unit'])}/MWh on average over the period, without the capital of today's plant. Carbon intensity falls from {fmt(p.carbon_now)} to {fmt(rows[-1]['intensity'])} g/kWh.",
        kpis=[Kpi(key="invest_bn", label="Investment", value=got["invest"] / 1e9, unit="£bn"), Kpi(key="unit_cost", label="Mean cost of supply", value=got["unit"], unit="GBP/MWh"), Kpi(key="intensity", label="Carbon intensity at the end", value=rows[-1]["intensity"], unit="gCO2e/kWh"), Kpi(key="peak_gw", label="Peak demand at the end", value=rows[-1]["peak"] / 1000, unit="GW"), Kpi(key="curtailed", label="Curtailed at the end", value=100 * rows[-1]["curtailed"] / rows[-1]["need"], unit="%")],
        tables=[Table(key="capacity", title="Capacity by year", columns=cols(("tech", "Technology"), ("now", "Now", "MW"), *[(f"y{r['year']}", f"Year {r['year']}", "MW") for r in rows]), rows=[{"tech": LABEL[t], "now": have[t], **{f"y{r['year']}": r["capacity"][t] for r in rows}} for t in keys]),
                Table(key="built", title="Building programme", columns=cols(("tech", "Technology"), *[(f"y{r['year']}", f"Years {r['year'] - 5}–{r['year']}", "MW") for r in rows]), rows=[{"tech": LABEL[t], **{f"y{r['year']}": r["built"][t] for r in rows}} for t in keys]),
                *([Table(key="sensitivity", title="Other assumptions, on fewer days", columns=cols(("case", "Case"), ("unit", "Cost of supply", "GBP/MWh"), ("invest", "Investment", "£bn"), ("intensity", "Intensity at the end", "gCO2e/kWh"), ("wind", "Wind", "GW"), ("solar", "Solar", "GW"), ("nuclear", "Nuclear", "GW"), ("gas", "Gas", "GW"), ("battery", "Batteries", "GW")), rows=sens)] if sens else [])],
        charts=[Chart(key="capacity", title="Capacity", x_label="Year", x=["Now", *[str(r["year"]) for r in rows]], y_label="Capacity", y_unit="GW", traces=[Trace(key=t, label=LABEL[t], values=[have[t] / 1000, *[r["capacity"][t] / 1000 for r in rows]], style="bar", stack=True) for t in keys]),
                Chart(key="energy", title="Generation", x_label="Year", x=[str(r["year"]) for r in rows], y_label="Energy in a year", y_unit="TWh", traces=[Trace(key=t, label=LABEL[t], values=[r["energy"][t] / 1e6 for r in rows], style="bar", stack=True) for t in (*TECHS, "import") if any(r["energy"][t] > 1e-3 * r["need"] for r in rows)]),
                Chart(key="carbon", title="Carbon intensity", x_label="Year", x=[0, *[r["year"] for r in rows]], y_label="Intensity", y_unit="gCO2e/kWh", traces=[Trace(key="c", label="Plan", values=[p.carbon_now, *[r["intensity"] for r in rows]])])],
        checks=checks.items, assumptions=[origin, "Existing plant retires evenly over 20 to 30 years", "Costs of wind, solar and batteries fall by 0.8 to 4 % a year", cat.ILLUSTRATIVE, "De-rating factors and building rates of British size, illustrative"],
        limitations=["Representative days leave out long calm periods; test the plan with a low-wind scenario", "One region without network limits"],
    )  # fmt: skip
