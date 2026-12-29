/* ============================================================
   Builds src/data/demo.js — the demonstration dataset.
   Every player, ground, official and event is invented. Matches are
   played out by the Simulate model through the real Engine, and seeds
   are searched until the innings totals fit the requested storyline.
   Run:  node tools/generate-demo.mjs
   ============================================================ */
import fs from 'node:fs';
import path from 'node:path';
import { loadEngine, ROOT } from './lib.mjs';
const { Engine, Simulate, Codec, Calc } = loadEngine({ data: false });

const P = (id, name, short, role, bat, bowl, skill) => ({ id, name, short, role, bat, ...(bowl ? { bowl } : {}), skill });
const ENG = [
  P('E1', 'Henry Ashdown', 'Ashdown', 'Opening batter', 'RHB', null, { bat: 0.74, tempo: 0.95 }),
  P('E2', 'Tobias Wrenfield', 'Wrenfield', 'Opening batter', 'LHB', null, { bat: 0.68, tempo: 1.08 }),
  P('E3', 'Callum Thackray', 'Thackray', 'Top-order batter', 'RHB', 'Right-arm off break', { bat: 0.76, bowl: 0.22, speed: 83, tempo: 0.92 }),
  P('E4', 'Edmund Harcastle', 'Harcastle', 'Captain · batter', 'RHB', null, { bat: 0.84, tempo: 1.0, field: 2.4 }),
  P('E5', 'Jamie Penhallow', 'Penhallow', 'Middle-order batter', 'LHB', null, { bat: 0.77, tempo: 1.18, field: 2 }),
  P('E6', 'Rafe Lockyer', 'Lockyer', 'Wicketkeeper-batter', 'RHB', null, { bat: 0.68, tempo: 1.22 }),
  P('E7', 'Daniel Ormsby', 'Ormsby', 'All-rounder', 'RHB', 'Right-arm medium-fast', { bat: 0.63, bowl: 0.55, speed: 131, tempo: 1.15 }),
  P('E8', 'Zain Merali', 'Merali', 'Spin bowler', 'LHB', 'Slow left-arm orthodox', { bat: 0.4, bowl: 0.66, speed: 84, tempo: 0.95 }),
  P('E9', 'Lewis Garrick', 'Garrick', 'Fast bowler', 'RHB', 'Right-arm fast', { bat: 0.28, bowl: 0.76, speed: 142, newBall: 1, tempo: 1.05 }),
  P('E10', 'Nathan Holloway', 'Holloway', 'Seam bowler', 'RHB', 'Right-arm fast-medium', { bat: 0.2, bowl: 0.74, speed: 134, newBall: 1, tempo: 0.9 }),
  P('E11', 'Marcus Tyrell-Boyd', 'Tyrell-Boyd', 'Seam bowler', 'LHB', 'Left-arm fast-medium', { bat: 0.12, bowl: 0.68, speed: 137, tempo: 0.8 }),
];
const RSA = [
  P('S1', 'Ruan Esterveld', 'Esterveld', 'Opening batter', 'RHB', null, { bat: 0.73, tempo: 0.92 }),
  P('S2', 'Pieter Vosloo', 'Vosloo', 'Opening batter', 'LHB', null, { bat: 0.7, tempo: 0.95 }),
  P('S3', 'Thabang Mokwena', 'Mokwena', 'Top-order batter', 'RHB', null, { bat: 0.75, tempo: 1.0 }),
  P('S4', 'Christiaan Rademeyer', 'Rademeyer', 'Captain · batter', 'RHB', null, { bat: 0.83, tempo: 0.98, field: 2.2 }),
  P('S5', 'Lwazi Nkabinde', 'Nkabinde', 'Middle-order batter', 'LHB', 'Right-arm off break', { bat: 0.76, bowl: 0.2, speed: 82, tempo: 1.12, field: 2 }),
  P('S6', 'Hannes Kriel', 'Kriel', 'Wicketkeeper-batter', 'RHB', null, { bat: 0.67, tempo: 1.1 }),
  P('S7', 'Jaco Swanevelder', 'Swanevelder', 'All-rounder', 'RHB', 'Right-arm fast-medium', { bat: 0.6, bowl: 0.6, speed: 134, tempo: 1.12 }),
  P('S8', 'Sandile Mthethwa', 'Mthethwa', 'Spin bowler', 'RHB', 'Right-arm leg break', { bat: 0.38, bowl: 0.67, speed: 82, tempo: 1.0 }),
  P('S9', 'Barend Terblans', 'Terblans', 'Fast bowler', 'RHB', 'Right-arm fast', { bat: 0.26, bowl: 0.78, speed: 144, newBall: 1, tempo: 1.1 }),
  P('S10', 'Tumelo Sekgala', 'Sekgala', 'Seam bowler', 'RHB', 'Right-arm fast-medium', { bat: 0.2, bowl: 0.72, speed: 136, newBall: 1, tempo: 0.9 }),
  P('S11', 'Riaan Oosthuis', 'Oosthuis', 'Fast bowler', 'LHB', 'Left-arm fast', { bat: 0.12, bowl: 0.71, speed: 141, tempo: 0.85 }),
];
const players = Object.fromEntries([...ENG, ...RSA].map(p => [p.id, p]));
const teams = {
  ENG: { id: 'ENG', name: 'England', code: 'ENG', flag: 'eng', captain: 'E4', keeper: 'E6', players: ENG.map(p => p.id) },
  RSA: { id: 'RSA', name: 'South Africa', code: 'RSA', flag: 'rsa', captain: 'S4', keeper: 'S6', players: RSA.map(p => p.id) },
};
const officials = { umpires: ['Graham Pellow (New Zealand)', 'Anil Rathore (India)'], third: 'Colm Devereux (Ireland)', referee: 'Winston Bascombe (West Indies)' };
const shell = (id, meta) => ({ id, source: 'demo', meta: { teams: ['RSA', 'ENG'], officials, series: 'demo-2027', ...meta }, teams, players, events: [], audit: [] });

