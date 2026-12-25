"""Components of an energy system. Every quantity is in the internal unit named in its field."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator

from genii_energy.fields import P, Q, Strict

Status = Literal["in_service", "out_of_service", "planned", "under_construction", "decommissioned"]
Source = Literal["user", "assumed", "synthetic", "imported", "published", "measured"]
GenTech = Literal[
    "csp", "hydro", "tidal", "wave", "geothermal", "biomass", "nuclear", "ccgt", "ocgt", "coal", "chp",
    "waste_to_energy", "diesel", "gas_engine", "hydrogen_turbine", "fuel_cell",
]  # fmt: skip
StorageTechKey = Literal[
    "lithium_ion", "sodium_ion", "flow", "solid_state", "lead_acid", "pumped_hydro", "compressed_air", "thermal", "hydrogen",
]  # fmt: skip
Sector = Literal[
    "residential", "commercial", "industrial", "data_centre", "ev_charging", "heating", "hydrogen", "mixed", "railway",
]  # fmt: skip


class Location(Strict):
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)


class Provenance(Strict):
    source: Source = "user"
    reference: str = ""


class Component(Strict):
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_\-]{0,62}$")
    name: str = Field(min_length=1, max_length=120)
    status: Status = "in_service"
    location: Location | None = None
    provenance: Provenance = Provenance()
    assumed: dict[str, str] = Field(
        default_factory=dict, description="Fields nobody specified, with the reason for the value"
    )
    protection: dict[str, Any] | None = Field(None, description="Relay type, settings and the study they came from")
    tags: list[str] = Field(default_factory=list)
    notes: str = ""

    @property
    def active(self) -> bool:
        return self.status == "in_service"

    def references(self) -> dict[str, str]:
        """Fields that name another component."""
        names = ("substation", "bus", "bus_from", "bus_to", "bus_hv", "bus_lv", "node", "node_from", "node_to", "line")
        return {n: v for n in names if isinstance(v := getattr(self, n, None), str)}


class Substation(Component):
    """A site that holds busbars, transformers and connections."""

    kind: Literal["substation"] = "substation"
    region: str = ""


class Bus(Component):
    """A busbar or an electrical node."""

    kind: Literal["bus"] = "bus"
    substation: str | None = None
    v_nom_kv: float = Q(..., "kV", "Nominal voltage", gt=0, le=1500, primary=True)
    v_min_pu: float = Q(0.95, "pu", "Lowest voltage", gt=0, lt=1.5)
    v_max_pu: float = Q(1.05, "pu", "Highest voltage", gt=0, lt=1.5)
    current: Literal["ac", "dc"] = "ac"
    switchgear: str = Field("", description="Busbar arrangement, for example double busbar")
    fault_rating_ka: float | None = Q(None, "kA", "Switchgear fault rating", gt=0)

    @model_validator(mode="after")
    def _limits(self) -> Bus:
        if self.v_min_pu >= self.v_max_pu:
            raise ValueError("The lowest voltage must be below the highest voltage")
        return self


class Line(Component):
    """An overhead line or cable between two busbars, with one or more circuits."""

    kind: Literal["line"] = "line"
    bus_from: str
    bus_to: str
    length_km: float = Q(..., "km", "Length", gt=0, le=3000, primary=True)
    construction: Literal["overhead", "cable"] = "overhead"
    line_type: str = ""
    r_ohm_per_km: float = Q(..., "ohm/km", "Resistance", ge=0)
    x_ohm_per_km: float = Q(..., "ohm/km", "Reactance", gt=0)
    c_nf_per_km: float = Q(0.0, "nF/km", "Capacitance", ge=0)
    r0_ohm_per_km: float | None = Q(None, "ohm/km", "Zero-sequence resistance", ge=0)
    x0_ohm_per_km: float | None = Q(None, "ohm/km", "Zero-sequence reactance", ge=0)
    c0_nf_per_km: float | None = Q(None, "nF/km", "Zero-sequence capacitance", ge=0)
    max_i_ka: float = Q(..., "kA", "Thermal rating per circuit", gt=0, primary=True)
    circuits: int = P(1, "Circuits", ge=1, le=8)
    transfer_limit_mw: float | None = Q(None, "MW", "Transfer limit for security or stability", gt=0, advanced=True)


class Transformer(Component):
    """A transformer between two voltages, with tap changer when it has one."""

    kind: Literal["transformer"] = "transformer"
    bus_hv: str
    bus_lv: str
    sn_mva: float = Q(..., "MVA", "Rated power", gt=0, primary=True)
    vk_percent: float = Q(..., "%", "Short-circuit voltage", gt=0, lt=100)
    vkr_percent: float = Q(..., "%", "Resistive part of the short-circuit voltage", ge=0, lt=50)
    pfe_kw: float = Q(0.0, "kW", "No-load loss", ge=0)
    i0_percent: float = Q(0.0, "%", "No-load current", ge=0)
    tap_pos: int = P(0, "Tap position")
    tap_min: int = P(-8, "Lowest tap")
    tap_max: int = P(8, "Highest tap")
    tap_step_percent: float = Q(1.25, "%", "Tap step", ge=0, le=10)
    vector_group: str = "YNd11"
    units: int = P(1, "Units in parallel", ge=1, le=12)
    regulates_lv: bool = P(True, "On-load tap changer holds the low-voltage side")
    v_target_pu: float = Q(1.0, "pu", "Voltage held by the tap changer", gt=0.8, lt=1.2)

    @model_validator(mode="after")
    def _shape(self) -> Transformer:
        if self.vkr_percent >= self.vk_percent:
            raise ValueError("The resistive part of the short-circuit voltage must be smaller than the whole")
        if not self.tap_min <= self.tap_pos <= self.tap_max:
            raise ValueError("The tap position is outside the tap range")
        return self


class HvdcLink(Component):
    """A direct-current link between two busbars, or from a busbar to a market abroad."""

    kind: Literal["hvdc_link"] = "hvdc_link"
    bus_from: str
    bus_to: str | None = Field(None, description="Empty when the far end is another market")
    market: str = Field("", description="Market at the far end, for example FR")
    p_max_mw: float = Q(..., "MW", "Capacity", gt=0, primary=True)
    p_mw: float = Q(0.0, "MW", "Scheduled flow into bus_from (import positive)")
    converter: Literal["vsc", "lcc"] = "vsc"
    converter_loss_percent: float = Q(1.0, "%", "Loss in each converter station", ge=0, le=10)
    v_dc_kv: float = Q(320.0, "kV", "DC voltage, pole to ground", gt=0)
    length_km: float = Q(100.0, "km", "Route length", gt=0)
    r_ohm_per_km: float = Q(0.012, "ohm/km", "Resistance of one pole", ge=0)
    market_price_gbp_per_mwh: float = Q(70.0, "GBP/MWh", "Price at the far end")


class Switch(Component):
    """A circuit breaker or disconnector."""

    kind: Literal["switch"] = "switch"
    bus: str
    line: str = Field(description="Line or transformer it disconnects")
    type: Literal["circuit_breaker", "disconnector", "load_break_switch"] = "circuit_breaker"
    closed: bool = True
    rated_ka: float | None = Q(None, "kA", "Rated current", gt=0)
    breaking_ka: float | None = Q(None, "kA", "Breaking current", gt=0)


class Shunt(Component):
    """A capacitor bank or reactor."""

    kind: Literal["shunt"] = "shunt"
    bus: str
    q_mvar: float = Q(..., "Mvar", "Reactive power at nominal voltage (positive supplies the network)", primary=True)
    steps: int = P(1, "Steps in service", ge=0)


class ExternalGrid(Component):
    """The network beyond the model. It holds voltage and frequency and has a limit in each direction."""

    kind: Literal["external_grid"] = "external_grid"
    bus: str
    vm_pu: float = Q(1.0, "pu", "Voltage", gt=0.8, lt=1.2)
    s_sc_max_mva: float = Q(20000.0, "MVA", "Highest fault level", gt=0)
    s_sc_min_mva: float = Q(10000.0, "MVA", "Lowest fault level", gt=0)
    rx_max: float = P(0.1, "R/X of the source", ge=0)
    import_max_mw: float = Q(1000.0, "MW", "Import limit", ge=0, primary=True)
    export_max_mw: float = Q(1000.0, "MW", "Export limit", ge=0)
    price_gbp_per_mwh: float = Q(75.0, "GBP/MWh", "Price of imported energy")


class Generator(Component):
    """A dispatchable or nuclear unit."""

    kind: Literal["generator"] = "generator"
    bus: str
    technology: GenTech
    p_max_mw: float = Q(..., "MW", "Installed capacity", gt=0, primary=True)
    p_min_mw: float = Q(0.0, "MW", "Minimum stable generation", ge=0, hints=("minimum",))
    p_mw: float | None = Q(None, "MW", "Output set for single studies", ge=0)
    efficiency: float = P(0.4, "Efficiency at rated output (net calorific value)", gt=0, le=1)
    ramp_mw_per_h: float = Q(..., "MW", "Ramp in one hour", gt=0)
    min_up_h: int = P(0, "Minimum up time, hours", ge=0)
    min_down_h: int = P(0, "Minimum down time, hours", ge=0)
    start_cost_gbp: float = Q(0.0, "GBP", "Cost of a start", ge=0)
    start_hours: float = Q(0.0, "h", "Time to start", ge=0)
    availability: float = P(0.9, "Availability", gt=0, le=1)
    outages: list[tuple[int, int]] = Field(
        default_factory=list, description="Planned outages as (first hour, last hour)"
    )
    fuel: str = "none"
    fuel_price_gbp_per_mwh: float | None = Q(None, "GBP/MWh", "Fuel price, if not the catalogue price")
    variable_opex_gbp_per_mwh: float = Q(0.0, "GBP/MWh", "Variable operating cost", ge=0)
    vm_pu: float = Q(1.0, "pu", "Voltage set point", gt=0.8, lt=1.2)
    voltage_control: bool = True
    condenser: bool = P(
        False, "Synchronous condenser: turns at zero output to supply reactive power, inertia and fault current"
    )
    q_min_mvar: float | None = Q(None, "Mvar", "Lowest reactive power")
    q_max_mvar: float | None = Q(None, "Mvar", "Highest reactive power")
    inertia_h_s: float = Q(0.0, "s", "Inertia constant on the machine rating", ge=0, le=20)
    xdss_pu: float = Q(0.2, "pu", "Subtransient reactance", gt=0)
    xd_transient_pu: float = Q(0.3, "pu", "Transient reactance", gt=0)
    power_factor: float = P(0.9, "Rated power factor", gt=0, le=1)

    @model_validator(mode="after")
    def _range(self) -> Generator:
        if self.p_min_mw > self.p_max_mw:
            raise ValueError("Minimum stable generation is above the installed capacity")
        return self

    @property
    def sn_mva(self) -> float:
        return self.p_max_mw / self.power_factor


class WindFarm(Component):
    """Turbines of one type that share a connection."""

    kind: Literal["wind_farm"] = "wind_farm"
    bus: str
    offshore: bool = False
    p_max_mw: float = Q(..., "MW", "Installed capacity", gt=0, primary=True)
    p_mw: float | None = Q(None, "MW", "Output set for single studies", ge=0)
    turbine: str = "onshore_5"
    turbines: int = P(..., "Number of turbines", ge=1, le=5000)
    spacing_d: float = P(7.0, "Spacing in rotor diameters", ge=2, le=20)
    mean_wind_ms: float = Q(8.0, "m/s", "Mean wind at hub height", gt=0, lt=20)
    weibull_k: float = P(2.1, "Weibull shape", gt=0.8, lt=5)
    availability: float = P(0.96, "Availability", gt=0, le=1)
    electrical_loss: float = P(0.03, "Collection losses", ge=0, lt=0.3)
    export_limit_mw: float | None = Q(None, "MW", "Export limit", gt=0, hints=("export", "limit"))
    power_factor: float = P(1.0, "Power factor at the connection", gt=0, le=1)


class SolarFarm(Component):
    """Panels and inverters that share a connection."""

    kind: Literal["solar_farm"] = "solar_farm"
    bus: str
    p_ac_mw: float = Q(..., "MW", "Inverter capacity", gt=0, primary=True)
    p_dc_mw: float = Q(..., "MW", "Module capacity", gt=0)
    p_mw: float | None = Q(None, "MW", "Output set for single studies", ge=0)
    tilt_deg: float = Q(30.0, "deg", "Tilt", ge=0, le=90)
    azimuth_deg: float = Q(180.0, "deg", "Azimuth, clockwise from north", ge=0, le=360)
    tracking: bool = False
    temperature_coefficient: float = P(-0.0035, "Power change per degree", gt=-0.02, le=0)
    inverter_efficiency: float = P(0.97, "Inverter efficiency", gt=0, le=1)
    system_loss: float = P(0.10, "Soiling, mismatch, shading and wiring losses", ge=0, lt=0.6)
    degradation_per_year: float = P(0.005, "Degradation a year", ge=0, lt=0.1)
    export_limit_mw: float | None = Q(None, "MW", "Export limit", gt=0, hints=("export", "limit"))
    power_factor: float = P(1.0, "Power factor at the connection", gt=0, le=1)


class Storage(Component):
    """A battery, pumped storage or other electrical store. Power and energy are separate quantities."""

    kind: Literal["storage"] = "storage"
    bus: str
    technology: StorageTechKey = "lithium_ion"
    p_discharge_mw: float = Q(..., "MW", "Discharge power", gt=0, primary=True)
    p_charge_mw: float = Q(..., "MW", "Charge power", gt=0)
    e_mwh: float = Q(..., "MWh", "Energy capacity", gt=0, primary=True)
    p_mw: float | None = Q(None, "MW", "Output set for single studies (charging negative)")
    charge_efficiency: float = P(0.94, "Charge efficiency", gt=0, le=1)
    discharge_efficiency: float = P(0.94, "Discharge efficiency", gt=0, le=1)
    soc_min: float = P(0.05, "Lowest state of charge", ge=0, lt=1)
    soc_max: float = P(0.95, "Highest state of charge", gt=0, le=1)
    soc_initial: float = P(0.5, "State of charge at the start", ge=0, le=1)
    self_discharge_per_day: float = P(0.001, "Self-discharge a day", ge=0, lt=0.5)
    auxiliary_mw: float = Q(0.0, "MW", "Auxiliary load", ge=0)
    grid_forming: bool = P(False, "Grid-forming inverter")
    power_factor: float = P(0.95, "Rated power factor", gt=0, le=1)

    @model_validator(mode="after")
    def _window(self) -> Storage:
        if self.soc_min >= self.soc_max:
            raise ValueError("The lowest state of charge must be below the highest")
        if not self.soc_min <= self.soc_initial <= self.soc_max:
            raise ValueError("The initial state of charge is outside the operating window")
        return self

    @property
    def hours(self) -> float:
        return self.e_mwh / self.p_discharge_mw


class HydrogenNode(Component):
    """A point of a hydrogen network, with its demand."""

    kind: Literal["hydrogen_node"] = "hydrogen_node"
    demand_kg_per_h: float = Q(0.0, "kg/h", "Hydrogen demand", ge=0, primary=True)
    p_min_bar: float = Q(20.0, "bar", "Lowest pressure", gt=0)
    p_max_bar: float = Q(80.0, "bar", "Highest pressure", gt=0)
    use: str = Field("", description="Industry, refuelling, power, export")


class Electrolyser(Component):
    """Turns electricity into hydrogen."""

    kind: Literal["electrolyser"] = "electrolyser"
    bus: str
    node: str | None = None
    technology: Literal["pem", "alkaline", "soec"] = "pem"
    p_max_mw: float = Q(..., "MW", "Rated electrical input", gt=0, primary=True)
    p_mw: float | None = Q(None, "MW", "Input set for single studies", ge=0)
    kwh_per_kg: float = Q(53.0, "kWh/kg", "System consumption at rated load", gt=39.4 * 0.85, lt=100)
    min_load: float = P(0.1, "Minimum load, share of rated", ge=0, lt=1)
    pressure_bar: float = Q(30.0, "bar", "Outlet pressure", gt=0)
    water_l_per_kg: float = P(12.0, "Water, litres per kg", ge=8.9)
    availability: float = P(0.96, "Availability", gt=0, le=1)


class HydrogenStore(Component):
    """Tanks, a cavern or another store of hydrogen."""

    kind: Literal["hydrogen_store"] = "hydrogen_store"
    node: str
    technology: Literal["tank", "salt_cavern", "linepack", "liquid"] = "tank"
    capacity_kg: float = Q(..., "kg", "Working capacity", gt=0, primary=True)
    p_max_bar: float = Q(200.0, "bar", "Highest pressure", gt=0)
    p_min_bar: float = Q(20.0, "bar", "Lowest pressure", gt=0)
    level_initial: float = P(0.5, "Level at the start", ge=0, le=1)
    max_rate_kg_per_h: float | None = Q(None, "kg/h", "Largest injection or withdrawal", gt=0)


class HydrogenPipeline(Component):
    """A pipeline between two hydrogen nodes."""

    kind: Literal["hydrogen_pipeline"] = "hydrogen_pipeline"
    node_from: str
    node_to: str
    length_km: float = Q(..., "km", "Length", gt=0, primary=True)
    diameter_mm: float = Q(..., "mm", "Inner diameter", gt=10, primary=True)
    roughness_mm: float = Q(0.02, "mm", "Roughness", gt=0)
    p_max_bar: float = Q(80.0, "bar", "Design pressure", gt=0)


class Load(Component):
    """Demand at a busbar."""

    kind: Literal["load"] = "load"
    bus: str
    p_mw: float = Q(..., "MW", "Peak demand", ge=0, primary=True)
    q_mvar: float | None = Q(None, "Mvar", "Reactive demand at peak")
    power_factor: float = P(0.97, "Power factor when reactive demand is not given", gt=0, le=1)
    sector: Sector = "mixed"
    industry: str = ""
    load_factor: float = P(0.6, "Mean over peak", gt=0, le=1)
    flexible_share: float = P(0.0, "Share that can move or stop", ge=0, le=1)
    growth_per_year: float = P(0.0, "Growth a year", ge=-0.2, le=0.5)

    @property
    def reactive_mvar(self) -> float:
        if self.q_mvar is not None:
            return self.q_mvar
        return self.p_mw * (1 / self.power_factor**2 - 1) ** 0.5


class DistributionNetwork(Component):
    """The feeders and customers below a busbar, as one component with its own three-phase model."""

    kind: Literal["distribution_network"] = "distribution_network"
    bus: str
    p_peak_mw: float = Q(..., "MW", "Peak demand", gt=0, primary=True)
    v_primary_kv: float = Q(11.0, "kV", "Feeder voltage", gt=0)
    v_low_kv: float = Q(0.4, "kV", "Low voltage", gt=0)
    primary_substations: int = P(1, "Primary substations, all alike", ge=1, le=200)
    primary_mva: float = Q(48.0, "MVA", "Capacity of each primary substation", gt=0)
    feeders: int = P(6, "Feeders from each primary substation", ge=1, le=60)
    feeder_length_km: float = Q(4.0, "km", "Feeder length", gt=0, le=80)
    substations_per_feeder: int = P(8, "Secondary substations on a feeder", ge=1, le=40)
    feeder_type: str = "cable_11_300"
    transformer_kva: float = Q(500.0, "kVA", "Secondary transformer rating", gt=0)
    lv_type: str = "cable_04_185"
    lv_length_m: float = Q(200.0, "m", "Low-voltage feeder length", gt=0, le=2000)
    customers: int = P(20000, "Customers", ge=1)
    power_factor: float = P(0.97, "Power factor", gt=0, le=1)
    load_factor: float = P(0.55, "Mean over peak", gt=0, le=1)
    phase_split: tuple[float, float, float] = P((0.36, 0.33, 0.31), "Share of single-phase load on each phase")
    pv_mw: float = Q(0.0, "MW", "Embedded solar", ge=0)
    ev_chargers: int = P(0, "Electric vehicle chargers", ge=0)
    battery_mw: float = Q(0.0, "MW", "Local battery power", ge=0)
    battery_mwh: float = Q(0.0, "MWh", "Local battery energy", ge=0)

    @field_validator("phase_split")
    @classmethod
    def _sum(cls, v: tuple[float, float, float]) -> tuple[float, float, float]:
        if abs(sum(v) - 1) > 1e-6 or min(v) < 0:
            raise ValueError("The phase shares must be positive and add up to 1")
        return v

    @property
    def reactive_mvar(self) -> float:
        return self.p_peak_mw * (1 / self.power_factor**2 - 1) ** 0.5


AnyComponent = Annotated[
    Substation | Bus | Line | Transformer | HvdcLink | Switch | Shunt | ExternalGrid | Generator | WindFarm | SolarFarm
    | Storage | HydrogenNode | Electrolyser | HydrogenStore | HydrogenPipeline | Load | DistributionNetwork,
    Field(discriminator="kind"),
]  # fmt: skip

KINDS: dict[str, type[Component]] = {
    cls.model_fields["kind"].default: cls
    for cls in (
        Substation, Bus, Line, Transformer, HvdcLink, Switch, Shunt, ExternalGrid, Generator, WindFarm, SolarFarm, Storage,
        HydrogenNode, Electrolyser, HydrogenStore, HydrogenPipeline, Load, DistributionNetwork,
    )
}  # fmt: skip


def slug(text: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return text[:58] or "item"
