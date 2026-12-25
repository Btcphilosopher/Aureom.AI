import type { Component } from './types'

export type Layer = 'power' | 'nuclear' | 'wind' | 'solar' | 'hydro' | 'battery' | 'pumped' | 'substation' | 'transmission' | 'distribution' | 'interconnector' | 'h2_production' | 'h2_pipeline' | 'h2_storage' | 'industrial' | 'demand'
export const LAYERS: { key: Layer; title: string }[] = [
  { key: 'power', title: 'Power stations' }, { key: 'nuclear', title: 'Nuclear facilities' }, { key: 'wind', title: 'Wind farms' }, { key: 'solar', title: 'Solar farms' }, { key: 'hydro', title: 'Hydroelectric facilities' },
  { key: 'battery', title: 'Battery storage' }, { key: 'pumped', title: 'Pumped storage' }, { key: 'substation', title: 'Substations' }, { key: 'transmission', title: 'Transmission lines' }, { key: 'distribution', title: 'Distribution networks' },
  { key: 'interconnector', title: 'Interconnectors' }, { key: 'h2_production', title: 'Hydrogen production' }, { key: 'h2_pipeline', title: 'Hydrogen pipelines' }, { key: 'h2_storage', title: 'Hydrogen nodes and stores' }, { key: 'industrial', title: 'Industrial users' }, { key: 'demand', title: 'Demand centres' },
]

/** Ring colours follow the source colours of the charts. The glyph inside carries the identity. */
export const RING: Record<string, string> = {
  power: '#e76624', nuclear: '#9887ef', wind: '#338ced', onshore: '#00a888', solar: '#d28e05', hydro: '#338ced', battery: '#e24d8b', pumped: '#e24d8b', substation: '#a9b8cb', distribution: '#a9b8cb', interconnector: '#0aac23', h2_production: '#63c7d9', h2_storage: '#63c7d9', industrial: '#a9b8cb', demand: '#a9b8cb',
}
/** Glyphs in a 24 by 24 box, drawn as strokes. */
export const GLYPH: Record<string, string> = {
  power: 'M6 20C9 15 9 10 8 5H16C15 10 15 15 18 20ZM9 9H15', nuclear: 'M12 12m-1.6 0a1.6 1.6 0 1 0 3.2 0a1.6 1.6 0 1 0-3.2 0M3 12a9 3.6 0 1 0 18 0a9 3.6 0 1 0-18 0M12 3a3.6 9 0 1 0 0 18a3.6 9 0 1 0 0-18',
  wind: 'M12 10V3M12 10L18 14M12 10L6 14M12 10V21', onshore: 'M12 10V3M12 10L18 14M12 10L6 14M12 10V21M8 21H16', solar: 'M6 7H18L21 18H3ZM12 7V18M4.7 12.5H19.3', hydro: 'M12 3C8.5 8 6 11.5 6 15a6 6 0 0 0 12 0C18 11.5 15.5 8 12 3Z',
  battery: 'M4 8H18V16H4ZM20.5 10.500V13.500M11.5 9.500L8.5 12.500H13L10 15', pumped: 'M3 8H10L14 17H21M17.5 13V4M15 6.500L17.5 4L20 6.5', substation: 'M6 6H18V18H6ZM6 12H18', distribution: 'M12 4V10M6 16V10H18V16M4 16H8M16 16H20',
  interconnector: 'M4 9H20L16 5M20 15H4L8 19', h2_production: 'M6 6V18M13 6V18M6 12H13M16.5 15a1.7 1.7 0 0 1 3.4 0c0 1.5-3.4 2.3-3.4 4h3.4', h2_storage: 'M6 7a6 2.6 0 0 1 12 0V17a6 2.6 0 0 1-12 0ZM6 7a6 2.6 0 0 0 12 0',
  industrial: 'M4 20V10L9 13.500V10L14 13.500V10L20 13.500V20Z', demand: 'M5 20V9H11M11 20V5H19V20M3 20H21M14 9H16M14 13H16',
}

