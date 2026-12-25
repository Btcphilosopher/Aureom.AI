// Writes public/basemap.json from Natural Earth (public domain): fine coasts for Europe, coarse ones elsewhere.
// Run with `node scripts/basemap.mjs` only when the source data changes.
import { readFileSync, writeFileSync } from 'node:fs'
import { feature } from 'topojson-client'

const read = (f) => JSON.parse(readFileSync(new URL(`../node_modules/world-atlas/${f}`, import.meta.url)))
const fine = read('countries-10m.json')
const coarse = read('countries-110m.json')
const [west, south, east, north] = [-26, 34, 45, 72]
const inside = (ring) => ring.some(([x, y]) => x > west && x < east && y > south && y < north)
const round = (ring, d) => {
  const out = []
  for (const [x, y] of ring) {
    const p = [Number(x.toFixed(d)), Number(y.toFixed(d))]
    const last = out.at(-1)
    if (!last || last[0] !== p[0] || last[1] !== p[1]) out.push(p)
  }
  return out
}
const parts = (f) => (f.geometry.type === 'Polygon' ? [f.geometry.coordinates] : f.geometry.coordinates)
const near = new Set()
const out = []
for (const f of feature(fine, fine.objects.countries).features) {
  const kept = parts(f).filter((p) => inside(p[0])).map((p) => p.map((r) => round(r, 3)).filter((r) => r.length > 5)).filter((p) => p.length)
  if (!kept.length || f.properties.name === 'Russia') continue
  near.add(f.properties.name)
  out.push({ type: 'Feature', properties: { name: f.properties.name }, geometry: { type: 'MultiPolygon', coordinates: kept } })
}
for (const f of feature(coarse, coarse.objects.countries).features) {
  if (near.has(f.properties.name)) continue
  out.push({ type: 'Feature', properties: { name: f.properties.name }, geometry: { type: 'MultiPolygon', coordinates: parts(f).map((p) => p.map((r) => round(r, 2))) } })
}
const text = JSON.stringify({ type: 'FeatureCollection', features: out })
writeFileSync(new URL('../public/basemap.json', import.meta.url), text)
console.log(out.length, 'countries', Math.round(text.length / 1024), 'kB')
