"""Contracts, hedging, procurement and exposure. Decision support only: nothing here trades."""

from __future__ import annotations

from typing import Literal

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

from genii_energy.engines.markets.stack import Fleet, simulate
from genii_energy.engines.markets.studies import READ_ONLY, SYNTHETIC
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


def cvar(values: np.ndarray, level: float = 0.95) -> float:
    """Mean of the worst (1 - level) share of outcomes. `values` are gains; the answer is a gain too."""
    ordered = np.sort(values)
    k = max(1, round((1 - level) * len(ordered)))
    return float(ordered[:k].mean())


def futures(n: int, mean: float, vol: float, years: float, seed: int, reversion: float = 0.8) -> np.ndarray:
    """Yearly mean prices for `n` futures: lognormal with mean reversion, starting at `mean`. Shape (n, years)."""
    rng = np.random.default_rng(seed)
    steps = max(1, round(years))
    x = np.zeros((n, steps))
    now = np.zeros(n)
    for k in range(steps):
        now = now * np.exp(-reversion) + vol * rng.standard_normal(n)
        x[:, k] = now
    sd2 = np.array([vol**2 * sum(np.exp(-2 * reversion * j) for j in range(k + 1)) for k in range(steps)])
    return mean * np.exp(x - sd2 / 2)


class PpaInput(StudyInput):
    technology: Literal["wind", "solar", "base_load"] = P("wind", "Output shape")
    p_max_mw: float = Q(100.0, "MW", "Capacity", gt=0, primary=True)
    price: float = Q(58.0, "GBP/MWh", "Contract price", ge=0, primary=True, hints=("strike", "ppa", "contract", "price"))
    years: int = Q(10, "year", "Term", ge=1, le=30, primary=True)
    structure: Literal["pay_as_produced", "base_load", "floor"] = P("pay_as_produced", "Structure: paid for what is produced, for a flat volume, or market price with a floor")
    base_load_percent: float = Q(35.0, "%", "Base-load volume, share of capacity", gt=0, le=100, hints=("volume",))
    volatility_percent: float = Q(22.0, "%", "Uncertainty of the yearly price", ge=0, le=100, hints=("volatility",))
    discount_percent: float = Q(7.0, "%", "Discount rate", ge=0, le=30, hints=("discount",))
    seed: int = P(1, "Random series", ge=0, advanced=True)


@study("trading.ppa", "Power purchase agreement", agent="trading", input=PpaInput,
       patterns=(r"\bppas?\b", r"power purchase agreement", r"(renewables?|wind|solar) contract", r"offtake"), examples=("Value a 10 year PPA for a 100 MW wind farm at £58/MWh",))  # fmt: skip