/* ---------- Test match, with a clock ---------- */
function playInnings(match, clock, r, stop) {
  const api = Engine.create(match), S = api.S, ev = match.events;
  for (const e of ev) api.apply(e);
  const put = e => { const bad = api.apply(e); if (bad) throw new Error(`${e.t}: ${bad}`); ev.push(e); };
  put({ t: 'innings', bat: clock.next });
  while (!S.cur.closed) {
    if (!S.over && S.ends.s && S.ends.n) {
      // Between overs: is a break due?
      const s = clock.sess, m = clock.m;
      if (s === 'Morning' && m >= 778) { put({ t: 'break', k: 'Lunch' }); clock.m = Math.max(820, m + 40); clock.sess = 'Afternoon'; put({ t: 'session', day: clock.day, s: 'Afternoon', m: Math.round(clock.m) }); }
      else if (s === 'Afternoon' && m >= 938) { put({ t: 'break', k: 'Tea' }); clock.m = Math.max(960, m + 20); clock.sess = 'Evening'; put({ t: 'session', day: clock.day, s: 'Evening', m: Math.round(clock.m) }); }
      else if (s === 'Evening' && (clock.balls >= clock.quota || m >= 1110)) {
        put({ t: 'break', k: 'Stumps' });
        if (stop && stop('stumps', S, clock)) return null;
        clock.day++; clock.m = 660; clock.sess = 'Morning'; clock.balls = 0; clock.quota = 540; clock.marks.push({ k: `Stumps, day ${clock.day - 1}`, n: ev.length });
        put({ t: 'session', day: clock.day, s: 'Morning', m: 660 });
      }
      const inn = S.cur;
      if (inn.balls - inn.newBallAt >= 480 && inn.balls - inn.newBallAt < 540 && r() < 0.8) put({ t: 'newball' });
    }
    if (!S.over && !S.bowler && S.ends.s && S.ends.n) { const p = Simulate.nextBowler(api, r); put({ t: 'bowler', p, m: Math.round(clock.m) }); continue; }
    const before = S.over ? S.over.no : null, w0 = S.cur.wkts, e = Simulate.nextEvent(api, r);
    put(e);
    if (e.t === 'ball') {
      if (!e.wd && !e.nb) clock.balls++;
      if (S.cur.wkts > w0) clock.m += 1.7; if (e.rv) clock.m += 1.5;
      if (!S.over && !S.cur.closed) clock.m += Math.max(3.3, r.normal(3.95, 0.3));
      if (stop && stop('ball', S, clock)) return null;
    }
  }
  clock.m += 10; clock.quota -= 12; clock.next = S.cur.bowl;
  return S;
}
const clone = o => JSON.parse(JSON.stringify(o));
function search(label, base, clock, test, stop, from = 1, max = 60000) {
  for (let seed = from; seed < from + max; seed++) {
    const m = { ...base, events: base.events.slice() }, c = clone(clock);
    const S = playInnings(m, c, Simulate.rng(seed * 7919 + label.length * 104729), stop);
    if (S && test(S, c)) { console.log(`${label}: seed ${seed} → ${S.cur.runs}/${S.cur.wkts} in ${Calc.overs(S.cur.balls)} overs, day ${c.day}`); return { m, c, S }; }
  }
  throw new Error(`No seed satisfied ${label}`);
}
const startClock = next => ({ day: 1, m: 660, sess: 'Morning', balls: 0, quota: 540, next, marks: [] });
const top = S => Math.max(...[...S.cur.batting.values()].map(b => b.runs));
const best = S => Math.max(...[...S.cur.bowling.values()].map(b => b.wkts));
const extrasOk = S => S.cur.extras.total >= 7 && S.cur.extras.total <= 24 && S.cur.extras.b < 9;
const usedAll = S => [...S.cur.bowling.values()].filter(b => b.balls >= 36).length >= 4;

