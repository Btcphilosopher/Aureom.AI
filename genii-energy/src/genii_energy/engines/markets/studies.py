"""Clearing, price simulation and price analytics. No study here places or changes an order in a real market."""

from __future__ import annotations

from dataclasses import replace
from typing import Literal

import numpy as np

from genii_energy import catalogue as cat
from genii_energy.engines.grid.operating_point import marginal_cost
from genii_energy.engines.markets.orders import Order, Product, clear, couple, settle
from genii_energy.engines.markets.stack import Fleet, Market, simulate
from genii_energy.fields import P, Q
from genii_energy.model.components import (
    DistributionNetwork,
    ExternalGrid,
    Generator,
    HvdcLink,
    Load,
    SolarFarm,
    WindFarm,
)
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
    study,
)

SYNTHETIC = "Synthetic market of British size for 2030. These are not market prices"
READ_ONLY = "Analysis only: GENII ENERGY never places, changes or settles a real order"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class ClearInput(StudyInput):
    product: Product = P(Product(), "Product", advanced=True)
    orders: list[Order] | None = P(None, "Bids and offers (from the open model when empty)", max_length=2000)
    demand_mw: float | None = Q(None, "MW", "Demand to serve at any price", gt=0, primary=True)
    wind_percent: float = Q(45.0, "%", "Wind output, share of capacity", ge=0, le=100, hints=("wind",))
    solar_percent: float = Q(10.0, "%", "Solar output, share of capacity", ge=0, le=100, hints=("solar",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    pay_as_bid: bool = P(False, "Settle at the price of each order, as in the balancing mechanism", hints=("pay-as-bid",))


@study("markets.clear", "Market auction", agent="markets", input=ClearInput,
       patterns=(r"clear\w* (price|the market|auction)", r"(day[- ]ahead|intraday|balancing|capacity) (market|auction|price)", r"bids? and offers?", r"supply (curve|stack)"), examples=("Clear the day-ahead market for this system with 30% wind",))  # fmt: skip
def clear_market(ctx: Context, p: ClearInput) -> StudyResult:
    """Uniform-price or pay-as-bid auction of one delivery period: clearing price, accepted volume, settlement and welfare. Orders are given or made from the marginal costs of the open model."""
    orders, assumptions = p.orders, [READ_ONLY]
    if not orders:
        system = ctx.model
        orders = [Order(participant=g.name, side="sell", volume_mw=g.p_max_mw * g.availability, price=marginal_cost(g, p.carbon_price)) for g in system.of(Generator) if not g.condenser]
        orders += [Order(participant=w.name, side="sell", volume_mw=max(w.p_max_mw * p.wind_percent / 100, 1e-6), price=0.0) for w in system.of(WindFarm)]
        orders += [Order(participant=s.name, side="sell", volume_mw=max(s.p_ac_mw * p.solar_percent / 100, 1e-6), price=0.0) for s in system.of(SolarFarm)]
        orders += [Order(participant=x.name, side="sell", volume_mw=x.import_max_mw, price=x.price_gbp_per_mwh) for x in system.of(ExternalGrid) if x.import_max_mw]
        orders += [Order(participant=h.name, side="sell", volume_mw=h.p_max_mw, price=h.market_price_gbp_per_mwh) for h in system.of(HvdcLink) if h.bus_to is None]
        need = p.demand_mw or sum(x.p_mw for x in system.of(Load)) + sum(d.p_peak_mw for d in system.of(DistributionNetwork))
        if not orders or not need:
            raise StudyError("The model needs both supply and demand")
        orders.append(Order(participant="Demand", side="buy", volume_mw=need, price=6000.0))
        assumptions.append("Offers equal marginal cost and demand buys at any price up to £6,000/MWh")
    elif p.demand_mw:
        orders = [*orders, Order(participant="Demand", side="buy", volume_mw=p.demand_mw, price=6000.0)]
    r = clear(orders)
    eng = engine("SciPy with HiGHS", "Welfare maximisation as a linear programme", "scipy")
    if r.price is None:
        return StudyResult(status="infeasible", engine=eng, summary="No bid is above any offer: nothing trades")
    money = settle(orders, r, p.product.delivery_hours, p.pay_as_bid)
    sells = sorted((o for o in orders if o.side == "sell"), key=lambda o: o.price)
    buys = sorted((o for o in orders if o.side == "buy"), key=lambda o: -o.price)
    cum = np.cumsum([0, *[o.volume_mw for o in sells]])
    paid = sum(s.cash_gbp for s in money)
    checks = Checks()
    checks.add("balance", "Bought equals sold", abs(sum(s.accepted_mw * (1 if s.side == "sell" else -1) for s in money)) < 1e-6 * max(1, r.volume_mw), f"{fmt(r.volume_mw)} MW")
    wrong = [o.participant for o, v in zip(orders, r.accepted, strict=True) if v > 1e-6 and ((o.side == "sell" and o.price > r.price + 1e-6) or (o.side == "buy" and o.price < r.price - 1e-6))]
    checks.add("rational", "Nobody trades at a loss", not wrong, ", ".join(wrong) or "Every accepted order is at its limit price or better")
    unmet = sum(o.volume_mw - v for o, v in zip(orders, r.accepted, strict=True) if o.side == "buy" and o.price > r.price + 1e-6)
    checks.add("served", "All demand above the price is served", unmet < 1e-6, f"{fmt(unmet)} MW not served")
    marginal = min((o for o, v in zip(orders, r.accepted, strict=True) if o.side == "sell" and v > 1e-6), key=lambda o: -o.price)
    return StudyResult(
        engine=eng, summary=f"{fmt(r.volume_mw)} MW clears at {gbp(r.price)}/MWh, set by {marginal.participant}. " + ("Sellers are paid their own offers." if p.pay_as_bid else "Every seller is paid that price."),
        kpis=[Kpi(key="price", label="Clearing price", value=r.price, unit="GBP/MWh"), Kpi(key="volume_mw", label="Volume", value=r.volume_mw, unit="MW"), Kpi(key="turnover_gbp", label="Paid to sellers", value=sum(s.cash_gbp for s in money if s.side == "sell"), unit="GBP"), Kpi(key="surplus_gbp", label="Producer surplus", value=sum((r.price - o.price) * v for o, v in zip(orders, r.accepted, strict=True) if o.side == "sell") * p.product.delivery_hours if not p.pay_as_bid else 0.0, unit="GBP"), Kpi(key="balance_gbp", label="Settlement residue", value=paid, unit="GBP")],
        tables=[Table(key="settlement", title="Orders and settlement", columns=cols(("participant", "Participant"), ("side", "Side"), ("offer", "Limit price", "GBP/MWh"), ("volume_mw", "Offered", "MW"), ("accepted_mw", "Accepted", "MW"), ("price", "Paid price", "GBP/MWh"), ("cash_gbp", "Cash", "GBP")), rows=[{"participant": o.participant, "side": o.side, "offer": o.price, "volume_mw": o.volume_mw, "accepted_mw": s.accepted_mw, "price": s.price, "cash_gbp": s.cash_gbp} for o, s in sorted(zip(orders, money, strict=True), key=lambda z: (z[0].side == "buy", z[0].price))])],
        charts=[Chart(key="stack", title="Supply curve", x_label="Cumulative volume", x_unit="MW", x=[float(v) for v in np.repeat(cum, 2)[1:-1]], y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="supply", label="Offers", values=[float(v) for v in np.repeat([o.price for o in sells], 2)])], limits=[{"value": r.price, "label": "Clearing price"}], note=f"Demand of {fmt(sum(o.volume_mw for o in buys))} MW")],
        checks=checks.items, assumptions=assumptions, limitations=["No block orders or links between periods"],
    )  # fmt: skip


