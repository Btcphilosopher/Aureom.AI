/* Loads the DOM-free modules for use from Node (tools and tests). */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const MODULES = ['00-core', '10-calc', '15-commentary', '20-engine', '30-simulate', '35-codec', '40-adapters'];
export function loadEngine({ data = true } = {}) {
  const read = f => fs.existsSync(f) ? fs.readFileSync(f, 'utf8') : '';
  let src = MODULES.map(m => read(path.join(ROOT, 'src/js', m + '.js'))).join('\n');
  const names = ['Calc', 'Results', 'Geometry', 'Commentary', 'Engine', 'Simulate', 'Codec', 'Fmt', 'FORMATS', 'BALLS_PER_OVER'];
  if (src.includes('const Adapters')) names.push('Adapters');
  if (data) for (const [f, n] of [['demo.js', 'DEMO_DATA'], ['archive.js', 'ARCHIVE']]) {
    const s = read(path.join(ROOT, 'src/data', f)); if (s) { src += '\n' + s; names.push(n); }
  }
  return new Function(`${src}\nreturn { ${names.join(', ')} };`)();
}