def ppa(ctx: Context, p: PpaInput) -> StudyResult:
    """Value and risk of a renewable contract against selling in the market: capture price, shape cost, volume risk and the distribution over many price futures."""
    m = simulate(Fleet())
    share = {"wind": m.wind / m.wind.max() * 0.92, "solar": m.solar / m.solar.max(), "base_load": np.full(8760, 0.92)}[p.technology]
    out = p.p_max_mw * share
    energy = float(out.sum())
    base = float(m.price.mean())
    capture = m.capture(out)
    flat = p.p_max_mw * p.base_load_percent / 100
    n = 2000
    level = futures(n, 1.0, p.volatility_percent / 100, p.years, p.seed)
    rng = np.random.default_rng(p.seed + 1)
    volume = np.clip(rng.normal(1.0, 0.07 if p.technology == "wind" else 0.04, (n, p.years)), 0.6, 1.4)
    market = energy * capture * level * volume
    if p.structure == "pay_as_produced":
        contract = energy * p.price * volume
    elif p.structure == "floor":
        contract = energy * volume * np.maximum(capture * level, p.price)
    else:  # Sell a flat volume at the fixed price; the difference to the output is bought or sold in the market.
        rest = float(((out - flat) * m.price).sum())
        contract = flat * 8760 * p.price + rest * level * volume
    df = (1 + p.discount_percent / 100) ** -np.arange(1, p.years + 1)
    a, b = (market * df).sum(axis=1) / 1e6, (contract * df).sum(axis=1) / 1e6
    fair = {"pay_as_produced": float((market * df).sum() / (energy * volume * df).sum()), "floor": float("nan")}.get(p.structure)
    if p.structure == "base_load":
        fair = float(((market - rest * level * volume) * df).sum() / (flat * 8760 * df).sum() / n)
    yearly_a, yearly_b = np.quantile(market / 1e6, [0.1, 0.5, 0.9], axis=0), np.quantile(contract / 1e6, [0.1, 0.5, 0.9], axis=0)
    checks = Checks()
    checks.add("risk", "The contract lowers the risk", cvar(b - b.mean()) >= cvar(a - a.mean()), f"Worst 5 % are {gbp(b.mean() - cvar(b))}m below the mean, against {gbp(a.mean() - cvar(a))}m in the market", bad="warning")
    checks.add("paths", "Price futures keep their mean", abs(float(level.mean()) - 1) < 0.03, f"{float(level.mean()):.3f}")
    return StudyResult(
        engine=engine("genii-energy trading", f"{n:,} price and volume futures on an hourly synthetic year"),
        summary=f"Over {p.years} years the contract is worth {gbp(float(b.mean()))}m, against {gbp(float(a.mean()))}m from selling in the market. In the worst 5 % of futures it is worth {gbp(cvar(b))}m against {gbp(cvar(a))}m. The output earns {gbp(capture)}/MWh in the market, {100 * capture / base:.0f} % of the base-load price.",
        kpis=[Kpi(key="contract_m", label="Value of the contract", value=float(b.mean()), unit="£m"), Kpi(key="market_m", label="Value in the market", value=float(a.mean()), unit="£m"), Kpi(key="contract_cvar_m", label="Contract, worst 5 %", value=cvar(b), unit="£m"), Kpi(key="market_cvar_m", label="Market, worst 5 %", value=cvar(a), unit="£m"), Kpi(key="capture", label="Capture price", value=capture, unit="GBP/MWh"), Kpi(key="energy_gwh", label="Energy in a year", value=energy / 1000, unit="GWh"), *([Kpi(key="fair", label="Price with the same expected value", value=fair, unit="GBP/MWh")] if fair is not None and np.isfinite(fair) else [])],
        tables=[Table(key="compare", title="Contract and market", columns=cols(("item", "Quantity"), ("contract", "Contract", "£m"), ("market", "Market", "£m")), rows=[{"item": "Mean", "contract": float(b.mean()), "market": float(a.mean())}, {"item": "One in ten below", "contract": float(np.quantile(b, 0.1)), "market": float(np.quantile(a, 0.1))}, {"item": "Median", "contract": float(np.median(b)), "market": float(np.median(a))}, {"item": "One in ten above", "contract": float(np.quantile(b, 0.9)), "market": float(np.quantile(a, 0.9))}, {"item": "Mean of the worst 5 %", "contract": cvar(b), "market": cvar(a)}])],
        charts=[Chart(key="income", title="Income by year", x_label="Year", x=list(range(1, p.years + 1)), y_label="Income", y_unit="£m", traces=[Trace(key="low", label="Market, one in ten below", values=yearly_a[0], style="band_low"), Trace(key="high", label="Market, one in ten above", values=yearly_a[2], style="band_high"), Trace(key="market", label="Market, median", values=yearly_a[1]), Trace(key="contract", label="Contract, median", values=yearly_b[1])])],
        checks=checks.items, assumptions=[SYNTHETIC, "Yearly price level: lognormal with mean reversion", READ_ONLY], limitations=["Counterparty default is left out"],
    )  # fmt: skip


class HedgeInput(StudyInput):
    p_max_mw: float = Q(300.0, "MW", "Wind capacity in the portfolio", gt=0, primary=True)
    forward_price: float | None = Q(None, "GBP/MWh", "Forward base-load price (the synthetic mean when empty)", ge=0, primary=True, hints=("forward",))
    risk_aversion: float = P(1.0, "Weight of the worst 5 % against the mean", ge=0, le=20)
    volatility_percent: float = Q(25.0, "%", "Uncertainty of the yearly price", ge=0, le=100, hints=("volatility",))
    seed: int = P(1, "Random series", ge=0, advanced=True)