# --- Price simulation ------------------------------------------------------------------------------------------------


def price_stats(m: Market) -> dict[str, float]:
    p = m.price
    day = p.reshape(-1, 24)
    ordered = np.sort(day, axis=1)
    hour = np.arange(8760) % 24
    peak = (hour >= 7) & (hour < 19) & (m.index.dayofweek.to_numpy() < 5)
    returns = np.diff(day.mean(axis=1))
    return {
        "mean": float(p.mean()), "peak": float(p[peak].mean()), "median": float(np.median(p)), "negative_hours": float((p < 0).sum()),
        "high_hours": float((p > 200).sum()), "std": float(p.std()), "daily_spread": float((ordered[:, -4:].mean(axis=1) - ordered[:, :4].mean(axis=1)).mean()),
        "volatility": float(returns.std() / p.mean() * np.sqrt(365) * 100), "wind_capture": m.capture(m.wind), "solar_capture": m.capture(m.solar),
        "wind_rate": 100 * m.capture(m.wind) / float(p.mean()), "solar_rate": 100 * m.capture(m.solar) / float(p.mean()), "gas_twh": float(m.gas.sum()) / 1e6,
        "emissions_mt": m.emissions_t / 1e6, "curtailed_twh": float(m.curtailed.sum()) / 1e6, "import_twh": float(m.interconnector.sum()) / 1e6, "short_mwh": float(m.short.sum()),
    }  # fmt: skip


