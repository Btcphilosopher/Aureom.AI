"""Market data structures and auction clearing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

import numpy as np
from pydantic import Field
from scipy.optimize import linprog

from genii_energy.fields import Q, Strict

MarketType = Literal["day_ahead", "intraday", "balancing", "ancillary", "capacity", "ppa", "futures", "wholesale"]


class Product(Strict):
    """What is traded, where and for when."""

    market: MarketType = "day_ahead"
    region: str = "GB"
    location: str = Field("", description="Zone, node or grid supply point")
    currency: Literal["GBP", "EUR", "USD"] = "GBP"
    delivery_start: datetime | None = None
    delivery_hours: float = Q(1.0, "h", "Delivery period", gt=0)
    name: str = ""


class Order(Strict):
    """A bid to buy or an offer to sell at one price."""

    participant: str
    side: Literal["buy", "sell"]
    volume_mw: float = Q(..., "MW", "Volume", gt=0)
    price: float = Q(..., "GBP/MWh", "Limit price")
    zone: str = "GB"


class Settlement(Strict):
    participant: str
    side: Literal["buy", "sell"]
    accepted_mw: float
    price: float
    cash_gbp: float
    """Positive: the participant receives money."""


@dataclass
class Clearing:
    price: float | None
    volume_mw: float
    accepted: list[float]
    welfare_gbp_per_h: float


def clear(orders: list[Order]) -> Clearing:
    """Uniform-price auction: the crossing of the two merit orders. A tie in volume gives the middle price."""
    if not orders:
        return Clearing(None, 0.0, [], 0.0)
    n = len(orders)
    sign = np.array([1.0 if o.side == "sell" else -1.0 for o in orders])
    price, volume = np.array([o.price for o in orders]), np.array([o.volume_mw for o in orders])
    # Welfare as a linear programme; ties go to the larger volume.
    r = linprog(sign * price - 1e-7, A_eq=sign[None, :], b_eq=[0.0], bounds=list(zip(np.zeros(n), volume, strict=True)), method="highs")
    x = r.x
    traded = float(x[sign > 0].sum())
    if traded < 1e-9:
        return Clearing(None, 0.0, [0.0] * n, 0.0)
    # The clearing price lies between the best orders left and the worst orders taken.
    low, high = -np.inf, np.inf
    for o, v in zip(orders, x, strict=True):
        if o.side == "sell":
            low = max(low, o.price) if v > 1e-7 else low
            high = min(high, o.price) if v < o.volume_mw - 1e-7 else high
        else:
            high = min(high, o.price) if v > 1e-7 else high
            low = max(low, o.price) if v < o.volume_mw - 1e-7 else low
    at = (low + high) / 2 if np.isfinite(low) and np.isfinite(high) else float(low if np.isfinite(low) else high)
    return Clearing(float(at), traded, x.tolist(), float(-(sign * price * x).sum()))


def settle(orders: list[Order], result: Clearing, hours: float = 1.0, pay_as_bid: bool = False) -> list[Settlement]:
    out = []
    for o, v in zip(orders, result.accepted, strict=True):
        price = o.price if pay_as_bid else result.price or 0.0
        out.append(Settlement(participant=o.participant, side=o.side, accepted_mw=v, price=price, cash_gbp=(1 if o.side == "sell" else -1) * v * price * hours))
    return out


@dataclass
class Coupling:
    prices: dict[str, float]
    flows: dict[tuple[str, str], float]
    accepted: list[float]
    rent_gbp_per_h: float


def couple(orders: list[Order], limits: dict[tuple[str, str], float]) -> Coupling:
    """Clear several zones together with limited exchange between them. Zone prices are the duals of the balances."""
    zones = sorted({o.zone for o in orders} | {z for pair in limits for z in pair})
    at = {z: i for i, z in enumerate(zones)}
    n, m = len(orders), len(limits)
    sign = np.array([1.0 if o.side == "sell" else -1.0 for o in orders])
    c = np.concatenate([sign * np.array([o.price for o in orders]) - 1e-7, np.full(m, 0.0)])
    a = np.zeros((len(zones), n + m))
    for j, o in enumerate(orders):
        a[at[o.zone], j] = sign[j]
    pairs = list(limits)
    for k, (x, y) in enumerate(pairs):  # Positive flow goes from x to y.
        a[at[x], n + k] -= 1
        a[at[y], n + k] += 1
    r = linprog(c, A_eq=a, b_eq=np.zeros(len(zones)), bounds=[(0, o.volume_mw) for o in orders] + [(-limits[q], limits[q]) for q in pairs], method="highs")
    duals = r.eqlin.marginals
    prices = {z: float(duals[at[z]]) for z in zones}
    flows = {q: float(r.x[n + k]) for k, q in enumerate(pairs)}
    rent = sum(f * (prices[y] - prices[x]) for (x, y), f in flows.items())
    return Coupling(prices, flows, r.x[:n].tolist(), float(rent))
