"""The vocabulary: what people call things, and which component each name stands for."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Asset:
    key: str
    kind: str
    label: str
    pattern: str
    technology: str = ""
    given: dict[str, Any] = field(default_factory=dict)


def _a(key: str, kind: str, label: str, pattern: str, technology: str = "", **given: Any) -> Asset:
    return Asset(key, kind, label, pattern, technology, given)


_END = r"(?: (?:farms?|parks?|plants?|arrays?|stations?|generation|generators?|capacity|power|facility|facilities|project|scheme|units?|turbines?))*"
# The first match wins at each place, so the longer and more special names come first.
ASSETS: list[Asset] = [
    _a("offshore_wind", "wind_farm", "Offshore wind farm", rf"offshore wind{_END}|offshore (?:farms?|turbines?)|wind farms? offshore", offshore=True),
    _a("onshore_wind", "wind_farm", "Onshore wind farm", rf"(?:onshore )?wind{_END}(?! (?:speed|resource|output))|onshore (?:farms?|turbines?)", offshore=False),
    _a("rooftop_solar", "solar_farm", "Rooftop solar", r"rooftop (?:solar|pv)(?: panels?)?"),
    _a("csp", "generator", "Concentrated solar plant", r"concentrated solar(?: power)?(?: plant)?|csp plant", "csp"),
    _a("solar", "solar_farm", "Solar farm", rf"(?:floating |ground-mounted )?(?:solar(?: pv)?|pv|photovoltaics?){_END}(?: panels?)?"),
    _a("pumped_hydro", "storage", "Pumped hydro", rf"pumped[- ](?:hydro|storage|hydro storage){_END}", "pumped_hydro"),
    _a("compressed_air", "storage", "Compressed-air store", rf"compressed[- ]air(?: energy)?(?: storage| store){_END}|caes", "compressed_air"),
    _a("flow_battery", "storage", "Flow battery", rf"(?:vanadium )?(?:redox )?flow batter(?:y|ies){_END}", "flow"),
    _a("sodium_battery", "storage", "Sodium-ion battery", rf"sodium[- ]ion(?: batter(?:y|ies))?{_END}", "sodium_ion"),
    _a("thermal_store", "storage", "Thermal store", rf"thermal (?:energy )?(?:storage|stores?){_END}", "thermal"),
    _a("hydrogen_store", "hydrogen_store", "Hydrogen store", r"hydrogen (?:storage|stores?|tanks?|caverns?)(?: (?:facility|site))?|salt caverns?"),
    _a("battery", "storage", "Battery", rf"(?:lithium[- ]ion |grid[- ]scale |utility[- ]scale )?(?:batter(?:y|ies)(?: energy)?(?: storage)?(?: system)?|bess|energy storage|storage (?=facility|system|unit|plant)|storage$){_END}(?: system| storage)?", "lithium_ion"),
    _a("hydrogen_turbine", "generator", "Hydrogen turbine", r"hydrogen (?:gas )?turbines?(?: plant)?", "hydrogen_turbine"),
    _a("fuel_cell", "generator", "Fuel cell", rf"fuel[- ]cells?{_END}", "fuel_cell"),
    _a("electrolyser_pem", "electrolyser", "PEM electrolyser", r"pem (?:electroly[sz]ers?|hydrogen (?:production )?(?:facility|plant|site)|electrolysis(?: plant)?)", "pem"),
    _a("electrolyser_alkaline", "electrolyser", "Alkaline electrolyser", r"alkaline (?:electroly[sz]ers?|hydrogen (?:production )?(?:facility|plant)|electrolysis(?: plant)?)", "alkaline"),
    _a("electrolyser_soec", "electrolyser", "Solid-oxide electrolyser", r"(?:soec|solid[- ]oxide)(?: electroly[sz]ers?| electrolysis(?: plant)?)", "soec"),
    _a("electrolyser", "electrolyser", "Electrolyser", r"electroly[sz]ers?|(?:green )?hydrogen (?:production )?(?:plants?|facility|facilities|site|project)|hydrogen production|electrolysis plant", "pem"),
    _a("hydrogen_pipeline", "hydrogen_pipeline", "Hydrogen pipeline", r"(?:hydrogen )?pipelines?"),
    _a("hydrogen_demand", "hydrogen_node", "Hydrogen demand", r"hydrogen (?:demand|users?|customers?|consumers?|node|hub)"),
    _a("smr_nuclear", "generator", "Small modular reactor", rf"small modular (?:nuclear )?reactors?{_END}", "nuclear"),
    _a("nuclear", "generator", "Nuclear station", rf"nuclear(?: power)?(?: reactors?)?{_END}", "nuclear"),
    _a("ccgt", "generator", "Combined-cycle gas station", rf"ccgts?|combined[- ]cycle(?: gas(?: turbines?)?)?{_END}|gas[- ]fired{_END}|gas (?:power )?(?:turbine )?(?:plants?|stations?|generation|generators?|turbines?)(?: plants?)?", "ccgt"),
    _a("ocgt", "generator", "Gas peaking station", rf"ocgts?|open[- ]cycle(?: gas(?: turbines?)?)?{_END}|(?:gas )?peak(?:er|ing)(?: plants?| stations?)?", "ocgt"),
    _a("coal", "generator", "Coal station", r"coal(?: power| fired|-fired)?(?: plants?| stations?| generation)", "coal"),
    _a("biomass", "generator", "Biomass station", rf"biomass{_END}", "biomass"),
    _a("waste", "generator", "Energy-from-waste plant", rf"(?:energy from waste|waste[- ]to[- ]energy){_END}", "waste_to_energy"),
    _a("hydro", "generator", "Hydroelectric plant", rf"hydro(?:electric(?:ity)?|power)?{_END}", "hydro"),
    _a("tidal", "generator", "Tidal stream array", rf"tidal(?: stream| range| lagoon)?{_END}", "tidal"),
    _a("wave", "generator", "Wave array", rf"wave (?:energy|power|farm){_END}", "wave"),
    _a("geothermal", "generator", "Geothermal plant", rf"geothermal{_END}", "geothermal"),
    _a("chp", "generator", "Combined heat and power plant", rf"chp{_END}|combined heat and power{_END}|cogeneration{_END}", "chp"),
    _a("diesel", "generator", "Diesel generator", rf"diesel(?: engines?| gensets?)?{_END}", "diesel"),
    _a("gas_engine", "generator", "Gas engine", rf"gas engines?{_END}", "gas_engine"),
    _a("syncon", "generator", "Synchronous condenser", r"synchronous (?:condensers?|compensators?)", "ocgt", condenser=True),
    _a("grid", "external_grid", "Grid connection", r"(?:great |the )?(?:brit(?:ish|ain'?s?)|national|gb|uk|main|public|upstream|transmission)(?: national)?(?: electricity| power| transmission)*(?: grid| network| system)(?: connection)?|grid connection|connection to the grid|(?<=to the )grid|utility connection|\bgrid supply(?: point)?"),
    _a("interconnector", "hvdc_link", "Interconnector", r"interconnectors?|hvdc (?:links?|connections?)"),
    _a("distribution_network", "distribution_network", "Distribution network", r"distribution networks?|local networks?"),
    _a("data_centre", "load", "Data centre", r"data ?-?cent(?:re|er)s?", sector="data_centre", industry="data_centre"),
    _a("steelworks", "load", "Steelworks", r"steel ?works|steel ?(?:plants?|mills?|factory)", sector="industrial", industry="steel_eaf"),
    _a("smelter", "load", "Aluminium smelter", r"(?:alumini?um )?smelters?", sector="industrial", industry="aluminium"),
    _a("cement_works", "load", "Cement works", r"cement (?:works|plants?|factory)", sector="industrial", industry="cement"),
    _a("glassworks", "load", "Glass factory", r"glass ?(?:works|factory|plants?)", sector="industrial", industry="glass"),
    _a("chemical_plant", "load", "Chemical plant", r"chemicals? (?:plants?|works|site|cluster)", sector="industrial", industry="chemicals"),
    _a("charging_hub", "load", "Vehicle charging hub", r"(?:ev |vehicle |electric vehicle )?charging (?:hubs?|stations?|sites?)", sector="ev_charging"),
    _a("town", "load", "Town", r"(?:towns?|cit(?:y|ies)|villages?|residential (?:demand|loads?|area)|housing(?: estate)?)", sector="residential"),
    _a("commercial_load", "load", "Commercial demand", r"(?:commercial|office|retail) (?:demand|loads?|buildings?|site)|hospitals?|campus|universit(?:y|ies)", sector="commercial"),
    _a("industrial_load", "load", "Industrial demand", r"(?:industrial|manufacturing) (?:facilit(?:y|ies)|sites?|demand|loads?|users?|customers?|plants?|cluster|estate|centres?)|factor(?:y|ies)|heavy industry", sector="industrial"),
    _a("load", "load", "Demand", r"(?:electricity |electrical |peak )?(?:demand centres?|loads?|demand)(?! (?:level|forecast|growth|increase))", sector="mixed"),
    _a("substation", "substation", "Substation", r"sub-?stations?"),
    _a("bus", "bus", "Busbar", r"bus ?bars?|\bbus(?:es)?\b(?! (?:station|depot))"),
    _a("transformer", "transformer", "Transformer", r"(?:supergrid )?transformers?"),
    _a("line", "line", "Line", r"(?:overhead |transmission |underground |subsea |submarine )*(?:power )?(?:lines?|cables?|circuits?)"),
    _a("capacitor", "shunt", "Capacitor bank", r"capacitor banks?|capacitors?|shunt capacitors?"),
    _a("reactor", "shunt", "Shunt reactor", r"(?:shunt )?reactors?"),
]  # fmt: skip
BY_KEY = {a.key: a for a in ASSETS}
_SCAN = re.compile("|".join(rf"(?P<{a.key}>\b(?:{a.pattern})(?!\w))" for a in ASSETS), re.I)


@dataclass
class Mention:
    asset: Asset
    start: int
    end: int
    text: str


def mentions(text: str) -> list[Mention]:
    return [Mention(BY_KEY[m.lastgroup or ""], m.start(), m.end(), m[0]) for m in _SCAN.finditer(text)]


# Approximate positions of places, for the map only. Longitude, latitude.
PLACES: dict[str, tuple[float, float]] = {
    "aberdeen": (-2.10, 57.15), "aberdeenshire": (-2.60, 57.30), "anglesey": (-4.40, 53.27), "belfast": (-5.93, 54.60), "birmingham": (-1.90, 52.48), "blackpool": (-3.05, 53.82),
    "bradford": (-1.75, 53.80), "brighton": (-0.14, 50.82), "bristol": (-2.59, 51.45), "cambridge": (0.12, 52.20), "cardiff": (-3.18, 51.48), "carlisle": (-2.94, 54.90), "celtic sea": (-6.0, 51.2),
    "cornwall": (-4.90, 50.40), "coventry": (-1.51, 52.41), "cumbria": (-3.10, 54.55), "derby": (-1.48, 52.92), "devon": (-3.80, 50.75), "dogger bank": (1.90, 54.90), "dundee": (-2.97, 56.46),
    "east anglia": (0.95, 52.50), "edinburgh": (-3.19, 55.95), "essex": (0.55, 51.75), "exeter": (-3.53, 50.72), "fife": (-3.15, 56.25), "glasgow": (-4.25, 55.86), "grangemouth": (-3.72, 56.02),
    "grimsby": (-0.08, 53.57), "highlands": (-4.60, 57.40), "hull": (-0.34, 53.75), "humber": (-0.30, 53.65), "immingham": (-0.19, 53.62), "inverness": (-4.22, 57.48), "irish sea": (-4.20, 53.90),
    "kent": (0.75, 51.25), "lancashire": (-2.60, 53.85), "leeds": (-1.55, 53.80), "leicester": (-1.13, 52.63), "lincolnshire": (-0.25, 53.10), "liverpool": (-2.98, 53.41), "london": (-0.12, 51.51),
    "manchester": (-2.24, 53.48), "merseyside": (-2.95, 53.42), "middlesbrough": (-1.23, 54.57), "milford haven": (-5.04, 51.71), "moray firth": (-2.90, 58.05), "newcastle": (-1.61, 54.97), "norfolk": (1.10, 52.65),
    "north sea": (1.60, 54.40), "northumberland": (-2.00, 55.25), "norwich": (1.30, 52.63), "nottingham": (-1.15, 52.95), "orkney": (-3.00, 59.00), "oxford": (-1.26, 51.75), "peterborough": (-0.24, 52.57),
    "peterhead": (-1.78, 57.51), "plymouth": (-4.14, 50.38), "port talbot": (-3.78, 51.59), "scotland": (-4.00, 56.80), "sheffield": (-1.47, 53.38), "shetland": (-1.25, 60.30), "southampton": (-1.40, 50.91),
    "south wales": (-3.40, 51.65), "stoke": (-2.18, 53.00), "suffolk": (1.05, 52.20), "sunderland": (-1.38, 54.91), "swansea": (-3.94, 51.62), "teesside": (-1.20, 54.60), "thames estuary": (0.90, 51.50), "tyneside": (-1.55, 54.98),
    "wales": (-3.70, 52.30), "york": (-1.08, 53.96), "yorkshire": (-1.40, 53.90),
}  # fmt: skip
_PLACE = re.compile(r"\b(?:in|near|at|off|from|around|outside|for|of)\s+(?:the )?(?:coast of |north of |south of |east of |west of )?(" + "|".join(sorted(PLACES, key=len, reverse=True)) + r")\b", re.I)


def place_in(text: str) -> tuple[str, tuple[float, float]] | None:
    m = _PLACE.search(text)
    return (m[1], PLACES[m[1].lower()]) if m else None


# Words for the choices that studies offer. The key is the value of the choice.
CHOICES: dict[str, str] = {
    "wind_offshore": r"offshore", "wind_onshore": r"onshore|(?<!offshore )\bwind\b", "solar_pv": r"\bsolar\b|\bpv\b", "nuclear": r"nuclear|reactor", "ccgt": r"\bccgts?\b|combined[- ]cycle|\bgas\b(?! price| engine| peak)", "ocgt": r"\bocgts?\b|open[- ]cycle|peak(?:er|ing)",
    "biomass": r"biomass", "hydro": r"\bhydro(?:electric|power)?\b", "tidal": r"tidal", "wave": r"\bwaves?\b", "geothermal": r"geothermal", "csp": r"\bcsp\b|concentrated", "coal": r"\bcoal\b", "chp": r"\bchp\b|combined heat", "gas_engine": r"gas engine", "waste_to_energy": r"waste",
    "diesel": r"diesel", "hydrogen_turbine": r"hydrogen[- ](?:gas )?turbine|hydrogen[- ]fired", "fuel_cell": r"fuel[- ]cell",
    "lithium_ion": r"lithium", "sodium_ion": r"sodium", "flow": r"flow batter|vanadium|redox", "solid_state": r"solid[- ]state", "lead_acid": r"lead[- ]acid", "pumped_hydro": r"pumped", "compressed_air": r"compressed[- ]air|\bcaes\b", "thermal": r"thermal|molten|heat store",
    "pem": r"\bpem\b", "alkaline": r"alkaline", "soec": r"\bsoec\b|solid[- ]oxide",
    "low_wind": r"(?:low|no|calm|little|lack of|prolonged).*wind|dunkelflaute|drought|lull", "high_demand": r"demand (?:increase|rises?|grows|surge|spike|up)|(?:increase|higher|high|more|surge)\w* (?:in )?(?:\w+ )?demand|cold (?:snap|spell)", "generation_outage": r"(?:generat\w+|nuclear|plant|unit|station|gas|ccgt) (?:\w+ )?(?:outage|trip|fail\w*|loss)|(?:outage|loss|trip|failure) of", "interconnector_outage": r"interconnector", "solar_drop": r"solar (?:drop|fall|eclipse|loss)|cloud", "high_wind": r"(?:high|strong|storm\w*) wind|storm|surplus wind",
    "surge": r"surge|demand (?:jumps|rises)", "loss": r"loss|lose|losing|trip",
    "smr": r"\bsmr\b(?!.*(?:capture|ccs))|grey|gray|steam methane(?!.*(?:capture|ccs))", "smr_ccs": r"(?:\bsmr\b|steam methane).*(?:capture|ccs)", "atr_ccs": r"\batr\b|autothermal|blue",
    "tank": r"\btanks?\b|vessel", "salt_cavern": r"cavern|salt", "linepack": r"line ?pack", "liquid": r"liquid",
    "steel_bf": r"blast furnace|\bsteel(?:works|making)?\b", "steel_eaf": r"arc furnace|\beaf\b|electric steel", "aluminium": r"alumini?um|smelter", "chemicals": r"chemical|cracker|petrochem", "fertiliser": r"fertili[sz]er|ammonia", "cement": r"cement", "glass": r"glass", "food": r"\bfood\b|brewery|dairy", "data_centre": r"data ?cent", "port": r"\bports?\b|harbour", "railway": r"\brail", "district_heat": r"district heat",
    "wind_only": r"only .*wind|wind only|off[- ]grid|without the grid|islanded", "surplus": r"surplus|curtailed|excess|constrained", "wind_and_grid": r"wind farm|wind and (?:the )?grid", "grid": r"from the grid|grid electricity|grid[- ]connected",
    "national": r"brit(?:ish|ain)|national|\buk\b|\bgb\b", "model": r"\b(?:this|our|the) (?:model|system|network|region)\b|of the model", "sector": r"\bsector\b",
    "5min": r"(?:5|five)[- ]min", "30min": r"half[- ]hourly|(?:30|thirty)[- ]min", "hourly": r"\bhourly\b", "daily": r"\bdaily\b|by day",
    "seasonal_naive": r"naive", "regression": r"regression", "gradient_boosting": r"boost|gbm|xgb", "random_forest": r"random forest", "neural_network": r"neural|deep learning|machine learning", "exponential_smoothing": r"smoothing|holt",
    "newton": r"newton|\bac\b", "fast_decoupled": r"decoupled", "dc": r"\bdc\b (?:power|load)", "max": r"maximum|\bmax\b", "min": r"minimum|\bmin\b",
    "3ph": r"three[- ]phase|3[- ]phase|3ph", "2ph": r"phase[- ]to[- ]phase|two[- ]phase", "1ph": r"(?:single|one)[- ]phase|earth fault|ground fault", "vsc": r"\bvsc\b|voltage[- ]source", "lcc": r"\blcc\b|line[- ]commutated", "six_pulse": r"(?:six|6)[- ]pulse", "twelve_pulse": r"(?:twelve|12)[- ]pulse",
    "overhead": r"overhead|\bline\b|pylon", "cable": r"cable|underground|subsea|submarine", "gaussian": r"gaussian", "jensen": r"jensen|park model",
    "managed": r"managed|smart|flexible|off[- ]peak", "evening": r"evening|unmanaged|dumb", "peak_shaving": r"peak[- ]shav|below|to \d+", "smoothing": r"smooth", "congestion": r"congestion", "backup": r"back-?up",
    "residential": r"residential|domestic|homes?|houses|housing|village", "commercial": r"commercial|office|retail|campus|hospital|university", "industrial": r"industrial|factory|manufactur", "ev_charging": r"\bevs?\b.*charg|vehicle charging|charging hub", "heating": r"heat pumps?|heating",
    "industrial_load": r"industrial|factory|\bload\b|\bdemand\b", "generation": r"generat|gas|nuclear", "wind_farm": r"\bwind\b", "solar_farm": r"\bsolar\b", "storage": r"batter|storage", "electrolyser": r"electroly|hydrogen",
    "pay_as_bid": r"pay[- ]as[- ]bid", "electricity": r"electricity|power", "gas": r"\bgas\b", "hydrogen": r"\bhydrogen\b", "natural_gas": r"\bgas\b", "electric": r"electric", "pump": r"\bpumps?\b", "fan": r"\bfans?\b", "air_compressor": r"compress", "refrigeration": r"refrig|chill|cooling",
    "standard_inverse": r"standard inverse", "very_inverse": r"very inverse", "extremely_inverse": r"extremely inverse", "long_time_inverse": r"long[- ]time inverse", "scotland": r"scot(?:land|tish)", "2025": r"2025", "2026": r"2026",
}  # fmt: skip