LABELS = {
    "mean": ("Mean price", "GBP/MWh"), "peak": ("Weekday daytime price", "GBP/MWh"), "median": ("Median price", "GBP/MWh"), "std": ("Standard deviation", "GBP/MWh"), "daily_spread": ("Spread of the best and worst four hours", "GBP/MWh"),
    "volatility": ("Volatility of daily prices, annual", "%"), "negative_hours": ("Hours with negative prices", "h"), "high_hours": ("Hours above £200/MWh", "h"), "wind_capture": ("Capture price of wind", "GBP/MWh"), "wind_rate": ("Capture rate of wind", "%"),
    "solar_capture": ("Capture price of solar", "GBP/MWh"), "solar_rate": ("Capture rate of solar", "%"), "gas_twh": ("Gas generation", "TWh"), "curtailed_twh": ("Surplus curtailed", "TWh"), "import_twh": ("Net import", "TWh"), "emissions_mt": ("Direct emissions", "MtCO2e"), "short_mwh": ("Demand not served", "MWh"),
}  # fmt: skip


class SimulateInput(StudyInput):
    change: Literal["none", "wind", "solar", "nuclear_outage", "gas_price", "carbon_price", "interconnector", "storage", "demand", "gas_capacity"] = P("none", "Change to test")
    amount: float | None = P(None, "Size: MW for capacity, £/MWh for gas, £/t for carbon, % for demand")
    p_mw: float | None = Q(None, "MW", "Capacity added or lost", gt=0, primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price before the change", ge=0, hints=("gas",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price before the change", ge=0, hints=("carbon",))
    seed: int = P(1, "Synthetic weather series", ge=0, advanced=True)


CHANGES = {
    "wind": ("wind_offshore", 5000, "{} MW more offshore wind"), "solar": ("solar", 5000, "{} MW more solar"), "nuclear_outage": ("nuclear", -2400, "An outage of {} MW of nuclear"), "gas_price": ("gas_price", 15, "Gas at £{}/MWh more"),
    "carbon_price": ("carbon_price", 40, "Carbon at £{}/t more"), "interconnector": ("interconnector", 2000, "{} MW more interconnection"), "storage": ("battery_mw", 5000, "{} MW more batteries of two hours"), "demand": ("peak_demand", 10, "Demand {} % higher"), "gas_capacity": ("ccgt", -4000, "{} MW less gas capacity"),
}  # fmt: skip


@study("markets.simulate", "Price simulation for a year", agent="markets", input=SimulateInput,
       patterns=(r"(higher|lower|rising|falling|doubl\w+) .*(gas|carbon) price", r"(simulate|model|project) .*(electricity |power |wholesale )?(prices?|market)", r"(effect|impact) of .*(price|market|storage|carbon price|gas price|wind) on .*(price|market)", r"price (simulation|curve|impact|duration)", r"(gas|carbon) price .*(rise|increase|double|shock)", r"capture (price|rate)s?", r"negative prices?"),
       examples=("Simulate the effect of 5 GW more offshore wind on electricity prices", "What does a higher gas price do to the power market?"))  # fmt: skip