const test = shell('demo-test', {
  format: 'TEST', competition: 'Demonstration Test Series', matchNo: '3rd Test', venue: 'The Meridian Ground', city: 'Greenwich', country: 'England',
  ends: ['Observatory End', 'River End'], dates: '5–9 August 2027', year: 2027, days: 5, oversPerDay: 90, changeOvers: 2, start: 660, close: 1080,
  toss: { winner: 'RSA', decision: 'bat' }, conditions: 'Dry surface, light cloud',
});
test.events.push({ t: 'session', day: 1, s: 'Morning', m: 660 });
let a = search('SA 1st', test, startClock('RSA'), S => S.cur.runs === 247 && S.cur.balls >= 446 && S.cur.balls <= 486 && top(S) >= 60 && top(S) < 110 && extrasOk(S) && usedAll(S));
let b = search('ENG 1st', a.m, a.c, S => S.cur.runs === 267 && S.cur.balls >= 446 && S.cur.balls <= 486 && top(S) >= 70 && extrasOk(S) && best(S) >= 4 && usedAll(S));
let c = search('SA 2nd', b.m, b.c, S => S.cur.runs >= 238 && S.cur.runs <= 285 && top(S) >= 70 && extrasOk(S) && usedAll(S),
  (k, S, ck) => k === 'stumps' ? ck.day === 2 && !(S.cur.runs === 83 && S.cur.wkts === 2) : ck.day === 2 && (S.cur.wkts > 2 || S.cur.runs > 84));