export const volts = (c: Component, all: Record<string, Component>): number => {
  if (typeof c.v_nom_kv === 'number') return c.v_nom_kv
  const at = all[String(c.bus ?? c.bus_from ?? c.bus_hv ?? '')]
  return typeof at?.v_nom_kv === 'number' ? at.v_nom_kv : 0
}
export function layerOf(c: Component, all: Record<string, Component>): Layer {
  switch (c.kind) {
    case 'generator': return c.technology === 'nuclear' ? 'nuclear' : ['hydro', 'tidal', 'wave'].includes(String(c.technology)) ? 'hydro' : 'power'
    case 'wind_farm': return 'wind'
    case 'solar_farm': return 'solar'
    case 'storage': return c.technology === 'pumped_hydro' ? 'pumped' : 'battery'
    case 'line': case 'transformer': return volts(c, all) >= 200 ? 'transmission' : 'distribution'
    case 'hvdc_link': case 'external_grid': return 'interconnector'
    case 'electrolyser': return 'h2_production'
    case 'hydrogen_pipeline': return 'h2_pipeline'
    case 'hydrogen_node': case 'hydrogen_store': return 'h2_storage'
    case 'load': return ['industrial', 'data_centre', 'railway', 'hydrogen'].includes(String(c.sector)) ? 'industrial' : 'demand'
    case 'distribution_network': return 'distribution'
    default: return 'substation'
  }
}
export const glyphOf = (c: Component, all: Record<string, Component>) => (c.kind === 'wind_farm' && !c.offshore ? 'onshore' : layerOf(c, all))

const LEVELS: [number, string][] = [[380, '#4aa3ee'], [200, '#e76624'], [100, '#00a888'], [50, '#d28e05'], [20, '#d28e05'], [5, '#9887ef'], [0, '#e24d8b']]
export const voltageColour = (kv: number) => LEVELS.find(([v]) => kv >= v)![1]
export const VOLTAGES = [[400, '400 kV'], [275, '275 kV'], [132, '132 kV'], [33, '33 to 66 kV'], [11, '6 to 20 kV'], [0.4, 'Low voltage']] as const

/** Loading in four plain steps, so that what matters stands out. */
export const loadingColour = (p: number) => (p > 100 ? '#dc3c3d' : p >= 90 ? '#fbb315' : p >= 60 ? '#8fc1ee' : '#4a7fb0')
export const LOADINGS = [['#4a7fb0', 'Below 60 %'], ['#8fc1ee', '60 to 90 %'], ['#fbb315', '90 to 100 %'], ['#dc3c3d', 'Above rating']] as const

export const KINDS: Record<string, string> = {
  substation: 'Substation', bus: 'Busbar', line: 'Line or cable', transformer: 'Transformer', hvdc_link: 'HVDC link', switch: 'Switch', shunt: 'Capacitor or reactor', external_grid: 'External grid', generator: 'Generator', wind_farm: 'Wind farm', solar_farm: 'Solar farm', storage: 'Storage',
  hydrogen_node: 'Hydrogen node', electrolyser: 'Electrolyser', hydrogen_store: 'Hydrogen store', hydrogen_pipeline: 'Hydrogen pipeline', load: 'Demand', distribution_network: 'Distribution network',
}
export const size = (c: Component): [number, string] | null => {
  for (const [f, u] of [['p_max_mw', 'MW'], ['p_ac_mw', 'MW'], ['p_discharge_mw', 'MW'], ['p_peak_mw', 'MW'], ['p_mw', 'MW'], ['sn_mva', 'MVA'], ['import_max_mw', 'MW'], ['v_nom_kv', 'kV'], ['length_km', 'km'], ['capacity_kg', 'kg'], ['demand_kg_per_h', 'kg/h'], ['q_mvar', 'Mvar']] as const) {
    if (typeof c[f] === 'number') return [c[f] as number, u]
  }
  return null
}
