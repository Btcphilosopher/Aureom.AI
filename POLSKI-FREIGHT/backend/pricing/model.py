"""Freight cost and price calculation. Pure functions; every assumption is an input."""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from backend.core.engines import DEFAULTS
from backend.core.models import PricingModel, VehicleType

AVERAGE_SPEED_KMH = 72.0
URGENCY = {"standard": 1.00, "express": 1.15, "critical": 1.35}


class CostInputs(BaseModel):
    distance_km: float = Field(gt=0, le=10000)
    empty_km: float = Field(0, ge=0, le=5000)
    vehicle_type: VehicleType = VehicleType.curtainsider
    weight_kg: float = Field(0, ge=0, le=60000)
    volume_m3: float = Field(0, ge=0, le=200)
    pallets: int = Field(0, ge=0, le=66)
    fuel_eur_l: float = Field(1.40, gt=0, le=10)
    consumption_l_100km: float | None = Field(None, gt=0, le=100)
    toll_eur: float = Field(0, ge=0)
    driver_eur_h: float = Field(15.0, ge=0, le=200)
    running_eur_km: float | None = Field(None, ge=0, le=10)
    driving_minutes: float | None = Field(None, ge=0)
    loading_minutes: float = Field(60, ge=0, le=2880)
    unloading_minutes: float = Field(60, ge=0, le=2880)
    waiting_minutes: float = Field(0, ge=0, le=2880)
    # Replaces the calculated operating cost, for carriers who know their own figure.
    operating_cost_eur: float | None = Field(None, ge=0)


class CostBreakdown(BaseModel):
    fuel: float
    toll: float
    driver: float
    vehicle: float
    # Difference between the carrier's own figure and the calculated components.
    adjustment: float
    operating_cost: float


class PriceInputs(CostInputs):
    price_eur: float | None = Field(None, gt=0)
    urgency: Literal["standard", "express", "critical"] = "standard"
    # Chance of finding a return load; the unbacked share of the return is priced in.
    return_load_probability: float = Field(0.7, ge=0, le=1)
    # Open cargo relative to open vehicles; 1 is a balanced market.
    demand_ratio: float = Field(1.0, ge=0.1, le=10)
    target_margin: float = Field(0.15, ge=0, le=2)
    # Below the contribution line: overheads that no single trip causes.
    overhead_percent: float = Field(8.0, ge=0, le=50)
    marketplace_fee_percent: float = Field(3.0, ge=0, le=50)


class PriceResult(BaseModel):
    cost: CostBreakdown
    suggested_price: float
    price: float
    price_per_km: float
    price_per_tonne: float | None
    price_per_pallet: float | None
    price_per_cbm: float | None
    # Price less the costs this trip causes. Not profit.
    gross_contribution: float
    contribution_margin: float
    overheads: float
    marketplace_fee: float
    # Contribution less allocated overheads and platform fee, before corporate income tax.
    estimated_net_profit: float
    weight_utilisation: float
    volume_utilisation: float
    factors: dict[str, float]


def costs(i: CostInputs) -> CostBreakdown:
    consumption, running, *_ = DEFAULTS[i.vehicle_type]
    km = i.distance_km + i.empty_km
    driving = i.driving_minutes if i.driving_minutes is not None else km / AVERAGE_SPEED_KMH * 60
    hours = (driving + i.loading_minutes + i.unloading_minutes + i.waiting_minutes) / 60
    fuel = km * (i.consumption_l_100km or consumption) / 100 * i.fuel_eur_l
    driver = hours * i.driver_eur_h
    vehicle = km * (i.running_eur_km if i.running_eur_km is not None else running)
    total = fuel + i.toll_eur + driver + vehicle
    final = i.operating_cost_eur if i.operating_cost_eur is not None else total
    return CostBreakdown(
        fuel=round(fuel, 2),
        toll=round(i.toll_eur, 2),
        driver=round(driver, 2),
        vehicle=round(vehicle, 2),
        adjustment=round(final - total, 2),
        operating_cost=round(final, 2),
    )