@study("trading.hedge", "Hedge of a generation portfolio", agent="trading", input=HedgeInput,
       patterns=(r"hedg\w+", r"(price|market|volume) risk", r"\b(var|cvar)\b", r"value at risk", r"exposure"), examples=("What hedge ratio minimises the risk of a 300 MW wind portfolio?",))  # fmt: skip
def hedge(ctx: Context, p: HedgeInput) -> StudyResult:
    """Income of a wind portfolio with a share sold forward: mean, worst cases, the best share for a given aversion to risk, and exposure to price and volume."""
    m = simulate(Fleet())
    out = p.p_max_mw * m.wind / m.wind.max() * 0.92
    base = float(m.price.mean())
    forward = p.forward_price if p.forward_price is not None else base * 0.98
    n = 4000
    rng = np.random.default_rng(p.seed)
    z = rng.standard_normal((n, 2))
    vol = p.volatility_percent / 100
    # Windy years are cheap years: negative correlation between volume and price.
    level = np.exp(vol * z[:, 0] - vol**2 / 2)
    volume = np.clip(1 + 0.08 * (-0.45 * z[:, 0] + np.sqrt(1 - 0.45**2) * z[:, 1]), 0.6, 1.4)
    energy = float(out.sum())
    value = energy * m.capture(out) * level * volume / 1e6
    mean_mw = energy / 8760
    shares = np.linspace(0, 1.4, 29)
    gain = lambda s: value + s * mean_mw * 8760 * (forward - base * level) / 1e6  # noqa: E731
    rows = []
    for s in shares:
        x = gain(s)
        rows.append({"share": 100 * s, "mw": s * mean_mw, "mean": float(x.mean()), "worst": cvar(x), "std": float(x.std()), "score": float(x.mean()) + p.risk_aversion * cvar(x)})
    best = max(rows, key=lambda r: r["score"])
    least = min(rows, key=lambda r: r["std"])
    none = rows[0]
    checks = Checks()
    checks.add("analytic", "Smallest variance agrees with the regression formula", abs(least["share"] / 100 - float(np.cov(value, base * level * mean_mw * 8760 / 1e6)[0, 1] / np.var(base * level * mean_mw * 8760 / 1e6))) < 0.06, "Hedge ratio = covariance over variance")
    up = float((energy * m.capture(out) * volume / 1e6).mean())
    exposure = [{"factor": "Power price 1 % lower", "none": -0.01 * up, "best": -0.01 * (up - best["share"] / 100 * mean_mw * 8760 * base / 1e6)}, {"factor": "Wind volume 1 % lower", "none": -0.01 * up, "best": -0.01 * up}]
    return StudyResult(
        engine=engine("genii-energy trading", f"{n:,} futures of price and volume"),
        summary=f"Selling {fmt(best['mw'])} MW forward, {best['share']:.0f} % of the mean output, is best for the chosen aversion to risk. It moves the mean of the worst 5 % from {gbp(none['worst'])}m to {gbp(best['worst'])}m a year, while the expected income goes from {gbp(none['mean'])}m to {gbp(best['mean'])}m.",
        kpis=[Kpi(key="share", label="Share to sell forward", value=best["share"], unit="%"), Kpi(key="volume_mw", label="Volume to sell forward", value=best["mw"], unit="MW"), Kpi(key="mean_m", label="Expected income", value=best["mean"], unit="£m"), Kpi(key="cvar_m", label="Mean of the worst 5 %", value=best["worst"], unit="£m"), Kpi(key="cvar_open_m", label="Worst 5 % without a hedge", value=none["worst"], unit="£m"), Kpi(key="min_variance", label="Share with the least variance", value=least["share"], unit="%")],
        tables=[Table(key="shares", title="Income by hedge", columns=cols(("share", "Sold forward", "%"), ("mw", "Volume", "MW"), ("mean", "Mean", "£m"), ("worst", "Worst 5 %", "£m"), ("std", "Standard deviation", "£m")), rows=rows[::2]), Table(key="exposure", title="Exposure", columns=cols(("factor", "Change"), ("none", "Without a hedge", "£m"), ("best", "With the hedge", "£m")), rows=exposure)],
        charts=[Chart(key="frontier", title="Income and risk by hedge", x_label="Sold forward", x_unit="%", x=[r["share"] for r in rows], y_label="Income in a year", y_unit="£m", traces=[Trace(key="mean", label="Mean", values=[r["mean"] for r in rows]), Trace(key="worst", label="Mean of the worst 5 %", values=[r["worst"] for r in rows])])],
        checks=checks.items, assumptions=[SYNTHETIC, "Correlation of −0.45 between yearly wind and price", READ_ONLY], limitations=["Yearly forward contracts without margin calls"],
    )  # fmt: skip