def simulate_market(ctx: Context, p: SimulateInput) -> StudyResult:
    """8,760 hourly prices from the merit order of a synthetic national fleet, with storage and interconnectors, before and after a change: new wind, solar, storage or interconnection, nuclear outage, fuel, carbon or demand."""
    base = Fleet(gas_price=p.gas_price, carbon_price=p.carbon_price, seed=p.seed)
    a = simulate(base)
    before = price_stats(a)
    text, b, after = "", None, None
    if p.change != "none":
        field, usual, words = CHANGES[p.change]
        size = p.amount if p.amount is not None else p.p_mw if p.p_mw is not None and field not in ("gas_price", "carbon_price", "peak_demand") else abs(usual)
        step = size if usual > 0 else -abs(size)
        if field == "peak_demand":
            fleet = replace(base, peak_demand=base.peak_demand * (1 + step / 100))
        else:
            value = getattr(base, field) + step
            if value < 0:
                raise StudyError(f"The fleet has only {fmt(getattr(base, field))} MW of this plant")
            fleet = replace(base, **{field: value})
            if field == "battery_mw":
                fleet = replace(fleet, battery_mwh=base.battery_mwh + 2 * step)
        b = simulate(fleet)
        after = price_stats(b)
        text = f"{words.format(fmt(abs(size)))} moves the mean price from {gbp(before['mean'])} to {gbp(after['mean'])}/MWh and the capture price of wind from {gbp(before['wind_capture'])} to {gbp(after['wind_capture'])}/MWh."
    else:
        text = f"The mean price is {gbp(before['mean'])}/MWh with {before['negative_hours']:.0f} hours below zero. Wind earns {before['wind_rate']:.0f} % of the mean price and solar {before['solar_rate']:.0f} %."
    now, stats = b or a, after or before
    ref = after and before
    months = now.index.month.to_numpy()
    duration = [Trace(key="base", label="Before" if ref else "Price", values=np.sort(a.price)[::-1][::40])]
    if ref:
        duration.append(Trace(key="new", label="After", values=np.sort(b.price)[::-1][::40]))
    monthly = [Trace(key="base", label="Before" if ref else "Base load", values=[float(a.price[months == k].mean()) for k in range(1, 13)], style="bar")]
    if ref:
        monthly.append(Trace(key="new", label="After", values=[float(b.price[months == k].mean()) for k in range(1, 13)], style="bar"))
    hours = np.arange(8760) % 24
    checks = Checks()
    supply = now.wind + now.solar + now.gas + now.storage + now.interconnector + now.short - now.curtailed
    other = now.demand - supply
    checks.add("balance", "What remains is nuclear, hydro and biomass", bool(other.min() > -1.0 and other.max() < 4500 + 3200 + 1900), f"{fmt(float(other.min()))} to {fmt(float(other.max()))} MW")
    checks.add("short", "Demand is served in every hour", stats["short_mwh"] < 1, f"{fmt(stats['short_mwh'])} MWh not served", bad="warning")
    rows = [{"item": LABELS[k][0], "unit": LABELS[k][1], "before": before[k], "after": after[k] if after else None, "change": after[k] - before[k] if after else None} for k in LABELS]
    columns = cols(("item", "Quantity"), ("unit", "Unit"), ("before", "Before"), ("after", "After"), ("change", "Change")) if ref else cols(("item", "Quantity"), ("before", "Value"), ("unit", "Unit"))
    return StudyResult(
        engine=engine("genii-energy markets", "Hourly merit order of 8,760 hours with storage and interconnection"), summary=text,
        kpis=[Kpi(key="mean", label="Mean price", value=stats["mean"], unit="GBP/MWh"), Kpi(key="price_change", label="Change in mean price", value=stats["mean"] - before["mean"], unit="GBP/MWh"), Kpi(key="daily_spread", label="Daily spread", value=stats["daily_spread"], unit="GBP/MWh"), Kpi(key="negative_hours", label="Hours below zero", value=stats["negative_hours"], unit="h"), Kpi(key="wind_capture", label="Capture price of wind", value=stats["wind_capture"], unit="GBP/MWh"), Kpi(key="solar_capture", label="Capture price of solar", value=stats["solar_capture"], unit="GBP/MWh")],
        tables=[Table(key="stats", title="Prices", columns=columns, rows=rows)],
        charts=[Chart(key="duration", title="Price duration curve", x_label="Share of the year", x_unit="%", x=[100 * i / 8760 for i in range(0, 8760, 40)], y_label="Price", y_unit="GBP/MWh", traces=duration),
                Chart(key="monthly", title="Mean price by month", x_label="Month", x=MONTHS, y_label="Price", y_unit="GBP/MWh", traces=monthly),
                Chart(key="day", title="Average day", x_label="Hour", x=list(range(24)), y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="winter", label="Winter", values=[float(now.price[(hours == h) & np.isin(months, (12, 1, 2))].mean()) for h in range(24)]), Trace(key="summer", label="Summer", values=[float(now.price[(hours == h) & np.isin(months, (6, 7, 8))].mean()) for h in range(24)])])],
        checks=checks.items, assumptions=[SYNTHETIC, "Offers equal marginal cost, with a scarcity rise when the last 7 % of capacity is used", READ_ONLY], limitations=["One price zone and no start costs", "Storage flattens demand day by day"],
    )  # fmt: skip