def price(i: PriceInputs) -> PriceResult:
    cost = costs(i)
    # A vehicle rarely returns empty all the way; 30 % of the distance is the planning assumption.
    unbacked = i.distance_km * 0.3 * (1 - i.return_load_probability)
    return_allocation = cost.operating_cost / (i.distance_km + i.empty_km) * unbacked
    demand = min(max(i.demand_ratio**0.25, 0.90), 1.20)
    suggested = (cost.operating_cost + return_allocation) * (1 + i.target_margin) * URGENCY[i.urgency] * demand
    chosen = i.price_eur or suggested
    contribution = chosen - cost.operating_cost
    overheads = chosen * i.overhead_percent / 100
    fee = chosen * i.marketplace_fee_percent / 100
    _, _, payload, volume, *_ = DEFAULTS[i.vehicle_type]
    return PriceResult(
        cost=cost,
        suggested_price=round(suggested, 2),
        price=round(chosen, 2),
        price_per_km=round(chosen / i.distance_km, 4),
        price_per_tonne=round(chosen / i.weight_kg * 1000, 2) if i.weight_kg else None,
        price_per_pallet=round(chosen / i.pallets, 2) if i.pallets else None,
        price_per_cbm=round(chosen / i.volume_m3, 2) if i.volume_m3 else None,
        gross_contribution=round(contribution, 2),
        contribution_margin=round(contribution / chosen, 4),
        overheads=round(overheads, 2),
        marketplace_fee=round(fee, 2),
        estimated_net_profit=round(contribution - overheads - fee, 2),
        weight_utilisation=round(i.weight_kg / payload, 3),
        volume_utilisation=round(i.volume_m3 / volume, 3),
        factors={
            "urgency": URGENCY[i.urgency],
            "demand": round(demand, 3),
            "return_allocation_eur": round(return_allocation, 2),
            "target_margin": i.target_margin,
        },
    )


def total_price(
    model: PricingModel,
    unit_rate: Decimal | None,
    fixed: Decimal | None,
    *,
    distance_km: Decimal,
    weight_kg: int,
    pallets: int,
    volume_m3: Decimal,
) -> Decimal | None:
    """Job total for a pricing model: unit models multiply their rate, the others name a total."""
    quantity = {
        PricingModel.per_km: distance_km,
        PricingModel.per_tonne: Decimal(weight_kg) / 1000,
        PricingModel.per_pallet: Decimal(pallets),
        PricingModel.per_cbm: volume_m3,
        # Contract rates are agreed per kilometre in the rate card.
        PricingModel.contract: distance_km,
    }.get(model)
    if quantity is None or (model == PricingModel.contract and unit_rate is None):
        return fixed
    if unit_rate is None or quantity <= 0:
        return None
    return (unit_rate * quantity).quantize(Decimal("0.01"))


class Point(BaseModel):
    x: float
    revenue: float
    operating_cost: float
    gross_contribution: float
    estimated_net_profit: float


def simulate(i: PriceInputs) -> dict[str, list[Point]]:
    """How contribution responds when one factor changes and everything else stays put."""
    base = price(i)
    calculated = costs(i.model_copy(update={"operating_cost_eur": None})).operating_cost
    offset = base.cost.operating_cost - calculated

    def at(x: float, change: dict, revenue: float) -> Point:
        cost = costs(i.model_copy(update=change | {"operating_cost_eur": None})).operating_cost + offset
        contribution = revenue - cost
        burden = revenue * (i.overhead_percent + i.marketplace_fee_percent) / 100
        return Point(
            x=round(x, 3),
            revenue=round(revenue, 2),
            operating_cost=round(cost, 2),
            gross_contribution=round(contribution, 2),
            estimated_net_profit=round(contribution - burden, 2),
        )

    km_rate = base.price / i.distance_km
    toll_rate = i.toll_eur / i.distance_km
    fuel = [
        at(i.fuel_eur_l * f, {"fuel_eur_l": i.fuel_eur_l * f}, base.price)
        for f in (0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.5)
    ]
    distance = [
        at(
            i.distance_km * f,
            {
                "distance_km": i.distance_km * f,
                "toll_eur": toll_rate * i.distance_km * f,
                "driving_minutes": i.driving_minutes and i.driving_minutes * f,
            },
            km_rate * i.distance_km * f,
        )
        for f in (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)
    ]
    # Revenue follows the share of the vehicle that is sold; the trip costs the same.
    sold = max(base.weight_utilisation, base.volume_utilisation) or 1.0
    utilisation = [at(u, {}, base.price * u / sold) for u in (0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0)]
    return {"fuel_price": fuel, "distance": distance, "utilisation": utilisation}