let pause = null;
let d = search('ENG 2nd', c.m, c.c, (S, ck) => {
  const list = S.cur.ballsList, mark = list.find(x => x.wktsAfter === 5 && S.cur.target - x.scoreAfter <= 84 && S.cur.target - x.scoreAfter >= 58);
  if (!mark) return false;
  const near = list.findIndex(x => x.i > mark.i + 20 && x.wktsAfter === 5 && x.legal && S.cur.target - x.scoreAfter >= 48 && x.label.endsWith('.4'));
  pause = near;
  return near > 0 && S.result && S.result.winner === 'ENG' && S.cur.wkts >= 7 && S.cur.wkts <= 9 && extrasOk(S) && ck.day >= 4;
});
const T = d.m, marks = d.c.marks.map(x => ({ label: x.k, at: x.n }));
let seen = -1, live = 0;
{ let inn = 0; for (let i = 0; i < T.events.length; i++) { const e = T.events[i]; if (e.t === 'innings') inn++; if (inn === 4 && e.t === 'ball' && ++seen === pause) { live = i + 1; break; } } }
const checkpoints = [...marks.filter(x => x.at < live), { label: 'Live: fourth innings', at: live }, ...marks.filter(x => x.at > live), { label: 'Match complete', at: T.events.length }];
T.events.push();
console.log('Live point:', Engine.derive(T, live).headline, '| Final:', Engine.derive(T).headline, '| Marks', checkpoints);

/* ---------- Limited-overs demonstrations ---------- */
function limited(match, order, totals, seed0) {
  for (let seed = seed0; seed < seed0 + 40000; seed++) {
    const r = Simulate.rng(seed), m = { ...match, events: [{ t: 'innings', bat: order[0] }] }, api = Engine.create(m); api.apply(m.events[0]);
    let e; const run = () => { while ((e = Simulate.nextEvent(api, r))) { api.apply(e); m.events.push(e); } };
    run(); if (!totals.first(api.S.cur)) continue;
    const brk = { t: 'break', k: 'Innings break' }, nx = { t: 'innings', bat: order[1] }; api.apply(brk); api.apply(nx); m.events.push(brk, nx); run();
    if (!totals.second(api.S.cur, api.S)) continue;
    const at = m.events.findLastIndex(x => x.t === 'ball' ) ; let count = 0, inn = 0, stop = at;
    for (let i = 0; i < m.events.length; i++) { if (m.events[i].t === 'innings') inn++; if (inn === 2 && m.events[i].t === 'ball' && !m.events[i].wd && !m.events[i].nb && ++count === totals.pause) { stop = i + 1; break; } }
    console.log(`${match.id}: seed ${seed}`, Engine.derive(m, stop).headline, '|', Engine.derive(m).headline);
    return { m, checkpoints: [{ label: 'Live: the chase', at: stop }, { label: 'Match complete', at: m.events.length }] };
  }
  throw new Error('no seed for ' + match.id);
}
const t20 = limited(shell('demo-t20', { format: 'T20', competition: 'Demonstration T20I Series', matchNo: '2nd T20I', venue: 'Quayside Park', city: 'Bristol', country: 'England', ends: ['Dock End', 'Pavilion End'], dates: '21 August 2027', year: 2027, toss: { winner: 'ENG', decision: 'field' }, conditions: 'Floodlit', start: 1110 }),
  ['RSA', 'ENG'], { first: i => i.runs >= 172 && i.runs <= 188 && i.balls === 120 && i.wkts >= 5, second: (i, S) => S.result && !S.result.tie && i.balls >= 114 && i.wkts >= 5 && i.ballsList.some(x => x.label === '14.2' && x.wktsAfter <= 5 && i.target - x.scoreAfter < 64), pause: 86 }, 500);
const odi = limited(shell('demo-odi', { format: 'ODI', competition: 'Demonstration ODI Series', matchNo: '1st ODI', venue: 'Castle Moor', city: 'Leeds', country: 'England', ends: ['Castle End', 'Moor End'], dates: '27 August 2027', year: 2027, toss: { winner: 'ENG', decision: 'bat' }, conditions: 'Overcast early, brightening', start: 660 }),
  ['ENG', 'RSA'], { first: i => i.runs >= 268 && i.runs <= 296 && i.balls >= 294 && i.wkts >= 7, second: (i, S) => S.result && i.balls >= 286 && i.wkts >= 6 && i.ballsList.some(x => x.label === '38.3' && x.wktsAfter <= 5 && i.target - x.scoreAfter < 84), pause: 231 }, 900);