class AnalyticsInput(StudyInput):
    prices: list[float] | None = P(None, "Hourly prices, £/MWh (the synthetic year when empty)", max_length=8784)
    output: list[float] | None = P(None, "Hourly output of a plant, MW, for its capture price", max_length=8784)
    p_max_mw: float = Q(100.0, "MW", "Capacity for revenue figures", gt=0, primary=True)


@study("markets.price_analytics", "Price analytics and forward curve", agent="markets", input=AnalyticsInput,
       patterns=(r"(analyse|analyze|statistics|analytics) .*price", r"price (analytics|statistics|volatility|spread)", r"forward curve", r"volatility"), examples=("Show the forward curve and price volatility",))  # fmt: skip
def price_analytics(ctx: Context, p: AnalyticsInput) -> StudyResult:
    """Mean, volatility, negative hours, daily spreads and capture prices of an hourly series, and a forward curve by month and quarter."""
    m = simulate(Fleet())
    given = p.prices is not None
    price = np.array(p.prices, float) if given else m.price
    n = len(price)
    if n < 24:
        raise StudyError("Give at least 24 hourly prices")
    days = n // 24
    day = np.sort(price[: days * 24].reshape(-1, 24), axis=1)
    spread = {h: float((day[:, -h:].mean(axis=1) - day[:, :h].mean(axis=1)).mean()) for h in (1, 2, 4)}
    daily = price[: days * 24].reshape(-1, 24).mean(axis=1)
    vol = float(np.diff(daily).std() / abs(daily.mean()) * np.sqrt(365) * 100) if days > 2 else None
    rows = [{"product": "Base load", "price": float(price.mean())}, {"product": "Median hour", "price": float(np.median(price))}, {"product": "Best hour less worst hour", "price": spread[1]}, {"product": "Best 2 hours less worst 2", "price": spread[2]}, {"product": "Best 4 hours less worst 4", "price": spread[4]}]
    capture = None
    if p.output:
        if len(p.output) != n:
            raise StudyError(f"The output has {len(p.output)} hours and the prices have {n}")
        out = np.array(p.output, float)
        capture = float((out * price).sum() / out.sum()) if out.sum() else None
        rows.append({"product": "Capture price of the output given", "price": capture})
    if not given:
        rows += [{"product": "Capture price of wind", "price": m.capture(m.wind)}, {"product": "Capture price of solar", "price": m.capture(m.solar)}]
    charts = [Chart(key="prices", title="Daily mean price", x_label="Day", x=list(range(1, days + 1)), y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="mean", label="Mean", values=daily)])]
    tables = [Table(key="products", title="Products", columns=cols(("product", "Product"), ("price", "Price", "GBP/MWh")), rows=rows)]
    if n >= 8760:
        months = m.index.month.to_numpy()
        hour, weekday = np.arange(8760) % 24, m.index.dayofweek.to_numpy()
        on = (hour >= 7) & (hour < 19) & (weekday < 5)
        q = price[:8760]
        # Forward price: expected price and a premium that grows with uncertainty.
        curve = [{"period": f"{MONTHS[k - 1]} 2030", "base": float(q[months == k].mean()), "peak": float(q[(months == k) & on].mean()), "forward": float(q[months == k].mean() + 0.06 * q[months == k].std())} for k in range(1, 13)]
        curve += [{"period": f"Q{k + 1} 2030", "base": float(np.mean([curve[3 * k + i]["base"] for i in range(3)])), "peak": float(np.mean([curve[3 * k + i]["peak"] for i in range(3)])), "forward": float(np.mean([curve[3 * k + i]["forward"] for i in range(3)]))} for k in range(4)]
        tables.append(Table(key="forward", title="Forward curve", columns=cols(("period", "Delivery"), ("base", "Expected base load", "GBP/MWh"), ("peak", "Expected peak", "GBP/MWh"), ("forward", "Forward with risk premium", "GBP/MWh")), rows=curve))
        charts.insert(0, Chart(key="forward", title="Forward curve", x_label="Delivery", x=[c["period"] for c in curve[:12]], y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="base", label="Expected base load", values=[c["base"] for c in curve[:12]], style="step"), Trace(key="peak", label="Expected peak", values=[c["peak"] for c in curve[:12]], style="step"), Trace(key="forward", label="Forward", values=[c["forward"] for c in curve[:12]], style="step")]))
    return StudyResult(
        engine=engine("genii-energy markets", "Statistics of an hourly price series"), summary=f"The base-load price is {gbp(float(price.mean()))}/MWh, with {int((price < 0).sum())} hours below zero and a spread of {gbp(spread[4])}/MWh between the best and worst four hours of a day.",
        kpis=[Kpi(key="mean", label="Base load", value=float(price.mean()), unit="GBP/MWh"), Kpi(key="volatility", label="Volatility, annual", value=vol, unit="%"), Kpi(key="negative_percent", label="Hours below zero", value=100 * float((price < 0).mean()), unit="%"), Kpi(key="spread_4h", label="Four-hour spread", value=spread[4], unit="GBP/MWh"), *([Kpi(key="capture", label="Capture price", value=capture, unit="GBP/MWh")] if capture is not None else [])],
        tables=tables, charts=charts, assumptions=["The prices were given with the study" if given else SYNTHETIC, "The forward premium is 6 % of the standard deviation in each month, illustrative"],
    )  # fmt: skip


