/* Assembles src/ into one self-contained index.html. No dependencies: node build.mjs */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const ROOT = path.dirname(fileURLToPath(import.meta.url)), read = f => fs.readFileSync(path.join(ROOT, f), 'utf8');
export const ORDER = ['js/00-core', 'js/10-calc', 'js/15-commentary', 'js/20-engine', 'js/30-simulate', 'js/35-codec', 'js/40-adapters', 'data/demo', 'data/archive', 'js/45-store', 'js/50-charts', 'js/60-ui', 'js/62-views-match', 'js/64-views-analysis', 'js/66-views-records', 'js/68-views-tools', 'js/90-app'];
const js = ORDER.map(f => read(`src/${f}.js`).trim()).join('\n\n');
if (/<\/script/i.test(js)) throw new Error('Source contains a closing script tag.');
const font = fs.readFileSync(path.join(ROOT, 'assets/inter-latin-wght-normal.woff2')).toString('base64');
const parts = {
  FONT: `/* Inter, SIL Open Font License 1.1 */\n@font-face { font-family: 'Inter Variable'; font-weight: 100 900; font-display: swap; src: url(data:font/woff2;base64,${font}) format('woff2'); }`,
  CSS: read('src/styles.css').trim(), JS: js,
};
const out = read('src/template.html').replace(/\/\*\{\{(\w+)\}\}\*\//g, (_, k) => parts[k]);
fs.writeFileSync(path.join(ROOT, 'index.html'), out);
console.log(`index.html written: ${(out.length / 1024).toFixed(0)} KB`);