/* ---------- Earlier Tests in the series, kept as scorecards ---------- */
function toCards(match) {
  const D = Engine.derive(match);
  return D.innings.map(inn => ({
    t: 'card', bat: inn.bat, ...(inn.followOn ? { fo: true } : {}),
    batting: [...inn.batting.values()].map(x => ({ p: x.pid, r: x.runs, b: x.balls, f4: x.f4, f6: x.f6, k: x.out ? x.out.k : 'not out', ...(x.out?.bowler ? { bowler: x.out.bowler } : {}), ...(x.out?.f ? { f: x.out.f } : {}) })),
    bowling: [...inn.bowling.values()].map(x => ({ p: x.pid, balls: x.balls, m: x.maidens, r: x.runs, w: x.wkts, wd: x.wd, nb: x.nb })),
    extras: { b: inn.extras.b, lb: inn.extras.lb, wd: inn.extras.wd, nb: inn.extras.nb, pen: 0 }, balls: inn.balls, wkts: inn.wkts, why: inn.closeReason, closed: true,
    fow: inn.fow.map(f => ({ p: f.pid, runs: f.runs, over: f.over })),
  }));
}
function earlier(id, meta, first, want, seed0) {
  for (let s = seed0; ; s++) {
    let m = shell(id, meta); m.events.push({ t: 'session', day: 1, s: 'Morning', m: 660 });
    const ck = startClock(first), r = Simulate.rng(s * 31); let S;
    for (let n = 0; n < 4; n++) { S = playInnings(m, ck, r); if (S.result) break; if (n === 1) ck.next = first; if (ck.day > 5) break; }
    if (S.result && S.result.winner === want && ck.day <= 5 && S.innings.length === 4 && S.innings.every(i => i.runs > 120 && i.runs < 480)) {
      console.log(id, Engine.derive(m).headline, S.innings.map(i => i.runs));
      return { ...m, events: toCards(m) };
    }
  }
}
const base = { format: 'TEST', competition: 'Demonstration Test Series', country: 'England', year: 2027, days: 5, oversPerDay: 90 };
const first = earlier('demo-test-1', { ...base, matchNo: '1st Test', venue: 'Castle Moor', city: 'Leeds', ends: ['Castle End', 'Moor End'], dates: '22–26 July 2027', toss: { winner: 'ENG', decision: 'bat' } }, 'ENG', 'ENG', 100);
const second = earlier('demo-test-2', { ...base, matchNo: '2nd Test', venue: 'Quayside Park', city: 'Bristol', ends: ['Dock End', 'Pavilion End'], dates: '29 July–2 August 2027', toss: { winner: 'RSA', decision: 'bat' } }, 'RSA', 'RSA', 300);