class ProcurementInput(StudyInput):
    commodity: Literal["electricity", "gas", "hydrogen"] = P("electricity", "Commodity")
    volume_gwh: float = Q(200000.0, "MWh", "Volume a year (energy)", gt=0, primary=True)
    spot_price: float | None = Q(None, "GBP/MWh", "Expected market price", ge=0, primary=True, hints=("spot", "market"))
    fixed_premium_percent: float = Q(6.0, "%", "Premium of a fixed price over the market", ge=-20, le=100, hints=("premium",))
    max_worst_increase_percent: float = Q(15.0, "%", "Largest acceptable rise of the cost in the worst 5 %", ge=0, le=200, hints=("increase", "risk"))
    seed: int = P(1, "Random series", ge=0, advanced=True)


@study("trading.procurement", "Energy procurement", agent="trading", input=ProcurementInput,
       patterns=(r"procure\w*", r"(buy|buying|purchase|supply contract|purchasing) .*(gas|electricity|power|energy|hydrogen)", r"industrial (contract|supply)", r"(gas|electricity|hydrogen) (contract|supply)"), examples=("Plan gas procurement for 200 GWh a year with limited risk",))  # fmt: skip
def procurement(ctx: Context, p: ProcurementInput) -> StudyResult:
    """Cheapest mix of fixed price, price cap and market supply for a yearly volume that keeps the worst cases within a limit, by linear programme over price futures."""
    usual, vol = {"electricity": (75.0, 0.28), "gas": (33.0, 0.38), "hydrogen": (150.0, 0.22)}[p.commodity]
    spot = p.spot_price if p.spot_price is not None else usual
    n = 1500
    level = futures(n, spot, vol, 1, p.seed)[:, 0]
    # Costs in GBP/MWh of each product in each future. Tranches of the fixed price get dearer.
    fixed = [spot * (1 + p.fixed_premium_percent / 100) * k for k in (1.0, 1.01, 1.025)]
    strike = 1.12 * spot
    premium = float(np.maximum(level - strike, 0).mean()) * 1.25
    products = {"Fixed price, first third": np.full(n, fixed[0]), "Fixed price, second third": np.full(n, fixed[1]), "Fixed price, last third": np.full(n, fixed[2]), f"Market with a cap at {gbp(strike)}": np.minimum(level, strike) + premium, "Market": level}
    names, cost = list(products), np.array(list(products.values()))
    upper = [1 / 3, 1 / 3, 1 / 3, 0.5, 1.0]
    k, alpha = len(names), 0.95
    limit = spot * (1 + p.max_worst_increase_percent / 100)

    def solve(cap: float) -> tuple[np.ndarray, float] | None:
        # min mean cost, with CVaR by the method of Rockafellar and Uryasev.
        c = np.concatenate([cost.mean(axis=1), [0.0], np.zeros(n)])
        rows = np.repeat(np.arange(n), k + 2)
        colsx = np.concatenate([np.concatenate([np.arange(k), [k, k + 1 + s]]) for s in range(n)])
        vals = np.concatenate([np.concatenate([cost[:, s], [-1.0, -1.0]]) for s in range(n)])
        a = coo_matrix((np.concatenate([vals, [1.0], np.full(n, 1 / ((1 - alpha) * n))]), (np.concatenate([rows, np.full(n + 1, n)]), np.concatenate([colsx, [k], np.arange(k + 1, k + 1 + n)]))), shape=(n + 1, k + 1 + n)).tocsr()
        eq = coo_matrix((np.ones(k), (np.zeros(k, int), np.arange(k))), shape=(1, k + 1 + n)).tocsr()
        r = linprog(c, A_ub=a, b_ub=np.concatenate([np.zeros(n), [cap]]), A_eq=eq, b_eq=[1.0], bounds=[(0, u) for u in upper] + [(None, None)] + [(0, None)] * n, method="highs")
        return (r.x[:k], float(r.fun)) if r.status == 0 else None

    got = solve(limit)
    eng = engine("SciPy with HiGHS", "Linear programme with a limit on conditional value at risk", "scipy")
    if got is None:
        low = min(np.linspace(0.8, 2.5, 60) * spot, key=lambda c: (solve(c) is None, c))
        return StudyResult(status="infeasible", engine=eng, summary=f"No mix keeps the worst 5 % within {gbp(limit)}/MWh. The lowest reachable limit is about {gbp(float(low))}/MWh")
    share, mean = got
    mix = share @ cost
    worst = -cvar(-mix)
    volume = p.volume_gwh
    frontier = [(c, solve(c)) for c in np.linspace(limit * 0.96, -cvar(-level), 9)]
    points = [(c, g[1]) for c, g in frontier if g]
    checks = Checks()
    checks.add("volume", "The shares add up to the volume", abs(share.sum() - 1) < 1e-6, f"{fmt(volume / 1000)} GWh")
    checks.limit("risk", "Worst 5 % within the limit", worst, limit * (1 + 1e-6), "GBP/MWh")
    return StudyResult(
        engine=eng, summary=f"The cheapest mix that keeps the worst 5 % within {gbp(limit)}/MWh costs {gbp(mean)}/MWh on average, {gbp(mean * volume / 1e6)}m a year. " + "; ".join(f"{100 * s:.0f} % {nm.lower()}" for nm, s in zip(names, share, strict=True) if s > 0.005) + ".",
        kpis=[Kpi(key="mean", label="Expected cost", value=mean, unit="GBP/MWh"), Kpi(key="worst", label="Mean cost of the worst 5 %", value=worst, unit="GBP/MWh"), Kpi(key="open_worst", label="Worst 5 % with market supply only", value=-cvar(-level), unit="GBP/MWh"), Kpi(key="annual_m", label="Expected cost a year", value=mean * volume / 1e6, unit="£m"), Kpi(key="fixed_share", label="Share at a fixed price", value=100 * float(share[:3].sum()), unit="%")],
        tables=[Table(key="mix", title="Procurement mix", columns=cols(("product", "Product"), ("share", "Share", "%"), ("volume", "Volume", "GWh"), ("mean", "Expected price", "GBP/MWh"), ("worst", "Worst 5 %", "GBP/MWh")), rows=[{"product": nm, "share": 100 * s, "volume": s * volume / 1000, "mean": float(c.mean()), "worst": -cvar(-c)} for nm, s, c in zip(names, share, cost, strict=True)])],
        charts=[Chart(key="frontier", title="Cost against risk", x_label="Limit on the worst 5 %", x_unit="GBP/MWh", x=[c for c, _ in points], y_label="Expected cost", y_unit="GBP/MWh", traces=[Trace(key="mean", label="Expected cost", values=[g for _, g in points])])],
        checks=checks.items, assumptions=[f"Synthetic price futures around {gbp(spot)}/MWh with {100 * vol:.0f} % uncertainty", READ_ONLY], limitations=["One year, one commodity"],
    )  # fmt: skip