class SpreadInput(StudyInput):
    power_price: float = Q(82.0, "GBP/MWh", "Electricity price", hints=("power", "electricity"), primary=True)
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price", ge=0, hints=("gas",))
    coal_price: float = Q(13.0, "GBP/MWh", "Coal price", ge=0, hints=("coal",))
    carbon_price: float = Q(60.0, "GBP/tCO2e", "Carbon price", ge=0, primary=True)
    gas_efficiency: float = P(0.49, "Gas plant efficiency (net calorific value)", gt=0.2, lt=0.7)
    coal_efficiency: float = P(0.38, "Coal plant efficiency", gt=0.2, lt=0.6)


@study("markets.spreads", "Spark and dark spreads", agent="markets", input=SpreadInput, patterns=(r"spark spread", r"dark spread", r"clean spread"), examples=("What is the clean spark spread at £85 power and £35 gas?",))  # fmt: skip
def spreads(ctx: Context, p: SpreadInput) -> StudyResult:
    """Margin of gas and coal plant over fuel and carbon, and the prices at which each breaks even."""
    eg, ec = cat.EMISSION_FACTORS["natural_gas"].value, cat.EMISSION_FACTORS["coal"].value
    spark, dark = p.power_price - p.gas_price / p.gas_efficiency, p.power_price - p.coal_price / p.coal_efficiency
    c_gas, c_coal = p.carbon_price * eg / p.gas_efficiency, p.carbon_price * ec / p.coal_efficiency
    rows = [{"plant": "Gas", "spread": spark, "carbon": c_gas, "clean": spark - c_gas, "break_even": p.power_price - spark + c_gas, "intensity": 1000 * eg / p.gas_efficiency}, {"plant": "Coal", "spread": dark, "carbon": c_coal, "clean": dark - c_coal, "break_even": p.power_price - dark + c_coal, "intensity": 1000 * ec / p.coal_efficiency}]
    switch = (p.gas_price / p.gas_efficiency - p.coal_price / p.coal_efficiency) / (ec / p.coal_efficiency - eg / p.gas_efficiency)
    x = list(range(0, 201, 10))
    return StudyResult(
        engine=engine("genii-energy markets", "Fuel and carbon balance"), summary=f"The clean spark spread is {gbp(rows[0]['clean'])}/MWh and the clean dark spread {gbp(rows[1]['clean'])}/MWh. Gas runs before coal when carbon costs more than {gbp(max(switch, 0))}/t.",
        kpis=[Kpi(key="spark", label="Spark spread", value=spark, unit="GBP/MWh"), Kpi(key="clean_spark", label="Clean spark spread", value=rows[0]["clean"], unit="GBP/MWh"), Kpi(key="dark", label="Dark spread", value=dark, unit="GBP/MWh"), Kpi(key="clean_dark", label="Clean dark spread", value=rows[1]["clean"], unit="GBP/MWh"), Kpi(key="switch", label="Carbon price at which gas and coal cost the same", value=switch, unit="GBP/tCO2e")],
        tables=[Table(key="spreads", title="Spreads", columns=cols(("plant", "Plant"), ("spread", "Spread", "GBP/MWh"), ("carbon", "Carbon cost", "GBP/MWh"), ("clean", "Clean spread", "GBP/MWh"), ("break_even", "Break-even price", "GBP/MWh"), ("intensity", "Intensity", "gCO2e/kWh")), rows=rows)],
        charts=[Chart(key="carbon", title="Clean spread by carbon price", x_label="Carbon price", x_unit="GBP/tCO2e", x=x, y_label="Clean spread", y_unit="GBP/MWh", traces=[Trace(key="gas", label="Gas", values=[spark - c * eg / p.gas_efficiency for c in x]), Trace(key="coal", label="Coal", values=[dark - c * ec / p.coal_efficiency for c in x])], limits=[{"value": 0, "label": "Break even"}])],
        assumptions=["Emission factors: IPCC 2006, net calorific value"],
    )  # fmt: skip


