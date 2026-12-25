"""Equipment and technology defaults.

Each entry says where its values come from. `published` values name a document. `representative` values are typical of
the equipment class and are meant to be replaced by manufacturer data. `illustrative` values are planning assumptions of a
plausible size, not taken from a published table.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

IPCC_2006 = "IPCC 2006 Guidelines, Vol. 2, Ch. 2, Table 2.2, default CO2 factors on a net calorific value basis"
IPCC_AR5 = "IPCC AR5 WGIII (2014), Annex III, Table A.III.2, median lifecycle emissions"
DESNZ_2026 = (
    "UK Government GHG conversion factors 2026 (DESNZ), read from secondary publications; confirm in the official file"
)
DESNZ_2025 = (
    "UK Government GHG conversion factors 2025 (DESNZ), read from secondary publications; confirm in the official file"
)
REPRESENTATIVE = "Representative of the equipment class; replace with manufacturer data"
ILLUSTRATIVE = "Illustrative planning assumption, not from a published table; replace with project data"


# --- Emission factors ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EmissionFactor:
    key: str
    label: str
    value: float
    unit: str
    boundary: str
    source: str
    basis: str = ""


EMISSION_FACTORS: dict[str, EmissionFactor] = {
    f.key: f
    for f in [
        EmissionFactor(
            "natural_gas",
            "Natural gas, combustion",
            56.1 * 3.6 / 1000,
            "tCO2e/MWh",
            "Scope 1, CO2 only",
            IPCC_2006,
            "net calorific value",
        ),
        EmissionFactor(
            "coal",
            "Other bituminous coal, combustion",
            94.6 * 3.6 / 1000,
            "tCO2e/MWh",
            "Scope 1, CO2 only",
            IPCC_2006,
            "net calorific value",
        ),
        EmissionFactor(
            "diesel",
            "Gas/diesel oil, combustion",
            74.1 * 3.6 / 1000,
            "tCO2e/MWh",
            "Scope 1, CO2 only",
            IPCC_2006,
            "net calorific value",
        ),
        EmissionFactor(
            "waste",
            "Municipal waste, non-biomass fraction",
            91.7 * 3.6 / 1000,
            "tCO2e/MWh",
            "Scope 1, CO2 only",
            IPCC_2006,
            "net calorific value",
        ),
        EmissionFactor(
            "biomass_biogenic",
            "Wood, combustion (biogenic, reported outside the scopes)",
            112.0 * 3.6 / 1000,
            "tCO2e/MWh",
            "Outside scopes",
            IPCC_2006,
            "net calorific value",
        ),
        EmissionFactor(
            "grid_gb_2026",
            "UK electricity generated, 2026",
            0.13096,
            "tCO2e/MWh",
            "Scope 2, location based",
            DESNZ_2026,
        ),
        EmissionFactor(
            "grid_gb_td_2026",
            "UK electricity, transmission and distribution losses, 2026",
            0.01299,
            "tCO2e/MWh",
            "Scope 3, category 3",
            DESNZ_2026,
        ),
        EmissionFactor(
            "grid_gb_2025",
            "UK electricity generated, 2025",
            0.17700,
            "tCO2e/MWh",
            "Scope 2, location based",
            DESNZ_2025,
        ),
        EmissionFactor(
            "grid_gb_td_2025",
            "UK electricity, transmission and distribution losses, 2025",
            0.01853,
            "tCO2e/MWh",
            "Scope 3, category 3",
            DESNZ_2025,
        ),
        EmissionFactor(
            "gas_upstream",
            "Natural gas supply before combustion",
            0.030,
            "tCO2e/MWh",
            "Scope 3, category 3",
            ILLUSTRATIVE,
            "net calorific value",
        ),
        EmissionFactor(
            "steel_primary", "Primary steel, blast furnace route", 2.0, "tCO2e/t", "Scope 3, category 1", ILLUSTRATIVE
        ),
        EmissionFactor(
            "diesel_truck",
            "Road freight, articulated lorry",
            0.08,
            "tCO2e/1000 t km",
            "Scope 3, category 4",
            ILLUSTRATIVE,
        ),
    ]
}

LIFECYCLE: dict[str, EmissionFactor] = {
    key: EmissionFactor(f"lifecycle_{key}", f"{label}, lifecycle", value / 1000, "tCO2e/MWh", "Lifecycle, per MWh generated", IPCC_AR5)
    for key, label, value in [
        ("nuclear", "Nuclear", 12), ("wind_offshore", "Offshore wind", 12), ("wind_onshore", "Onshore wind", 11),
        ("solar_pv", "Solar PV, utility scale", 48), ("solar_rooftop", "Solar PV, rooftop", 41), ("csp", "Concentrated solar", 27),
        ("hydro", "Hydropower", 24), ("tidal", "Ocean energy", 17), ("wave", "Ocean energy", 17), ("geothermal", "Geothermal", 38),
        ("biomass", "Dedicated biomass", 230), ("ccgt", "Combined-cycle gas", 490), ("coal", "Pulverised coal", 820),
    ]
}  # fmt: skip


# --- Fuels -----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fuel:
    key: str
    label: str
    price_gbp_per_mwh: float
    """Per MWh of fuel, net calorific value."""
    ef_key: str | None
    source: str = ILLUSTRATIVE

    @property
    def emission_t_per_mwh(self) -> float:
        return EMISSION_FACTORS[self.ef_key].value if self.ef_key else 0.0


FUELS: dict[str, Fuel] = {
    f.key: f
    for f in [
        Fuel("natural_gas", "Natural gas", 33.0, "natural_gas"),
        Fuel("coal", "Coal", 13.0, "coal"),
        Fuel("diesel", "Diesel", 75.0, "diesel"),
        Fuel("uranium", "Nuclear fuel", 2.2, None),
        Fuel("biomass", "Wood pellets", 28.0, None),
        Fuel("waste", "Municipal waste", -10.0, "waste"),
        Fuel("hydrogen", "Hydrogen", 120.0, None),
        Fuel("none", "No fuel", 0.0, None),
    ]
}


# --- Generation ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GenerationTech:
    key: str
    label: str
    group: str
    fuel: str
    efficiency: float
    p_min_pu: float
    ramp_pu_per_h: float
    min_up_h: int
    min_down_h: int
    start_hours: float
    start_cost_gbp_per_mw: float
    availability: float
    capacity_factor: float
    capex_gbp_per_kw: float
    fixed_opex_gbp_per_kw_year: float
    variable_opex_gbp_per_mwh: float
    life_years: int
    build_years: int
    decommissioning_gbp_per_kw: float
    inertia_h_s: float
    synchronous: bool
    dispatchable: bool
    source: str = ILLUSTRATIVE


def _g(*a: Any, **k: Any) -> GenerationTech:
    return GenerationTech(*a, **k)


GENERATION: dict[str, GenerationTech] = {
    t.key: t
    for t in [
        #  key, label, group, fuel, eff, pmin, ramp/h, up, down, start h, start £/MW, avail, CF, capex, fixed, var, life, build, decom, H, sync, disp
        _g(
            "wind_offshore",
            "Offshore wind",
            "renewable",
            "none",
            1.0,
            0,
            1,
            0,
            0,
            0,
            0,
            0.95,
            0.48,
            2600,
            80,
            2,
            30,
            3,
            120,
            0,
            False,
            False,
        ),
        _g(
            "wind_onshore",
            "Onshore wind",
            "renewable",
            "none",
            1.0,
            0,
            1,
            0,
            0,
            0,
            0,
            0.97,
            0.32,
            1400,
            35,
            5,
            25,
            2,
            50,
            0,
            False,
            False,
        ),
        _g(
            "solar_pv",
            "Solar PV",
            "renewable",
            "none",
            1.0,
            0,
            1,
            0,
            0,
            0,
            0,
            0.99,
            0.11,
            600,
            10,
            0,
            35,
            1,
            20,
            0,
            False,
            False,
        ),
        _g(
            "csp",
            "Concentrated solar",
            "renewable",
            "none",
            0.38,
            0.2,
            1,
            1,
            1,
            1,
            20,
            0.95,
            0.35,
            4500,
            60,
            3,
            30,
            3,
            80,
            4,
            True,
            True,
        ),
        _g(
            "hydro",
            "Hydroelectric",
            "renewable",
            "none",
            0.90,
            0.1,
            1,
            0,
            0,
            0.1,
            0,
            0.95,
            0.38,
            3200,
            45,
            5,
            60,
            5,
            0,
            3.5,
            True,
            True,
        ),
        _g(
            "tidal",
            "Tidal stream",
            "renewable",
            "none",
            1.0,
            0,
            1,
            0,
            0,
            0,
            0,
            0.92,
            0.35,
            5500,
            170,
            6,
            25,
            3,
            200,
            0,
            False,
            False,
        ),
        _g(
            "wave",
            "Wave",
            "renewable",
            "none",
            1.0,
            0,
            1,
            0,
            0,
            0,
            0,
            0.90,
            0.28,
            7000,
            220,
            8,
            20,
            3,
            200,
            0,
            False,
            False,
        ),
        _g(
            "geothermal",
            "Geothermal",
            "renewable",
            "none",
            0.12,
            0.3,
            0.5,
            8,
            8,
            4,
            20,
            0.92,
            0.85,
            7000,
            120,
            5,
            30,
            5,
            100,
            4,
            True,
            True,
        ),
        _g(
            "biomass",
            "Biomass",
            "renewable",
            "biomass",
            0.36,
            0.4,
            0.6,
            6,
            6,
            4,
            60,
            0.88,
            0.75,
            2800,
            90,
            8,
            25,
            3,
            60,
            4.5,
            True,
            True,
        ),
        _g(
            "nuclear",
            "Nuclear fission",
            "conventional",
            "uranium",
            0.36,
            0.6,
            0.15,
            24,
            24,
            24,
            120,
            0.90,
            0.90,
            9000,
            110,
            5,
            60,
            10,
            900,
            6,
            True,
            True,
        ),
        _g(
            "ccgt",
            "Combined-cycle gas turbine",
            "conventional",
            "natural_gas",
            0.58,
            0.45,
            0.6,
            4,
            4,
            2.5,
            45,
            0.93,
            0.50,
            850,
            20,
            3,
            25,
            3,
            20,
            5,
            True,
            True,
        ),
        _g(
            "ocgt",
            "Open-cycle gas turbine",
            "conventional",
            "natural_gas",
            0.38,
            0.2,
            1,
            1,
            1,
            0.3,
            25,
            0.95,
            0.06,
            550,
            12,
            5,
            25,
            2,
            15,
            4,
            True,
            True,
        ),
        _g(
            "coal",
            "Coal steam",
            "conventional",
            "coal",
            0.40,
            0.4,
            0.4,
            8,
            8,
            6,
            90,
            0.88,
            0.50,
            2200,
            55,
            4,
            35,
            4,
            60,
            5,
            True,
            True,
        ),
        _g(
            "chp",
            "Combined heat and power",
            "conventional",
            "natural_gas",
            0.38,
            0.4,
            0.8,
            3,
            2,
            1,
            30,
            0.94,
            0.70,
            1000,
            35,
            6,
            20,
            2,
            20,
            3,
            True,
            True,
        ),
        _g(
            "waste_to_energy",
            "Waste to energy",
            "conventional",
            "waste",
            0.25,
            0.5,
            0.5,
            12,
            12,
            6,
            60,
            0.90,
            0.80,
            7500,
            280,
            15,
            30,
            3,
            150,
            4,
            True,
            True,
        ),
        _g(
            "diesel",
            "Diesel engine",
            "conventional",
            "diesel",
            0.40,
            0.25,
            1,
            0,
            0,
            0.02,
            5,
            0.97,
            0.03,
            500,
            12,
            12,
            20,
            1,
            10,
            1.5,
            True,
            True,
        ),
        _g(
            "gas_engine",
            "Gas engine",
            "conventional",
            "natural_gas",
            0.42,
            0.3,
            1,
            1,
            1,
            0.1,
            10,
            0.95,
            0.30,
            700,
            18,
            8,
            20,
            1,
            10,
            1.5,
            True,
            True,
        ),
        _g(
            "hydrogen_turbine",
            "Hydrogen turbine",
            "hydrogen",
            "hydrogen",
            0.55,
            0.4,
            0.8,
            3,
            3,
            1,
            45,
            0.93,
            0.15,
            1000,
            22,
            4,
            25,
            3,
            20,
            5,
            True,
            True,
        ),
        _g(
            "fuel_cell",
            "Fuel cell",
            "hydrogen",
            "hydrogen",
            0.50,
            0.1,
            1,
            0,
            0,
            0.05,
            2,
            0.95,
            0.30,
            2200,
            60,
            5,
            12,
            1,
            20,
            0,
            False,
            True,
        ),
    ]
}


# --- Storage ---------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class StorageTech:
    key: str
    label: str
    charge_efficiency: float
    discharge_efficiency: float
    soc_min: float
    soc_max: float
    self_discharge_per_day: float
    auxiliary_pu: float
    """Continuous auxiliary load as a share of rated power."""
    cycle_life: float
    """Full cycles at the reference depth of discharge to end of life."""
    reference_dod: float
    dod_exponent: float
    calendar_fade_per_year: float
    end_of_life_capacity: float
    capex_gbp_per_kw: float
    capex_gbp_per_kwh: float
    fixed_opex_gbp_per_kw_year: float
    variable_opex_gbp_per_mwh: float
    life_years: int
    replacement_share: float
    """Share of the energy capex to pay when the storage medium is replaced."""
    typical_hours: float
    source: str = ILLUSTRATIVE

    @property
    def round_trip_efficiency(self) -> float:
        return self.charge_efficiency * self.discharge_efficiency


STORAGE: dict[str, StorageTech] = {
    t.key: t
    for t in [
        StorageTech(
            "lithium_ion",
            "Lithium-ion",
            0.94,
            0.94,
            0.05,
            0.95,
            0.001,
            0.005,
            6000,
            0.80,
            1.4,
            0.012,
            0.70,
            180,
            160,
            7,
            0.5,
            20,
            0.6,
            2,
        ),
        StorageTech(
            "sodium_ion",
            "Sodium-ion",
            0.93,
            0.93,
            0.05,
            0.95,
            0.001,
            0.005,
            4500,
            0.80,
            1.3,
            0.015,
            0.70,
            180,
            140,
            7,
            0.5,
            18,
            0.6,
            2,
        ),
        StorageTech(
            "flow",
            "Vanadium flow",
            0.86,
            0.86,
            0.0,
            1.0,
            0.002,
            0.015,
            15000,
            1.0,
            1.0,
            0.004,
            0.80,
            450,
            230,
            12,
            0.5,
            25,
            0.2,
            6,
        ),
        StorageTech(
            "solid_state",
            "Solid-state (scenario)",
            0.96,
            0.96,
            0.02,
            0.98,
            0.0005,
            0.004,
            8000,
            0.90,
            1.3,
            0.010,
            0.70,
            180,
            260,
            7,
            0.5,
            20,
            0.6,
            2,
        ),
        StorageTech(
            "lead_acid",
            "Lead-acid",
            0.88,
            0.90,
            0.40,
            1.0,
            0.003,
            0.004,
            1200,
            0.50,
            1.2,
            0.030,
            0.80,
            150,
            130,
            8,
            1.0,
            10,
            0.8,
            4,
        ),
        StorageTech(
            "pumped_hydro",
            "Pumped hydro",
            0.88,
            0.89,
            0.05,
            1.0,
            0.0,
            0.002,
            50000,
            1.0,
            1.0,
            0.0,
            0.95,
            1300,
            25,
            15,
            0.5,
            60,
            0.1,
            8,
        ),
        StorageTech(
            "compressed_air",
            "Compressed air",
            0.76,
            0.80,
            0.1,
            1.0,
            0.002,
            0.005,
            20000,
            1.0,
            1.0,
            0.002,
            0.90,
            1100,
            40,
            14,
            1.0,
            35,
            0.2,
            8,
        ),
        StorageTech(
            "thermal",
            "Thermal, resistive with steam cycle",
            0.98,
            0.42,
            0.0,
            1.0,
            0.01,
            0.005,
            15000,
            1.0,
            1.0,
            0.002,
            0.90,
            900,
            25,
            18,
            1.0,
            30,
            0.2,
            10,
        ),
        StorageTech(
            "hydrogen",
            "Hydrogen, electrolyser and turbine",
            0.64,
            0.52,
            0.05,
            1.0,
            0.0,
            0.005,
            20000,
            1.0,
            1.0,
            0.0,
            0.95,
            1900,
            2,
            45,
            2.0,
            25,
            0.2,
            200,
        ),
    ]
}


# --- Hydrogen --------------------------------------------------------------------------------------------------------

H2_LHV_KWH_PER_KG = 33.33
H2_HHV_KWH_PER_KG = 39.41


@dataclass(frozen=True)
class ElectrolyserTech:
    key: str
    label: str
    system_kwh_per_kg: float
    """System consumption at rated load, start of life, including balance of plant."""
    heat_kwh_per_kg: float
    min_load: float
    part_load_gain: float
    """Fall in specific consumption from rated load to the best point."""
    water_l_per_kg: float
    temperature_c: float
    pressure_bar: float
    degradation_per_1000h: float
    stack_life_h: float
    availability: float
    capex_gbp_per_kw: float
    fixed_opex_share: float
    stack_share: float
    ramp_pu_per_min: float
    source: str = ILLUSTRATIVE


ELECTROLYSERS: dict[str, ElectrolyserTech] = {
    t.key: t
    for t in [
        ElectrolyserTech("pem", "PEM", 53.0, 0.0, 0.10, 0.07, 12.0, 70, 30, 0.0019, 70000, 0.96, 1500, 0.03, 0.40, 1.0),
        ElectrolyserTech(
            "alkaline", "Alkaline", 51.5, 0.0, 0.20, 0.05, 11.0, 80, 16, 0.0012, 85000, 0.96, 1200, 0.03, 0.40, 0.3
        ),
        ElectrolyserTech(
            "soec", "Solid oxide", 40.0, 9.0, 0.30, 0.02, 10.0, 750, 1.5, 0.0050, 25000, 0.93, 2400, 0.04, 0.35, 0.05
        ),
    ]
}


@dataclass(frozen=True)
class ReformerTech:
    key: str
    label: str
    efficiency_lhv: float
    capture_rate: float
    power_kwh_per_kg: float
    capex_gbp_per_kw_h2: float
    fixed_opex_share: float
    source: str = ILLUSTRATIVE


REFORMERS: dict[str, ReformerTech] = {
    t.key: t
    for t in [
        ReformerTech("smr", "Steam methane reforming", 0.74, 0.0, 0.3, 480, 0.04),
        ReformerTech("smr_ccs", "Steam methane reforming with capture", 0.69, 0.90, 1.5, 900, 0.04),
        ReformerTech("atr_ccs", "Autothermal reforming with capture", 0.76, 0.95, 2.6, 850, 0.04),
    ]
}


# --- Conductors, cables and transformers -----------------------------------------------------------------------------


@dataclass(frozen=True)
class LineType:
    key: str
    label: str
    v_kv: float
    construction: str
    r_ohm_per_km: float
    x_ohm_per_km: float
    c_nf_per_km: float
    max_i_ka: float
    r0_ohm_per_km: float
    x0_ohm_per_km: float
    c0_nf_per_km: float
    capex_gbp_per_km: float
    source: str = REPRESENTATIVE


def _l(key: str, label: str, v: float, build: str, r: float, x: float, c: float, i: float, capex: float) -> LineType:
    if v < 1:  # Four-wire: the zero-sequence path returns in a neutral of the same section.
        zero = (4 * r, x, c)
    elif build == "overhead":
        zero = (r + 0.15, 3.0 * x, 0.6 * c)
    elif build == "cable":
        zero = (r + 0.12, 0.6 * x, c)
    else:
        zero = (r, x, c)
    return LineType(key, label, v, build, r, x, c, i, *zero, capex)


LINE_TYPES: dict[str, LineType] = {
    t.key: t
    for t in [
        _l("ohl_400_quad", "400 kV overhead, 4 x 400 mm2", 400, "overhead", 0.018, 0.27, 13.6, 3.20, 2_200_000),
        _l("ohl_275_twin", "275 kV overhead, 2 x 400 mm2", 275, "overhead", 0.036, 0.32, 11.6, 1.90, 1_500_000),
        _l("ohl_132_twin", "132 kV overhead, 2 x 175 mm2", 132, "overhead", 0.089, 0.30, 12.2, 0.98, 900_000),
        _l("ohl_132_single", "132 kV overhead, 1 x 175 mm2", 132, "overhead", 0.178, 0.40, 9.2, 0.49, 650_000),
        _l("ohl_33", "33 kV overhead, 150 mm2", 33, "overhead", 0.222, 0.37, 9.7, 0.40, 110_000),
        _l("ohl_11", "11 kV overhead, 100 mm2", 11, "overhead", 0.32, 0.36, 10.0, 0.30, 60_000),
        _l("ohl_04", "0.4 kV aerial bundled, 95 mm2", 0.4, "overhead", 0.32, 0.085, 0.0, 0.21, 45_000),
        _l("cable_400", "400 kV cable, 2500 mm2 Cu", 400, "cable", 0.013, 0.17, 220, 1.70, 11_000_000),
        _l("cable_275", "275 kV cable, 2000 mm2 Cu", 275, "cable", 0.015, 0.16, 230, 1.55, 7_000_000),
        _l("cable_220_subsea", "220 kV subsea cable, 1000 mm2 Cu", 220, "cable", 0.030, 0.12, 190, 0.95, 1_900_000),
        _l("cable_132", "132 kV cable, 1000 mm2 Al", 132, "cable", 0.038, 0.13, 240, 0.90, 1_900_000),
        _l("cable_66_subsea", "66 kV array cable, 630 mm2 Al", 66, "cable", 0.063, 0.12, 280, 0.72, 750_000),
        _l("cable_33", "33 kV cable, 400 mm2 Al", 33, "cable", 0.100, 0.11, 270, 0.56, 350_000),
        _l("cable_11_300", "11 kV cable, 300 mm2 Al", 11, "cable", 0.130, 0.09, 520, 0.43, 170_000),
        _l("cable_11_185", "11 kV cable, 185 mm2 Al", 11, "cable", 0.211, 0.10, 430, 0.33, 140_000),
        _l("cable_11_95", "11 kV cable, 95 mm2 Al", 11, "cable", 0.411, 0.11, 330, 0.22, 115_000),
        _l("cable_04_300", "0.4 kV cable, 300 mm2 Al", 0.4, "cable", 0.100, 0.073, 0.0, 0.465, 120_000),
        _l("cable_04_185", "0.4 kV cable, 185 mm2 Al", 0.4, "cable", 0.164, 0.074, 0.0, 0.355, 100_000),
        _l("cable_04_95", "0.4 kV cable, 95 mm2 Al", 0.4, "cable", 0.320, 0.075, 0.0, 0.235, 85_000),
        _l("cable_04_35", "0.4 kV service cable, 35 mm2 Al", 0.4, "cable", 0.868, 0.080, 0.0, 0.120, 60_000),
    ]
}


def line_type_for(v_kv: float, construction: str = "overhead", min_ka: float = 0.0) -> LineType:
    """The type of the nearest voltage class with at least the rating asked for, or the largest there is."""
    of_kind = [t for t in LINE_TYPES.values() if t.construction == construction] or list(LINE_TYPES.values())
    nearest = min({t.v_kv for t in of_kind}, key=lambda v: abs(v - v_kv) / max(v, v_kv))
    choices = sorted((t for t in of_kind if t.v_kv == nearest), key=lambda t: t.max_i_ka)
    return next((t for t in choices if t.max_i_ka >= min_ka), choices[-1])


@dataclass(frozen=True)
class TransformerType:
    key: str
    label: str
    hv_kv: float
    lv_kv: float
    sn_mva: float
    vk_percent: float
    vkr_percent: float
    pfe_kw: float
    i0_percent: float
    tap_step_percent: float
    tap_min: int
    tap_max: int
    vector_group: str
    capex_gbp: float
    source: str = REPRESENTATIVE


TRANSFORMER_TYPES: dict[str, TransformerType] = {
    t.key: t
    for t in [
        TransformerType(
            "sgt_400_275",
            "400/275 kV, 1000 MVA",
            400,
            275,
            1000,
            16.0,
            0.20,
            240,
            0.04,
            1.25,
            -8,
            8,
            "YNa0d1",
            14_000_000,
        ),
        TransformerType(
            "sgt_400_132",
            "400/132 kV, 240 MVA",
            400,
            132,
            240,
            20.0,
            0.30,
            90,
            0.05,
            1.25,
            -12,
            12,
            "YNa0d1",
            7_000_000,
        ),
        TransformerType(
            "sgt_275_132",
            "275/132 kV, 240 MVA",
            275,
            132,
            240,
            20.0,
            0.32,
            85,
            0.05,
            1.25,
            -12,
            12,
            "YNa0d1",
            6_000_000,
        ),
        TransformerType(
            "gt_132_33", "132/33 kV, 90 MVA", 132, 33, 90, 24.0, 0.45, 45, 0.06, 1.67, -9, 9, "YNd11", 2_300_000
        ),
        TransformerType(
            "gt_33_11", "33/11 kV, 24 MVA", 33, 11, 24, 24.0, 0.60, 14, 0.10, 1.43, -8, 8, "Dyn11", 750_000
        ),
        TransformerType(
            "dt_11_04_1000", "11/0.4 kV, 1000 kVA", 11, 0.4, 1.0, 4.75, 1.05, 1.0, 0.2, 2.5, -2, 2, "Dyn11", 32_000
        ),
        TransformerType(
            "dt_11_04_500", "11/0.4 kV, 500 kVA", 11, 0.4, 0.5, 4.75, 1.1, 0.65, 0.25, 2.5, -2, 2, "Dyn11", 22_000
        ),
        TransformerType(
            "dt_11_04_315", "11/0.4 kV, 315 kVA", 11, 0.4, 0.315, 4.75, 1.15, 0.48, 0.3, 2.5, -2, 2, "Dyn11", 18_000
        ),
        TransformerType(
            "dt_33_04_2500", "33/0.69 kV, 2500 kVA", 33, 0.69, 2.5, 6.0, 0.9, 2.4, 0.2, 2.5, -2, 2, "Dyn11", 60_000
        ),
    ]
}


def transformer_type_for(hv_kv: float, lv_kv: float) -> TransformerType:
    def distance(t: TransformerType) -> float:
        return abs(t.hv_kv - hv_kv) / max(t.hv_kv, hv_kv) + abs(t.lv_kv - lv_kv) / max(t.lv_kv, lv_kv)

    return min(TRANSFORMER_TYPES.values(), key=distance)


# --- Wind turbines ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Turbine:
    key: str
    label: str
    rated_mw: float
    rotor_m: float
    hub_m: float
    cut_in: float
    rated_ms: float
    cut_out: float
    cp_max: float = 0.45
    source: str = "Generic turbine: cubic region at constant power coefficient, smoothed towards rated power"


TURBINES: dict[str, Turbine] = {
    t.key: t
    for t in [
        Turbine("offshore_15", "15 MW offshore", 15.0, 240, 150, 3.0, 10.6, 25.0),
        Turbine("offshore_10", "10 MW offshore", 10.0, 178, 119, 4.0, 11.4, 25.0),
        Turbine("onshore_5", "5 MW onshore", 5.0, 150, 105, 3.0, 11.0, 25.0),
        Turbine("onshore_3", "3 MW onshore", 3.0, 112, 94, 3.0, 11.8, 25.0),
    ]
}


# --- Hydrogen pipes and industry -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Industry:
    key: str
    label: str
    product: str
    electricity_mwh_per_t: float
    heat_mwh_per_t: float
    heat_temperature_c: float
    fuel: str
    process_t_per_t: float
    load_factor: float
    hydrogen_kg_per_t: float = 0.0
    electric_route_mwh_per_t: float | None = None
    hydrogen_route_kg_per_t: float | None = None
    source: str = ILLUSTRATIVE
    notes: str = ""


INDUSTRIES: dict[str, Industry] = {
    t.key: t
    for t in [
        Industry(
            "steel_bf",
            "Steel, blast furnace and converter",
            "t steel",
            0.20,
            4.6,
            1500,
            "coal",
            0.25,
            0.88,
            electric_route_mwh_per_t=0.55,
            hydrogen_route_kg_per_t=55,
            notes="The electric route is an arc furnace on scrap; the hydrogen route is direct reduction and an arc furnace",
        ),
        Industry("steel_eaf", "Steel, arc furnace", "t steel", 0.45, 0.15, 1600, "natural_gas", 0.02, 0.80),
        Industry("aluminium", "Primary aluminium", "t aluminium", 14.2, 0.5, 960, "natural_gas", 1.6, 0.96),
        Industry(
            "chemicals",
            "Chemicals, steam cracking",
            "t ethylene",
            0.4,
            5.0,
            850,
            "natural_gas",
            0.1,
            0.90,
            electric_route_mwh_per_t=5.0,
            hydrogen_route_kg_per_t=150,
        ),
        Industry("fertiliser", "Ammonia", "t ammonia", 0.3, 2.6, 900, "natural_gas", 1.2, 0.90, hydrogen_kg_per_t=178),
        Industry(
            "cement",
            "Cement",
            "t cement",
            0.10,
            0.85,
            1450,
            "coal",
            0.45,
            0.85,
            electric_route_mwh_per_t=0.95,
            hydrogen_route_kg_per_t=27,
        ),
        Industry(
            "glass",
            "Container glass",
            "t glass",
            0.25,
            1.5,
            1500,
            "natural_gas",
            0.12,
            0.92,
            electric_route_mwh_per_t=1.0,
            hydrogen_route_kg_per_t=48,
        ),
        Industry(
            "food",
            "Food processing",
            "t product",
            0.35,
            0.65,
            150,
            "natural_gas",
            0.0,
            0.70,
            electric_route_mwh_per_t=0.26,
            hydrogen_route_kg_per_t=22,
        ),
        Industry(
            "data_centre",
            "Data centre",
            "MW of IT load",
            0.0,
            0.0,
            35,
            "none",
            0.0,
            0.80,
            notes="Uses IT load and power usage effectiveness instead of tonnes",
        ),
        Industry(
            "port", "Port", "thousand containers", 45.0, 25.0, 80, "diesel", 0.0, 0.65, electric_route_mwh_per_t=9.0
        ),
        Industry("railway", "Electric railway", "million train km", 14000, 0.0, 20, "none", 0.0, 0.55),
        Industry(
            "district_heat",
            "District heating",
            "MWh heat",
            0.03,
            1.10,
            80,
            "natural_gas",
            0.0,
            0.35,
            electric_route_mwh_per_t=0.36,
            hydrogen_route_kg_per_t=33,
        ),
    ]
}


def describe() -> dict[str, list[dict[str, Any]]]:
    """The whole catalogue as plain data, for the API."""
    groups: dict[str, dict[str, Any]] = {
        "generation": GENERATION, "storage": STORAGE, "electrolysers": ELECTROLYSERS, "reformers": REFORMERS,
        "fuels": FUELS, "lines": LINE_TYPES, "transformers": TRANSFORMER_TYPES, "turbines": TURBINES,
        "industries": INDUSTRIES, "emission_factors": EMISSION_FACTORS | {f.key: f for f in LIFECYCLE.values()},
    }  # fmt: skip
    return {name: [asdict(entry) for entry in entries.values()] for name, entries in groups.items()}


__all__ = [name for name in dir() if not name.startswith("_") and name not in {"annotations", "field", "fields"}]
