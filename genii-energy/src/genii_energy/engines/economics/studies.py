"""Project economics: cash flows, levelised cost, returns, break-even and sensitivity."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy.optimize import brentq

from genii_energy import catalogue as cat
from genii_energy.engines import finance as fin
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
    study,
)

Tech = Literal["wind_offshore", "wind_onshore", "solar_pv", "nuclear", "ccgt", "ocgt", "biomass", "hydro", "tidal", "wave", "geothermal", "csp", "coal", "chp", "gas_engine", "hydrogen_turbine", "waste_to_energy"]


@dataclass
class Case:
    """Everything a cash flow needs. Amounts in GBP, energy in MWh."""

    p_mw: float
    capex_kw: float
    fixed_kw: float
    variable: float
    fuel: float
    carbon: float
    capacity_factor: float
    life: int
    build: int
    decommission_kw: float
    rate: float
    price: float
    capacity_payment_kw: float = 0.0
    ancillary_kw: float = 0.0
    connection_m: float = 0.0
    replacement_share: float = 0.0
    degradation: float = 0.0
    tax: float = 0.0
    subsidy_mwh: float = 0.0

    def energy(self) -> np.ndarray:
        years = np.arange(self.life)
        return self.p_mw * 8760 * self.capacity_factor * (1 - self.degradation) ** years

    def flows(self) -> dict[str, np.ndarray]:
        """Yearly amounts from the first year of construction. Costs are negative."""
        n = self.build + self.life + 1
        e = np.zeros(n)
        e[self.build : self.build + self.life] = self.energy()
        on = np.zeros(n)
        on[self.build : self.build + self.life] = 1
        capex = np.zeros(n)
        capex[: max(self.build, 1)] = -(self.p_mw * 1000 * self.capex_kw + self.connection_m * 1e6) / max(self.build, 1)
        swap = np.zeros(n)
        if self.replacement_share and self.life >= 20:
            swap[self.build + self.life // 2] = -self.replacement_share * self.p_mw * 1000 * self.capex_kw
        end = np.zeros(n)
        end[self.build + self.life] = -self.p_mw * 1000 * self.decommission_kw
        rows = {
            "Construction": capex, "Fixed operation": -on * self.p_mw * 1000 * self.fixed_kw, "Variable operation": -e * self.variable, "Fuel": -e * self.fuel, "Carbon": -e * self.carbon,
            "Replacement": swap, "Decommissioning": end, "Energy sales": e * self.price, "Capacity and ancillary payments": on * self.p_mw * 1000 * (self.capacity_payment_kw + self.ancillary_kw), "Support payments": e * self.subsidy_mwh,
        }  # fmt: skip
        if self.tax:
            running = sum(v for k, v in rows.items() if k not in ("Construction",))
            allowance = np.zeros(n)
            allowance[self.build : self.build + self.life] = -capex.sum() / self.life
            rows["Tax"] = -np.maximum(running - allowance, 0) * self.tax
        self._energy = e
        return {k: v for k, v in rows.items() if np.abs(v).max() > 1e-9}

    def lcoe(self) -> float:
        rows = self.flows()
        income = ("Energy sales", "Capacity and ancillary payments", "Support payments", "Tax")
        costs = -sum(v for k, v in rows.items() if k not in income)
        return fin.levelised(self.rate, costs, self._energy)

    def parts(self) -> dict[str, float]:
        rows = self.flows()
        pv = fin.npv(self.rate, self._energy)
        return {k: -fin.npv(self.rate, v) / pv for k, v in rows.items() if k not in ("Energy sales", "Capacity and ancillary payments", "Support payments", "Tax")}

    def net(self) -> np.ndarray:
        return sum(self.flows().values())

    def npv(self) -> float:
        return fin.npv(self.rate, self.net())


def case_for(tech: str, p_mw: float, rate: float, price: float, carbon_price: float = 60.0, fuel_price: float | None = None, **changes) -> Case:
    t = cat.GENERATION[tech]
    fuel = cat.FUELS[t.fuel]
    cost = fuel.price_gbp_per_mwh if fuel_price is None else fuel_price
    base = dict(p_mw=p_mw, capex_kw=t.capex_gbp_per_kw, fixed_kw=t.fixed_opex_gbp_per_kw_year, variable=t.variable_opex_gbp_per_mwh, fuel=cost / t.efficiency if t.fuel != "none" else 0.0, carbon=carbon_price * fuel.emission_t_per_mwh / t.efficiency, capacity_factor=t.capacity_factor, life=t.life_years, build=t.build_years, decommission_kw=t.decommissioning_gbp_per_kw, rate=rate, price=price, degradation=0.005 if tech == "solar_pv" else 0.0)
    return Case(**(base | {k: v for k, v in changes.items() if v is not None}))


class ProjectInput(StudyInput):
    technology: Tech = P("wind_offshore", "Technology")
    p_max_mw: float = Q(500.0, "MW", "Installed capacity", gt=0, primary=True)
    price: float = Q(75.0, "GBP/MWh", "Price of the energy sold", primary=True, hints=("price", "strike", "electricity", "sell"))
    capex_gbp_per_kw: float | None = Q(None, "GBP/kW", "Construction cost (catalogue when empty)", gt=0, primary=True)
    fixed_opex_gbp_per_kw: float | None = P(None, "Fixed operating cost, £/kW a year (catalogue when empty)", ge=0, advanced=True)
    capacity_factor_percent: float | None = Q(None, "%", "Capacity factor (catalogue when empty)", gt=0, le=100, hints=("capacity factor", "load factor"))
    life_years: int | None = P(None, "Life in years (catalogue when empty)", ge=1, le=100)
    discount_percent: float | None = Q(None, "%", "Discount rate (from the financing when empty)", ge=0, le=40, hints=("discount", "interest", "wacc", "hurdle"))
    debt_percent: float = Q(60.0, "%", "Share of debt", ge=0, le=95, hints=("debt", "gearing"))
    debt_rate_percent: float = Q(5.5, "%", "Interest on debt", ge=0, le=30, hints=("interest", "loan"))
    equity_return_percent: float = Q(11.0, "%", "Return on equity", ge=0, le=50, hints=("equity",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    fuel_price: float | None = Q(None, "GBP/MWh", "Fuel price (catalogue when empty)", hints=("fuel", "gas"))
    capacity_payment: float = P(0.0, "Capacity payment, £/kW a year", ge=0)
    ancillary_payment: float = P(0.0, "Ancillary service income, £/kW a year", ge=0)
    connection_cost_m: float = P(0.0, "Connection cost, £m", ge=0)
    replacement_share: float = P(0.0, "Major replacement at half life, share of construction cost", ge=0, le=1, advanced=True)
    tax_percent: float = Q(0.0, "%", "Tax on profit", ge=0, le=60, hints=("tax",))


def spider(case: Case, base: float, value, specs: list[tuple[str, str, float, float]]) -> list[dict]:
    """Change one input at a time. `specs` holds (label, field, low factor, high factor)."""
    from dataclasses import replace

    out = []
    for label, field, lo, hi in specs:
        now = getattr(case, field)
        if now == 0:
            continue
        cases = [replace(case, **{field: type(now)(round(now * f) if isinstance(now, int) else now * f)}) for f in (lo, hi)]
        low, high = value(cases[0]), value(cases[1])
        out.append({"input": label, "low_input": getattr(cases[0], field), "high_input": getattr(cases[1], field), "low": low, "high": high, "swing": abs(high - low), "change_low": low - base, "change_high": high - base})
    return sorted(out, key=lambda x: -x["swing"])


SPECS = [("Construction cost ±20 %", "capex_kw", 0.8, 1.2), ("Capacity factor ±10 %", "capacity_factor", 0.9, 1.1), ("Discount rate ±25 %", "rate", 0.75, 1.25), ("Fuel cost ±30 %", "fuel", 0.7, 1.3), ("Carbon cost ±50 %", "carbon", 0.5, 1.5), ("Fixed operating cost ±20 %", "fixed_kw", 0.8, 1.2), ("Life ±20 %", "life", 0.8, 1.2)]  # fmt: skip


@study("economics.project", "Project economics", agent="planning", input=ProjectInput,
       patterns=(r"\b(npv|irr|lcoe|wacc)\b", r"payback", r"(economics|business case|financial (case|model)|cash ?flow|profitab\w+|investment case|return on investment) ?(of|for)?", r"levelised cost", r"break[- ]?even", r"(cost|worth) of (building|a) .*(wind|solar|nuclear|gas|plant)"),
       examples=("What is the IRR of a 500 MW offshore wind farm at £75/MWh?", "Calculate the LCOE of a 50 MW solar farm at 6% discount rate"))  # fmt: skip
def project(ctx: Context, p: ProjectInput) -> StudyResult:
    """Cash flow of a generation project from construction to decommissioning: levelised cost, present value, internal rate of return, payback, break-even price, financing cost and sensitivity."""
    t = cat.GENERATION[p.technology]
    wacc = fin.wacc(p.debt_percent / 100, p.debt_rate_percent / 100, p.equity_return_percent / 100, p.tax_percent / 100)
    rate = p.discount_percent / 100 if p.discount_percent is not None else wacc
    c = case_for(p.technology, p.p_max_mw, rate, p.price, p.carbon_price, p.fuel_price, capex_kw=p.capex_gbp_per_kw, fixed_kw=p.fixed_opex_gbp_per_kw, capacity_factor=None if p.capacity_factor_percent is None else p.capacity_factor_percent / 100, life=p.life_years, capacity_payment_kw=p.capacity_payment, ancillary_kw=p.ancillary_payment, connection_m=p.connection_cost_m, replacement_share=p.replacement_share, tax=p.tax_percent / 100)
    flows, net = c.flows(), c.net()
    lcoe, value, irr, back = c.lcoe(), c.npv(), fin.irr(net), fin.payback(net)
    from dataclasses import replace

    def worth(price: float) -> float:
        return replace(c, price=price).npv()

    even = brentq(worth, -1000, 5000) if worth(-1000) < 0 < worth(5000) else None
    sens = spider(c, value / 1e6, lambda x: x.npv() / 1e6, [*SPECS, ("Electricity price ±20 %", "price", 0.8, 1.2)])
    years = list(range(-c.build, c.life + 1))
    parts = c.parts()
    checks = Checks()
    if even is not None:
        checks.add("even", "Present value is zero at the break-even price", abs(worth(even)) < 1e-3 * max(abs(value), 1e3), f"{gbp(even)}/MWh")
    if irr is not None:
        checks.add("irr", "Present value is zero at the internal rate of return", abs(fin.npv(irr, net)) < 1e-6 * abs(net).sum(), f"{100 * irr:.2f} %")
    checks.add("parts", "Parts of the levelised cost add up", abs(sum(parts.values()) - lcoe) < 1e-6 * lcoe, f"{gbp(lcoe)}/MWh")
    checks.add("value", "The project earns its cost of capital", value >= 0, f"Present value {gbp(value / 1e6)}m at {100 * rate:.1f} %", bad="warning")
    total = -c.flows()["Construction"].sum()
    return StudyResult(
        title=f"Economics of {t.label.lower()}", engine=engine("genii-energy economics", "Discounted cash flow in real terms, yearly"),
        summary=f"{fmt(p.p_max_mw)} MW of {t.label.lower()} costs {gbp(total / 1e6)}m to build and has a levelised cost of {gbp(lcoe)}/MWh at a discount rate of {100 * rate:.1f} %. Selling at {gbp(p.price)}/MWh gives a present value of {gbp(value / 1e6)}m" + (f" and an internal rate of return of {100 * irr:.1f} %" if irr is not None else "") + (f", paid back {fmt(back)} years after the start of construction." if back is not None else "; the investment is not paid back."),
        kpis=[Kpi(key="lcoe", label="Levelised cost of energy", value=lcoe, unit="GBP/MWh"), Kpi(key="npv_m", label="Net present value", value=value / 1e6, unit="£m", tone="good" if value >= 0 else "critical"), Kpi(key="irr_percent", label="Internal rate of return", value=None if irr is None else 100 * irr, unit="%"), Kpi(key="payback_years", label="Payback", value=back, unit="years"), Kpi(key="break_even", label="Break-even price", value=even, unit="GBP/MWh"), Kpi(key="capex_m", label="Construction cost", value=total / 1e6, unit="£m"), Kpi(key="wacc_percent", label="Cost of capital", value=100 * rate, unit="%"), Kpi(key="energy_gwh", label="Energy in the first year", value=float(c.energy()[0]) / 1000, unit="GWh")],
        tables=[Table(key="parts", title="Levelised cost by part", columns=cols(("part", "Part"), ("cost", "Cost", "GBP/MWh")), rows=[{"part": k, "cost": v} for k, v in parts.items()]), Table(key="sensitivity", title="Sensitivity of the present value", columns=cols(("input", "Input"), ("low", "Low case", "£m"), ("high", "High case", "£m"), ("swing", "Difference", "£m")), rows=sens),
                Table(key="cash", title="Cash flow", columns=cols(("year", "Year"), *[(k.lower().replace(" ", "_"), k, "£m") for k in flows], ("net", "Net", "£m"), ("total", "Total so far", "£m")), rows=[{"year": y, **{k.lower().replace(" ", "_"): v[i] / 1e6 for k, v in flows.items()}, "net": net[i] / 1e6, "total": net[: i + 1].sum() / 1e6} for i, y in enumerate(years)])],
        charts=[Chart(key="cash", title="Cumulative cash flow", x_label="Year of operation", x=years, y_label="Total", y_unit="£m", traces=[Trace(key="total", label="Without discounting", values=np.cumsum(net) / 1e6), Trace(key="pv", label="Discounted", values=np.cumsum(net / (1 + rate) ** np.arange(len(net))) / 1e6)], limits=[{"value": 0, "label": "Paid back"}]),
                Chart(key="tornado", title="Sensitivity of the present value", x_label="Input", x=[s["input"] for s in sens], y_label="Change in present value", y_unit="£m", traces=[Trace(key="low", label="Low case", values=[s["change_low"] for s in sens], style="bar"), Trace(key="high", label="High case", values=[s["change_high"] for s in sens], style="bar")])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}", "Real terms without inflation", "Construction cost is spread evenly over the years of construction", f"Discount rate {'given' if p.discount_percent is not None else 'from the financing'}"], limitations=["A yearly model for early decisions. GENII FINANCE is the place for debt schedules and tax structure"], data={"net_m": net / 1e6},
    )  # fmt: skip


class CompareInput(StudyInput):
    technologies: list[Tech] = P(["nuclear", "wind_offshore", "ccgt"], "Technologies", min_length=1, max_length=12)
    p_max_mw: float = Q(1000.0, "MW", "Installed capacity of each", gt=0, primary=True)
    discount_percent: float = Q(7.5, "%", "Discount rate", ge=0, le=40, hints=("discount", "interest", "wacc"))
    price: float = Q(75.0, "GBP/MWh", "Mean electricity price", primary=True)
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    use_capture_prices: bool = P(True, "Value wind and solar at their capture rate in the synthetic market")


@study("economics.compare", "Comparison of generation technologies", agent="planning", input=CompareInput,
       patterns=(r"compare .*(economics|cost|lcoe|nuclear|wind|solar|gas|technolog)", r"(nuclear|wind|solar|gas) (versus|vs\.?|against|compared (to|with)) (nuclear|offshore|onshore|wind|solar|gas)", r"(cheapest|which) (generation|technology|power)"),
       examples=("Compare the economics of nuclear, offshore wind and gas generation",))  # fmt: skip
def compare(ctx: Context, p: CompareInput) -> StudyResult:
    """Levelised cost by part, present value, return, emissions and sensitivity to interest, carbon, gas price and capacity factor for several technologies on the same basis."""
    from dataclasses import replace

    rate = p.discount_percent / 100
    rates = {"wind_offshore": 1.0, "wind_onshore": 1.0, "solar_pv": 1.0}
    if p.use_capture_prices and any(k in rates for k in p.technologies):
        from genii_energy.engines.markets.stack import Fleet, simulate

        m = simulate(Fleet())
        wind, sun = m.capture(m.wind) / float(m.price.mean()), m.capture(m.solar) / float(m.price.mean())
        rates = {"wind_offshore": wind, "wind_onshore": wind, "solar_pv": sun}
    rows, cases = [], {}
    for k in dict.fromkeys(p.technologies):
        t = cat.GENERATION[k]
        gas = p.gas_price if t.fuel == "natural_gas" else None
        c = case_for(k, p.p_max_mw, rate, p.price * rates.get(k, 1.0), p.carbon_price, gas)
        cases[k] = c
        fuel = cat.FUELS[t.fuel]
        life = cat.LIFECYCLE.get(k)
        irr = fin.irr(c.net())
        rows.append({"id": k, "technology": t.label, "lcoe": c.lcoe(), "capex_m": p.p_max_mw * t.capex_gbp_per_kw / 1000, "energy_twh": float(c.energy()[0]) / 1e6, "earned": c.price, "npv_m": c.npv() / 1e6, "irr": None if irr is None else 100 * irr, "direct": 1000 * fuel.emission_t_per_mwh / t.efficiency, "lifecycle": None if life is None else 1000 * life.value, "life": t.life_years, "build": t.build_years, "dispatchable": "Yes" if t.dispatchable else "No"})
    rows.sort(key=lambda x: x["lcoe"])
    order = [r["id"] for r in rows]
    parts = {k: cases[k].parts() for k in order}
    names = [n for n in ("Construction", "Fixed operation", "Variable operation", "Fuel", "Carbon", "Decommissioning") if any(parts[k].get(n) for k in order)]
    grid = [3, 4, 5, 6, 7, 8, 9, 10, 12]
    carbon = [0, 30, 60, 90, 120, 160, 200]
    label = lambda k: cat.GENERATION[k].label  # noqa: E731
    sens = []
    for title, change in (("Discount rate 5 %", lambda c: replace(c, rate=0.05)), ("Discount rate 10 %", lambda c: replace(c, rate=0.10)), ("Construction cost +25 %", lambda c: replace(c, capex_kw=1.25 * c.capex_kw)), ("Capacity factor −15 %", lambda c: replace(c, capacity_factor=0.85 * c.capacity_factor)), ("Fuel +50 %", lambda c: replace(c, fuel=1.5 * c.fuel)), ("Carbon at £120/t", lambda c: replace(c, carbon=c.carbon / max(p.carbon_price, 1e-9) * 120 if p.carbon_price else c.carbon))):
        sens.append({"case": title, **{k: change(cases[k]).lcoe() for k in order}})
    best = rows[0]
    checks = Checks()
    checks.add("parts", "Parts add up to the levelised cost", all(abs(sum(parts[k].values()) - next(r["lcoe"] for r in rows if r["id"] == k)) < 1e-6 for k in order), "For every technology")
    return StudyResult(
        engine=engine("genii-energy economics", "Discounted cash flow in real terms, yearly"),
        summary=f"{best['technology']} has the lowest levelised cost at {gbp(best['lcoe'])}/MWh" + ("; " + ", ".join(f"{r['technology'].lower()} costs {gbp(r['lcoe'])}/MWh" for r in rows[1:]) if len(rows) > 1 else "") + ". " + f"At a mean price of {gbp(p.price)}/MWh, " + ("all of them earn" if all(r["npv_m"] >= 0 for r in rows) else "none of them earns" if all(r["npv_m"] < 0 for r in rows) else ", ".join(r["technology"].lower() for r in rows if r["npv_m"] >= 0) + (" earns" if sum(r["npv_m"] >= 0 for r in rows) == 1 else " earn")) + f" the {p.discount_percent:g} % cost of capital.",
        kpis=[Kpi(key="best", label="Lowest levelised cost", value=best["technology"]), *[Kpi(key=f"lcoe_{r['id']}", label=r["technology"], value=r["lcoe"], unit="GBP/MWh") for r in rows]],
        tables=[Table(key="technologies", title="Technologies", columns=cols(("technology", "Technology"), ("lcoe", "Levelised cost", "GBP/MWh"), ("earned", "Price earned", "GBP/MWh"), ("npv_m", "Present value", "£m"), ("irr", "Rate of return", "%"), ("capex_m", "Construction", "£m"), ("energy_twh", "Energy in a year", "TWh"), ("direct", "Direct emissions", "gCO2e/kWh"), ("lifecycle", "Lifecycle emissions", "gCO2e/kWh"), ("build", "Construction", "years"), ("life", "Life", "years"), ("dispatchable", "Dispatchable")), rows=rows),
                Table(key="sensitivity", title="Levelised cost under other assumptions", columns=cols(("case", "Case"), *[(k, label(k), "GBP/MWh") for k in order]), rows=sens)],
        charts=[Chart(key="parts", title="Levelised cost by part", x_label="Technology", x=[label(k) for k in order], y_label="Levelised cost", y_unit="GBP/MWh", traces=[Trace(key=n.lower().replace(" ", "_"), label=n, values=[parts[k].get(n, 0.0) for k in order], style="bar", stack=True) for n in names]),
                Chart(key="rate", title="Levelised cost by discount rate", x_label="Discount rate", x_unit="%", x=grid, y_label="Levelised cost", y_unit="GBP/MWh", traces=[Trace(key=k, label=label(k), values=[replace(cases[k], rate=r / 100).lcoe() for r in grid]) for k in order]),
                Chart(key="carbon", title="Levelised cost by carbon price", x_label="Carbon price", x_unit="GBP/tCO2e", x=carbon, y_label="Levelised cost", y_unit="GBP/MWh", traces=[Trace(key=k, label=label(k), values=[replace(cases[k], carbon=c * cat.FUELS[cat.GENERATION[k].fuel].emission_t_per_mwh / cat.GENERATION[k].efficiency).lcoe() for c in carbon]) for k in order])],
        checks=checks.items, assumptions=[cat.ILLUSTRATIVE, "Lifecycle emissions: IPCC AR5 median values", *(["Wind and solar sell at their capture rate in the synthetic market"] if p.use_capture_prices else [])], limitations=["Levelised cost leaves out the value of firm output and the cost of integrating variable output"],
    )  # fmt: skip


class HydrogenEconomicsInput(StudyInput):
    p_max_mw: float = Q(100.0, "MW", "Electrolyser capacity", gt=0, primary=True)
    technology: Literal["pem", "alkaline", "soec"] = P("pem", "Technology")
    full_load_hours: float = P(5000, "Full-load hours a year", gt=0, le=8760)
    electricity_price: float = Q(55.0, "GBP/MWh", "Electricity price", ge=0, primary=True)
    hydrogen_price: float = Q(5.0, "GBP/kg", "Hydrogen price", ge=0, primary=True)
    discount_percent: float = Q(8.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))


@study("economics.hydrogen", "Hydrogen economics and break-even", agent="planning", input=HydrogenEconomicsInput,
       patterns=(r"\blcoh\b", r"(cost|price|economics|break[- ]?even) .*hydrogen", r"hydrogen (cost|price|economics)"), examples=("What electricity price makes hydrogen break even at £4/kg?",))  # fmt: skip
def hydrogen_economics(ctx: Context, p: HydrogenEconomicsInput) -> StudyResult:
    """Levelised cost of electrolytic hydrogen, the electricity price at which it breaks even, and its sensitivity to electricity price and running hours."""
    from genii_energy.engines.hydrogen.production import lcoh_parts

    t, rate = cat.ELECTROLYSERS[p.technology], p.discount_percent / 100

    def cost(price: float, hours: float = p.full_load_hours) -> float:
        return sum(lcoh_parts(t, p.p_max_mw, hours, price, rate).values())

    now = cost(p.electricity_price)
    zero = cost(0.0)
    slope = cost(1.0) - zero
    even = (p.hydrogen_price - zero) / slope
    prices, spans = list(range(0, 121, 10)), [2000, 3000, 4000, 5000, 6000, 7000, 8000]
    grid = [{"hours": h, **{f"p{x}": cost(x, h) for x in (20, 40, 60, 80, 100)}} for h in spans]
    kg = p.p_max_mw * 1000 * p.full_load_hours / t.system_kwh_per_kg
    checks = Checks()
    checks.add("even", "Cost equals the price at break-even", abs(cost(even) - p.hydrogen_price) < 1e-6, f"{gbp(even)}/MWh")
    return StudyResult(
        engine=engine("genii-energy economics", "Discounted cash flow with stack replacement"), summary=f"Hydrogen costs £{now:.2f}/kg at {gbp(p.electricity_price)}/MWh and {fmt(p.full_load_hours)} full-load hours. To sell at £{p.hydrogen_price:.2f}/kg the electricity may cost {gbp(even)}/MWh." if even >= 0 else f"Hydrogen costs £{now:.2f}/kg. At £{p.hydrogen_price:.2f}/kg it does not break even, even with free electricity.",
        kpis=[Kpi(key="lcoh", label="Levelised cost of hydrogen", value=now, unit="GBP/kg"), Kpi(key="break_even_power", label="Break-even electricity price", value=even, unit="GBP/MWh"), Kpi(key="margin_m", label="Margin in a year", value=(p.hydrogen_price - now) * kg / 1e6, unit="£m"), Kpi(key="production_kt", label="Hydrogen in a year", value=kg / 1e6, unit="kt")],
        tables=[Table(key="grid", title="Cost by running hours and electricity price, £/kg", columns=cols(("hours", "Full-load hours"), *[(f"p{x}", f"At £{x}/MWh", "GBP/kg") for x in (20, 40, 60, 80, 100)]), rows=grid)],
        charts=[Chart(key="price", title="Cost by electricity price", x_label="Electricity price", x_unit="GBP/MWh", x=prices, y_label="Hydrogen cost", y_unit="GBP/kg", traces=[Trace(key=str(h), label=f"{h:,} hours", values=[cost(x, h) for x in prices]) for h in (3000, 5000, 8000)], limits=[{"value": p.hydrogen_price, "label": "Hydrogen price"}])],
        checks=checks.items, assumptions=[f"{t.label}: {t.source}"],
    )  # fmt: skip