class CouplingInput(StudyInput):
    capacity_mw: float = Q(1000.0, "MW", "Transfer capacity between the zones", ge=0, primary=True, hints=("capacity", "interconnector", "link"))
    demand_north_mw: float = Q(3500.0, "MW", "Demand in the north", gt=0, hints=("north",))
    demand_south_mw: float = Q(9000.0, "MW", "Demand in the south", gt=0, hints=("south",))
    wind_north_mw: float = Q(6000.0, "MW", "Wind output in the north", ge=0, hints=("wind",))


@study("markets.coupling", "Price differences between zones", agent="markets", input=CouplingInput, patterns=(r"(split|separate|different|divide)\w* .*prices? .*(between|zones|north|south)", r"(locational|zonal|nodal) pric\w+", r"market coupling", r"congestion (price|rent|difference)s?", r"price difference between"), examples=("How does congestion split prices between north and south with 2 GW of capacity?",))  # fmt: skip
def coupling(ctx: Context, p: CouplingInput) -> StudyResult:
    """Two zones cleared together with limited transfer: zone prices, flow, congestion rent and the value of more capacity."""

    def book() -> list[Order]:
        out = [Order(participant="Demand north", side="buy", volume_mw=p.demand_north_mw, price=6000, zone="North"), Order(participant="Demand south", side="buy", volume_mw=p.demand_south_mw, price=6000, zone="South")]
        if p.wind_north_mw:
            out.append(Order(participant="Wind north", side="sell", volume_mw=p.wind_north_mw, price=1, zone="North"))
        out += [Order(participant=f"Hydro north {k + 1}", side="sell", volume_mw=500, price=30 + 12 * k, zone="North") for k in range(2)]
        out += [Order(participant=f"Gas north {k + 1}", side="sell", volume_mw=700, price=78 + 6 * k, zone="North") for k in range(4)]
        out += [Order(participant="Nuclear south", side="sell", volume_mw=2500, price=10, zone="South")]
        out += [Order(participant=f"Gas south {k + 1}", side="sell", volume_mw=1200, price=76 + 5 * k, zone="South") for k in range(8)]
        return out

    r = couple(book(), {("North", "South"): p.capacity_mw})
    steps = np.linspace(0, max(2.5 * p.capacity_mw, 6000), 26)
    sweep = [couple(book(), {("North", "South"): float(c)}) for c in steps]
    flow = r.flows[("North", "South")]
    rent = flow * (r.prices["South"] - r.prices["North"])
    more = couple(book(), {("North", "South"): p.capacity_mw + 100})
    value = lambda q: sum((o.price if o.side == "buy" else -o.price) * v for o, v in zip(book(), q.accepted, strict=True))  # noqa: E731
    gain = (value(more) - value(r)) / 100
    checks = Checks()
    checks.limit("limit", "Flow within the capacity", abs(flow), max(p.capacity_mw, 1e-9), "MW")
    checks.add("direction", "Power flows to the dearer zone", rent >= -1e-6, f"{fmt(flow)} MW from north to south")
    return StudyResult(
        engine=engine("SciPy with HiGHS", "Two-zone welfare maximisation; prices are duals", "scipy"), summary=f"The north clears at {gbp(r.prices['North'])}/MWh and the south at {gbp(r.prices['South'])}/MWh with {fmt(abs(flow))} MW between them. The congestion rent is {gbp(rent)} an hour and one more MW of capacity saves {gbp(gain)} an hour.",
        kpis=[Kpi(key="north", label="Price in the north", value=r.prices["North"], unit="GBP/MWh"), Kpi(key="south", label="Price in the south", value=r.prices["South"], unit="GBP/MWh"), Kpi(key="flow_mw", label="Flow from north to south", value=flow, unit="MW"), Kpi(key="rent", label="Congestion rent in an hour", value=rent, unit="GBP"), Kpi(key="marginal", label="Value of one more MW in an hour", value=gain, unit="GBP")],
        charts=[Chart(key="sweep", title="Prices by transfer capacity", x_label="Capacity", x_unit="MW", x=steps, y_label="Price", y_unit="GBP/MWh", traces=[Trace(key="north", label="North", values=[q.prices["North"] for q in sweep]), Trace(key="south", label="South", values=[q.prices["South"] for q in sweep])])],
        checks=checks.items, assumptions=["Synthetic offers in two zones", READ_ONLY],
    )  # fmt: skip