/* ---------- Career logs ---------- */
const OPP = ['Australia', 'India', 'New Zealand', 'Pakistan', 'Sri Lanka', 'West Indies', 'Bangladesh', 'Ireland'];
function career(p, seed) {
  const r = Simulate.rng(seed), q = p.skill.bat, tempo = p.skill.tempo || 1, n = Math.round(24 + r() * 52), bat = [], bowl = [];
  for (let i = 0; i < n; i++) {
    const year = 2027 - Math.floor((n - 1 - i) / 13) - (i < 3 ? 0 : 0), home = r() < 0.52 ? 1 : 0, opp = Math.floor(r() * OPP.length);
    const mean = 5 + 48 * q ** 2.1 * (home ? 1.12 : 0.9);
    let runs = Math.floor(-Math.log(1 - r()) * mean); if (r() < 0.07) runs = 0; runs = Math.min(runs, 268);
    const sr = clamp(r.normal(52 * tempo, 9), 28, 96), balls = Math.max(runs ? Math.ceil(runs * 0.6) : 1, Math.round(runs / sr * 100 + r() * 8));
    const f6 = runs > 30 && r() < 0.3 * tempo ? 1 + Math.floor(r() * 3) : 0, f4 = Math.floor(Math.max(0, runs - f6 * 6) * (0.42 + r() * 0.18) / 4);
    const no = r() < (q < 0.45 ? 0.24 : 0.09) ? 1 : 0, spinShare = clamp(r.normal(0.32, 0.16), 0, 0.7);
    const pr = Math.round(runs * (1 - spinShare)), pb = clamp(Math.round(balls * (1 - spinShare * (0.8 + r() * 0.4))), pr ? 1 : 0, balls - (runs > pr ? 1 : 0));
    bat.push([year % 100, opp, home, runs, balls, f4, f6, no, pr, pb, no ? 0 : (r() < 0.68 ? 1 : 0)]);
  }
  if (p.skill.bowl > 0.15) {
    const part = p.skill.bowl < 0.4;
    for (let i = 0; i < n; i++) {
      if (part && r() < 0.6) continue;
      const year = 2027 - Math.floor((n - 1 - i) / 13), home = r() < 0.52 ? 1 : 0, opp = Math.floor(r() * OPP.length), inns = 1 + Math.floor(r() * 4);
      const balls = Math.round(clamp(r.normal(part ? 30 : 104, part ? 14 : 32), 6, 210)); let w = 0;
      for (let k = 0; k < balls; k++) if (r() < 0.0095 + p.skill.bowl * 0.0125 + (inns > 2 ? 0.002 : 0)) w++;
      w = Math.min(w, 8);
      const runs = Math.round(balls / 6 * clamp(r.normal(3.95 - p.skill.bowl * 1.0, 0.55), 1.4, 6)), fours = Math.floor(runs * (0.44 + r() * 0.16) / 4);
      bowl.push([year % 100, opp, home, inns, balls, Math.floor(balls / 6 * clamp(r.normal(0.2, 0.08), 0, 0.5)), runs, w, Math.round(balls * clamp(r.normal(0.72, 0.05), 0.5, 0.88)), fours]);
    }
  }
  const matches = Math.round(n / 1.8), kp = /keeper/i.test(p.role), slip = (p.skill.field || 1) > 1.5;
  return { m: matches, bat: bat.map(x => x.join(',')).join(' '), bowl: bowl.map(x => x.join(',')).join(' '),
    field: { ct: Math.round(matches * (kp ? 2.9 : slip ? 1.1 : 0.45)), st: kp ? Math.round(matches * 0.16) : 0, ro: Math.round(matches * 0.06 * r() * 2), drop: Math.round(matches * (kp ? 0.18 : 0.12)) } };
}
function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }
const careers = {}; [...ENG, ...RSA].forEach((p, i) => { careers[p.id] = career(p, 4200 + i * 17); });

/* ---------- Write ---------- */
const pack = (m, extra = {}) => { const { events, teams: _t, players: _p, ...rest } = m; return { ...rest, ...extra, log: Codec.encode(events) }; };
const again = Codec.decode(Codec.encode(T.events));
if (JSON.stringify(Engine.derive({ ...T, events: again }).innings.map(i => [i.runs, i.wkts, i.balls])) !== JSON.stringify(Engine.derive(T).innings.map(i => [i.runs, i.wkts, i.balls]))) throw new Error('codec mismatch');
const data = {
  notice: 'Demonstration data. Players, grounds, officials and events are invented.',
  opponents: OPP, teams, players, careers,
  matches: [pack(T, { checkpoints, start: live }), pack(t20.m, { checkpoints: t20.checkpoints, start: t20.checkpoints[0].at }), pack(odi.m, { checkpoints: odi.checkpoints, start: odi.checkpoints[0].at }), pack(first), pack(second)],
};
const out = `/* GENERATED by tools/generate-demo.mjs — demonstration data, entirely fictional. */\nconst DEMO_DATA = ${JSON.stringify(data)};\n`;
fs.writeFileSync(path.join(ROOT, 'src/data/demo.js'), out);
console.log(`demo.js ${(out.length / 1024).toFixed(0)} KB`);
