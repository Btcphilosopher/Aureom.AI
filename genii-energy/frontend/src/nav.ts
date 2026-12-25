import {
  Activity, BadgePoundSterling, BatteryCharging, Boxes, Cable, CandlestickChart, ChartNoAxesCombined, Database, Factory, FileText, Fuel, Gauge, Grid2x2, Leaf, Map, MessageSquareText, Network, Scale, Settings2, SunDim, Waypoints, Zap, type LucideIcon,
} from 'lucide-react'

export interface Section { path: string; title: string; icon: LucideIcon; about: string; module?: string; more?: string[]; kinds?: string[]; view?: 'diagram' | 'map' }
export interface Group { title: string; sections: Section[] }

export const GROUPS: Group[] = [
  { title: 'Operate', sections: [
    { path: '/', title: 'Energy Control Centre', icon: Gauge, about: 'The system at a moment: simulated, replayed or measured' },
    { path: '/genii', title: 'GENII NLP', icon: MessageSquareText, about: 'Build, change and study energy systems in words' },
    { path: '/twin', title: 'Digital Twin', icon: Boxes, about: 'Map, single-line diagram and site view driven by the same results' },
  ] },
  { title: 'Networks', sections: [
    { path: '/grid', title: 'Grid', icon: Grid2x2, module: 'grid', kinds: ['bus', 'line', 'transformer', 'switch', 'shunt', 'external_grid', 'substation'], view: 'diagram', about: 'Power flow, faults, contingencies, stability, harmonics and protection' },
    { path: '/transmission', title: 'Transmission', icon: Cable, module: 'transmission', kinds: ['line', 'hvdc_link', 'transformer'], view: 'map', about: 'Lines, cables, HVDC, transfer capability and connections' },
    { path: '/distribution', title: 'Distribution', icon: Waypoints, module: 'distribution', kinds: ['distribution_network', 'load', 'bus'], view: 'diagram', about: 'Three-phase feeders, local generation, vehicles and heat pumps' },
    { path: '/microgrids', title: 'Microgrids', icon: Network, module: 'microgrid', kinds: ['load', 'solar_farm', 'storage', 'generator', 'external_grid'], view: 'diagram', about: 'Sizing, islanded operation and black start of local systems' },
    { path: '/planning', title: 'Network Planning', icon: Map, module: 'planning', more: ['transmission.connection_impact'], kinds: ['line', 'transformer', 'bus'], view: 'map', about: 'Capacity at each busbar, reinforcement and expansion' },
  ] },
  { title: 'Supply', sections: [
    { path: '/generation', title: 'Generation', icon: Zap, module: 'generation', kinds: ['generator', 'external_grid'], view: 'map', about: 'Unit commitment, dispatch and plant performance' },
    { path: '/renewables', title: 'Renewables', icon: SunDim, module: 'renewables', more: ['planning.hosting_capacity'], kinds: ['wind_farm', 'solar_farm'], view: 'map', about: 'Wind, solar, hydro, tidal, wave, geothermal and biomass' },
    { path: '/storage', title: 'Storage', icon: BatteryCharging, module: 'storage', kinds: ['storage'], view: 'map', about: 'Battery, pumped hydro and other stores: design, dispatch and wear' },
    { path: '/hydrogen', title: 'Hydrogen', icon: Fuel, module: 'hydrogen', more: ['system.integrated'], kinds: ['electrolyser', 'hydrogen_node', 'hydrogen_pipeline', 'hydrogen_store'], view: 'map', about: 'Production, compression, pipelines, storage and use' },
  ] },
  { title: 'Demand and balance', sections: [
    { path: '/balance', title: 'Grid Balance', icon: Scale, module: 'balance', more: ['generation.dispatch'], kinds: ['generator', 'storage', 'load', 'external_grid'], view: 'map', about: 'Balance, frequency, reserve, adequacy and operating scenarios' },
    { path: '/demand', title: 'Demand Forecasting', icon: Activity, module: 'demand', kinds: ['load', 'distribution_network'], view: 'map', about: 'Short-term forecasts with uncertainty and long-term scenarios' },
    { path: '/industrial', title: 'Industrial Energy', icon: Factory, module: 'industrial', kinds: ['load'], view: 'map', about: 'Steam, heat recovery, CHP, drives and conversion of sites' },
  ] },
  { title: 'Markets and value', sections: [
    { path: '/markets', title: 'Energy Markets', icon: ChartNoAxesCombined, module: 'markets', kinds: ['generator', 'load'], about: 'Auctions, price simulation, spreads and capacity' },
    { path: '/trading', title: 'Trading Analytics', icon: CandlestickChart, module: 'trading', about: 'Hedges, agreements and exposure. Analysis only: no trade is ever placed' },
    { path: '/economics', title: 'Energy Economics', icon: BadgePoundSterling, module: 'economics', about: 'Levelised cost, return, cash flow and break-even' },
    { path: '/carbon', title: 'Carbon', icon: Leaf, module: 'carbon', about: 'Emissions by scope, carbon intensity and pathways' },
  ] },
  { title: 'Platform', sections: [
    { path: '/data', title: 'Data and Integrations', icon: Database, about: 'Sources, imports, time series and their quality' },
    { path: '/reports', title: 'Reports', icon: FileText, about: 'Engineering reports, the demonstration, scenarios and every run' },
    { path: '/admin', title: 'Administration', icon: Settings2, about: 'People, security, approvals and the audit record' },
  ] },
]
export const SECTIONS = GROUPS.flatMap((g) => g.sections)
/** The section in which a study is run. */
export const pathOf = (study: string) => (study === 'system.benchmarks' ? '/admin' : study === 'system.integrated' ? '/hydrogen' : (SECTIONS.find((s) => s.module === study.split('.')[0])?.path ?? '/reports'))