class PositionInput(StudyInput):
    generation_gwh: float = Q(900000.0, "MWh", "Expected generation in a year", ge=0, primary=True, hints=("generation", "output"))
    sold_forward_gwh: float = Q(500000.0, "MWh", "Sold forward", ge=0, hints=("sold", "forward"))
    forward_sale_price: float = Q(80.0, "GBP/MWh", "Price of the forward sales", ge=0, hints=("sale", "sold"))
    market_price: float = Q(75.0, "GBP/MWh", "Market price now", ge=0, hints=("market", "current"), primary=True)
    gas_share_percent: float = Q(30.0, "%", "Share of generation from gas", ge=0, le=100, hints=("gas",))
    gas_hedged_percent: float = Q(50.0, "%", "Share of gas bought forward", ge=0, le=100, hints=("hedged",))
    gas_price: float = Q(33.0, "GBP/MWh", "Gas price now", ge=0, hints=("gas",))
    limit_m: float = P(25.0, "Limit on value at risk, £m", gt=0)


@study("trading.position", "Position and exposure", agent="trading", input=PositionInput, patterns=(r"mark[- ]to[- ]market", r"(open|trading|net) position", r"fuel (exposure|cost exposure)"), examples=("What is our open position and value at risk?",))  # fmt: skip
def position(ctx: Context, p: PositionInput) -> StudyResult:
    """Open volume, mark to market, exposure to power, gas and carbon, and ten-day value at risk against a limit."""
    from genii_energy import catalogue as cat

    gas_gen = p.generation_gwh * p.gas_share_percent / 100
    burn = gas_gen / 0.52
    co2 = burn * cat.EMISSION_FACTORS["natural_gas"].value
    open_power = p.generation_gwh - p.sold_forward_gwh
    open_gas = -burn * (1 - p.gas_hedged_percent / 100)
    mtm = p.sold_forward_gwh * (p.forward_sale_price - p.market_price)
    book = [("Power", open_power, p.market_price, 0.55), ("Gas", open_gas, p.gas_price, 0.65), ("Carbon", -co2, 60.0, 0.45)]
    delta = np.array([v * x for _, v, x, _ in book]) / 1e6
    vol = np.array([s for *_, s in book]) * np.sqrt(10 / 252)
    corr = np.array([[1, 0.7, 0.35], [0.7, 1, 0.25], [0.35, 0.25, 1]])
    risk = 1.645 * float(np.sqrt((delta * vol) @ corr @ (delta * vol)))
    alone = 1.645 * np.abs(delta * vol)
    rng = np.random.default_rng(3)
    draw = (rng.standard_normal((40000, 3)) @ np.linalg.cholesky(corr).T * vol * delta).sum(axis=1)
    simulated = -float(np.quantile(draw, 0.05))
    checks = Checks()
    checks.limit("limit", "Value at risk within the limit", risk, p.limit_m, "£m", warn=0.8 * p.limit_m)
    checks.add("monte_carlo", "Simulation gives the same value at risk", abs(simulated / risk - 1) < 0.04 if risk else True, f"{gbp(simulated)}m against {gbp(risk)}m")
    checks.add("volume", "Not sold more than it generates", open_power >= 0, f"{fmt(open_power / 1000)} GWh open", bad="warning")
    return StudyResult(
        engine=engine("genii-energy trading", "Variance-covariance value at risk, 95 % over ten days"), summary=f"{fmt(open_power / 1000)} GWh of generation is unsold and {fmt(-open_gas / 1000)} GWh of gas is not yet bought. The forward sales are worth {gbp(mtm / 1e6)}m {'more' if mtm >= 0 else ''} against the market. The value at risk is {gbp(risk)}m against a limit of {gbp(p.limit_m)}m.".replace("  ", " "),
        kpis=[Kpi(key="open_power_gwh", label="Open power", value=open_power / 1000, unit="GWh"), Kpi(key="open_gas_gwh", label="Open gas", value=open_gas / 1000, unit="GWh"), Kpi(key="mtm_m", label="Mark to market", value=mtm / 1e6, unit="£m"), Kpi(key="var_m", label="Value at risk", value=risk, unit="£m", tone="critical" if risk > p.limit_m else "neutral")],
        tables=[Table(key="exposure", title="Exposure", columns=cols(("name", "Commodity"), ("volume", "Open volume", "GWh or kt"), ("delta", "Value of the position", "£m"), ("one", "Effect of a price 1 % higher", "£m"), ("var", "Value at risk alone", "£m")), rows=[{"name": nm, "volume": v / 1000, "delta": d, "one": 0.01 * d, "var": a} for (nm, v, *_), d, a in zip(book, delta, alone, strict=True)])],
        checks=checks.items, assumptions=["Yearly volatility of 55 % for power, 65 % for gas and 45 % for carbon, illustrative", READ_ONLY],
    )  # fmt: skip