class CapacityInput(StudyInput):
    target_mw: float = Q(44000.0, "MW", "Capacity to secure", gt=0, primary=True)
    cap_gbp_per_kw: float = Q(75.0, "GBP/kW", "Price cap", gt=0, primary=True)
    cone_gbp_per_kw: float = Q(49.0, "GBP/kW", "Net cost of new entry", gt=0, hints=("entry",))


@study("markets.capacity", "Capacity auction", agent="markets", input=CapacityInput, patterns=(r"capacity (market|auction|payment)s?",), examples=("Simulate a capacity auction for 44 GW",))  # fmt: skip
def capacity(ctx: Context, p: CapacityInput) -> StudyResult:
    """Descending-price capacity auction with a sloping demand curve and a synthetic set of existing and new plant."""
    rng = np.random.default_rng(7)
    offers = []
    for name, total, low, high in (("Existing gas", 25000, 2, 28), ("Nuclear", 4300, 0, 2), ("Interconnectors", 7000, 3, 15), ("Pumped hydro", 2600, 1, 12), ("Batteries, de-rated", 2500, 8, 40), ("Demand response", 1400, 5, 45), ("New peaking plant", 6000, 32, 70), ("New gas turbines", 6000, 40, 75)):
        for size in rng.dirichlet(np.ones(8)) * total:
            offers.append((name, float(size), float(rng.uniform(low, high))))
    offers.sort(key=lambda o: o[2])

    def demand(price: float) -> float:
        # Cap at 95 % of the target, target at the cost of new entry, 105 % at zero.
        return float(np.interp(price, [0, p.cone_gbp_per_kw, p.cap_gbp_per_kw], [1.05, 1.0, 0.95]) * p.target_mw)

    got, price = 0.0, p.cap_gbp_per_kw
    taken = []
    for name, size, ask in offers:
        if ask > p.cap_gbp_per_kw or got >= demand(ask):
            price = min(ask, p.cap_gbp_per_kw)
            break
        got += size
        taken.append((name, size, ask))
        price = ask
    short = max(0.0, demand(price) - got)
    kinds = sorted({o[0] for o in offers})
    rows = [{"kind": k, "offered_mw": sum(o[1] for o in offers if o[0] == k), "accepted_mw": sum(o[1] for o in taken if o[0] == k)} for k in kinds]
    checks = Checks()
    checks.add("met", "The target is secured", short < 1, f"{fmt(got)} MW against {fmt(demand(price))} MW of demand at the clearing price", bad="warning")
    cum = np.cumsum([o[1] for o in offers])
    return StudyResult(
        engine=engine("genii-energy markets", "Descending-price auction"), summary=f"The auction secures {fmt(got)} MW at {gbp(price)}/kW a year, a cost of {gbp(got * price / 1000)}m a year.",
        kpis=[Kpi(key="price", label="Clearing price", value=price, unit="GBP/kW/year"), Kpi(key="volume_mw", label="Capacity secured", value=got, unit="MW"), Kpi(key="cost_m", label="Cost in a year", value=got * price / 1000, unit="£m")],
        tables=[Table(key="kinds", title="Capacity by type", columns=cols(("kind", "Type"), ("offered_mw", "Offered", "MW"), ("accepted_mw", "Accepted", "MW")), rows=rows)],
        charts=[Chart(key="stack", title="Offers and demand", x_label="Cumulative capacity", x_unit="GW", x=cum / 1000, y_label="Price", y_unit="GBP/kW/year", traces=[Trace(key="offers", label="Offers", values=[o[2] for o in offers], style="step")], limits=[{"value": price, "label": "Clearing price"}])],
        checks=checks.items, assumptions=["Synthetic offers of British size", READ_ONLY],
    )  # fmt: skip
