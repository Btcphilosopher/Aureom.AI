/* ============================================================
   CORE — escaping templates, formatting and small utilities
   ============================================================ */
const APP_VERSION = '1.0.0';

const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, c =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/** Marks a string as already-safe markup so html`` does not escape it again. */
class SafeHtml { constructor(s) { this.s = s; } toString() { return this.s; } }
const safe = s => new SafeHtml(s);

/** Tagged template that escapes every interpolation unless it is SafeHtml. */
function html(strings, ...values) {
  let out = strings[0];
  for (let i = 0; i < values.length; i++) out += renderValue(values[i]) + strings[i + 1];
  return new SafeHtml(out);
}
function renderValue(v) {
  if (v === null || v === undefined || v === false || v === true) return '';
  if (v instanceof SafeHtml) return v.s;
  if (Array.isArray(v)) return v.map(renderValue).join('');
  return escapeHtml(v);
}

const Fmt = {
  num: (v, dp = 0) => (v === null || v === undefined || !Number.isFinite(v)) ? '–' : v.toFixed(dp),
  int: v => (v === null || v === undefined || !Number.isFinite(v)) ? '–' : Math.round(v).toLocaleString('en-GB'),
  pct: (v, dp = 0) => (v === null || v === undefined || !Number.isFinite(v)) ? '–' : v.toFixed(dp) + '%',
  signed: v => v > 0 ? '+' + v : String(v).replace('-', '−'),
  plural: (n, one, many) => `${n} ${n === 1 ? one : (many || one + 's')}`,
  ordinal: n => { const s = ['th', 'st', 'nd', 'rd'], v = n % 100; return n + (s[(v - 20) % 10] || s[v] || s[0]); },
  clock: m => m === null || m === undefined ? '' : `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(Math.round(m % 60)).padStart(2, '0')}`,
  time: ts => new Date(ts).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' }),
  dateTime: ts => new Date(ts).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }),
  score: (r, w, closed) => (closed === 'all out' || w === 10) ? `${r}` : `${r}/${w}`,
};

const sum = (list, f = x => x) => list.reduce((a, x) => a + (f(x) || 0), 0);
const groupBy = (list, f) => list.reduce((m, x) => { const k = f(x); (m[k] = m[k] || []).push(x); return m; }, {});
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
const uid = prefix => prefix + '-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6);

/** Small deterministic hash → 0..1. Used to vary wording without randomness. */
function hash01(...parts) {
  let h = 2166136261;
  for (const c of parts.join('|')) { h ^= c.charCodeAt(0); h = Math.imul(h, 16777619); }
  h ^= h >>> 15; h = Math.imul(h, 2246822507); h ^= h >>> 13;
  return (h >>> 0) / 4294967296;
}
const pickBy = (list, ...seed) => list[Math.floor(hash01(...seed) * list.length)];