class RevenueInput(StudyInput):
    p_max_mw: float = Q(100.0, "MW", "Capacity", gt=0, primary=True)
    plant: Literal["wind", "solar", "gas", "battery", "nuclear"] = P("wind", "Plant")
    battery_hours: float = Q(2.0, "h", "Battery duration", gt=0, le=12, hints=("battery", "duration"))
    gas_efficiency: float = P(0.55, "Gas plant efficiency", gt=0.2, lt=0.7, advanced=True)


@study("trading.revenue", "Expected market revenue", agent="trading", input=RevenueInput, patterns=(r"revenue .*(battery|wind|solar|gas|nuclear|plant|farm)", r"\bearns?\b .*(market|year)", r"(expected|forecast|market) revenue", r"(revenue|income|earnings) (of|from|for) .*(wind|solar|battery|gas|nuclear|plant)"), examples=("What revenue does a 50 MW battery earn in the market in a year?",))  # fmt: skip
def revenue(ctx: Context, p: RevenueInput) -> StudyResult:
    """Revenue and margin of a plant over a synthetic year of hourly prices, by month."""
    m = simulate(Fleet())
    cost = 0.0
    if p.plant in ("wind", "solar"):
        shape = m.wind / m.wind.max() * 0.92 if p.plant == "wind" else m.solar / m.solar.max()
        # A merchant plant stops when the price is below its small variable cost.
        out = p.p_max_mw * shape * (m.price > 0)
        margin = out * m.price
    elif p.plant == "nuclear":
        out = np.full(8760, p.p_max_mw * 0.9)
        cost = 11.0
        margin = out * (m.price - cost)
    elif p.plant == "gas":
        cost = (33 + 60 * 0.20196) / p.gas_efficiency + 3
        out = np.where(m.price > cost, p.p_max_mw * 0.93, 0.0)
        margin = out * (m.price - cost)
    else:
        from genii_energy.engines.storage.battery import optimise

        price = m.price
        parts = [optimise(price[a : a + 730], p_dis=p.p_max_mw, p_ch=p.p_max_mw, e=p.p_max_mw * p.battery_hours, soc_min=0.05, soc_max=0.95, eta_c=0.94, eta_d=0.94, wear=8.0) for a in range(0, 8760, 730)]
        out = np.concatenate([x["discharge"] - x["charge"] for x in parts])
        margin = out * price - np.maximum(out, 0) * 8.0
    gross = float((out * m.price).sum())
    months = m.index.month.to_numpy()
    sold = float(np.maximum(out, 0).sum())
    return StudyResult(
        engine=engine("genii-energy trading", "Plant against hourly synthetic prices"), summary=f"The {fmt(p.p_max_mw)} MW {p.plant} plant sells {fmt(sold / 1000)} GWh and earns {gbp(gross / 1e6)}m a year, {gbp(float(margin.sum()) / p.p_max_mw / 1000)}k for each MW after variable cost.",
        kpis=[Kpi(key="revenue_m", label="Revenue in a year", value=gross / 1e6, unit="£m"), Kpi(key="margin_m", label="Margin in a year", value=float(margin.sum()) / 1e6, unit="£m"), Kpi(key="margin_per_kw", label="Margin", value=float(margin.sum()) / p.p_max_mw / 1000, unit="GBP/kW/year"), Kpi(key="energy_gwh", label="Energy sold", value=sold / 1000, unit="GWh"), Kpi(key="price", label="Mean price of the energy sold", value=float((np.maximum(out, 0) * m.price).sum()) / sold if sold else None, unit="GBP/MWh")],
        charts=[Chart(key="monthly", title="Margin by month", x_label="Month", x=["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], y_label="Margin", y_unit="£m", traces=[Trace(key="m", label="Margin", values=[float(margin[months == k].sum()) / 1e6 for k in range(1, 13)], style="bar")])],
        assumptions=[SYNTHETIC, READ_ONLY], limitations=["Known prices give an upper bound for the battery"],
    )  # fmt: skip


