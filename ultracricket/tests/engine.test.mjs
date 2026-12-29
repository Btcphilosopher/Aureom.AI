/* Run: node --test tests/engine.test.mjs */
import test from 'node:test';
import assert from 'node:assert/strict';
import { loadEngine } from '../tools/lib.mjs';
const { Calc, Engine, Results, Codec, Adapters, Simulate, DEMO_DATA, ARCHIVE, Geometry } = loadEngine();

const demo = i => { const m = DEMO_DATA.matches[i]; return { ...m, teams: DEMO_DATA.teams, players: DEMO_DATA.players, events: Codec.decode(m.log), audit: [] }; };
const side = p => Array.from({ length: 11 }, (_, i) => p + (i + 1));
function fresh(format = 'TEST', meta = {}) {
  const players = {}; for (const id of [...side('A'), ...side('B')]) players[id] = { id, name: id, short: id, bat: 'RHB', bowl: 'Right-arm fast' };
  return { id: 't', meta: { format, teams: ['AAA', 'BBB'], days: 5, ...meta }, players, events: [],
    teams: { AAA: { id: 'AAA', name: 'Alpha', players: side('A'), keeper: 'A6' }, BBB: { id: 'BBB', name: 'Beta', players: side('B'), keeper: 'B6' } } };
}
function play(format, meta) {
  const m = fresh(format, meta), api = Engine.create(m);
  const put = ev => { const bad = api.apply(ev); if (bad) throw new Error(bad); m.events.push(ev); };
  const start = (bat = 'AAA') => { const p = bat === 'AAA' ? 'A' : 'B', q = p === 'A' ? 'B' : 'A'; put({ t: 'innings', bat }); put({ t: 'bat', p: p + 1 }); put({ t: 'bat', p: p + 2 }); put({ t: 'bowler', p: q + 11 }); };
  const ball = (o = {}) => put({ t: 'ball', r: 0, ...o });
  return { m, api, S: api.S, put, start, ball };
}
const reconciles = m => { const D = Engine.derive(m); assert.deepEqual(D.warnings, []); const bad = Engine.audit(D).filter(x => !x.ok); assert.deepEqual(bad, []); return D; };

test('overs are legal balls, never decimals', () => {
  assert.equal(Calc.oversToBalls('12.4'), 76);
  assert.equal(Calc.overs(76), '12.4');
  assert.ok(Number.isNaN(Calc.oversToBalls('12.6')));
  assert.equal(Calc.runRate(76, 76), 6);              // 12.4 as a decimal would give 6.13
  assert.equal(Calc.economy(30, 30), 6);
});
test('rates with no denominator are unknown, not infinite', () => {
  assert.equal(Calc.strikeRate(0, 0), null); assert.equal(Calc.bowlingAverage(40, 0), null); assert.equal(Calc.battingAverage(50, 0), null);
});
test('DLS needs its inputs and follows the Standard Edition arithmetic', () => {
  assert.equal(Calc.dls({ s: 250, r1: 100 }), null);
  assert.equal(Calc.dls({ s: 250, r1: 90, r2: 95 }), null);               // needs G50 when R2 > R1
  assert.deepEqual([Calc.dls({ s: 250, r1: 100, r2: 80 }).par, Calc.dls({ s: 250, r1: 100, r2: 80 }).target], [200, 201]);
  assert.equal(Calc.dls({ s: 200, r1: 80, r2: 90, g: 245 }).target, 225);
});
test('wides and no-balls do not advance the over', () => {
  const g = play(); g.start();
  g.ball({ wd: 1 }); g.ball({ nb: 1 }); g.ball({ nb: 1, r: 4, bd: 4 }); g.ball();
  const i = g.S.cur, bat = i.batting.get('A1'), bowl = i.bowling.get('B11');
  assert.equal(i.balls, 1); assert.equal(i.runs, 7);
  assert.deepEqual(i.ballsList.map(b => b.label), ['0.1', '0.1', '0.1', '0.1']);
  assert.equal(bat.balls, 3); assert.equal(bat.runs, 4);       // a wide is not faced; a no-ball is
  assert.deepEqual([bowl.runs, bowl.wd, bowl.nb, bowl.balls], [7, 1, 2, 1]);
});
test('byes and leg byes are not charged to the bowler and keep a maiden', () => {
  const g = play(); g.start();
  g.ball({ b: 4 }); g.ball({ lb: 1 }); for (let i = 0; i < 4; i++) g.ball();
  const bowl = g.S.cur.bowling.get('B11');
  assert.deepEqual([bowl.runs, bowl.maidens, g.S.cur.runs, g.S.cur.extras.total], [0, 1, 5, 5]);
});
test('strike rotation: odd runs, wides run, boundaries and end of over', () => {
  const g = play(); g.start(); const on = () => g.S.ends.s;
  g.ball({ r: 1 }); assert.equal(on(), 'A2'); g.ball({ r: 2 }); assert.equal(on(), 'A2'); g.ball({ r: 3 }); assert.equal(on(), 'A1');
  g.ball({ wd: 1 }); assert.equal(on(), 'A1'); g.ball({ wd: 2 }); assert.equal(on(), 'A2'); g.ball({ lb: 1 }); assert.equal(on(), 'A1');
  g.ball({ r: 4, bd: 4 }); assert.equal(on(), 'A1'); g.ball(); assert.equal(on(), 'A2');       // sixth legal ball: ends change
  assert.equal(g.S.cur.balls, 6); assert.equal(g.S.bowler, null);
});
test('a single from the last ball keeps the strike', () => {
  const g = play(); g.start(); for (let i = 0; i < 5; i++) g.ball(); g.ball({ r: 1 });
  assert.equal(g.S.ends.s, 'A1');
});
test('over completion: same bowler refused, new bowler accepted', () => {
  const g = play(); g.start(); for (let i = 0; i < 6; i++) g.ball();
  assert.match(g.api.check({ t: 'ball', r: 0 }), /Select a bowler/);
  assert.match(g.api.check({ t: 'bowler', p: 'B11' }), /previous over/);
  assert.equal(g.api.check({ t: 'bowler', p: 'B10' }), null);
  assert.equal(g.S.cur.bowling.get('B11').maidens, 1);
});
test('wickets: credit, new batter at the vacant end, partnership and fall', () => {
  const g = play(); g.start(); g.ball({ r: 1 });
  g.ball({ w: { k: 'caught', out: 'A2', f: 'B3' } });
  const i = g.S.cur; assert.equal(i.bowling.get('B11').wkts, 1); assert.equal(i.fielding.get('B3').ct, 1);
  assert.match(g.api.check({ t: 'ball', r: 0 }), /incoming batter/);
  g.put({ t: 'bat', p: 'A3' }); assert.deepEqual(g.S.ends, { s: 'A3', n: 'A1' });
  assert.deepEqual([i.fow[0].runs, i.fow[0].over, i.fow[0].part], [1, '0.2', 1]);
});
test('run outs are not credited and place the survivor correctly', () => {
  const g = play(); g.start(); g.ball({ r: 1, w: { k: 'run out', out: 'A1', f: 'B4' } });   // out coming back for the second
  assert.equal(g.S.cur.bowling.get('B11').wkts, 0); assert.equal(g.S.cur.runs, 1);
  g.put({ t: 'bat', p: 'A3' }); assert.deepEqual(g.S.ends, { s: 'A3', n: 'A2' });
  g.ball({ w: { k: 'run out', out: 'A2', f: 'B4', end: 'n' } }); g.put({ t: 'bat', p: 'A4' }); assert.deepEqual(g.S.ends, { s: 'A3', n: 'A4' });
});
test('impossible dismissals are refused', () => {
  const g = play('T20'); g.start(); const w = k => ({ k, out: 'A1' });
  assert.match(g.api.check({ t: 'ball', wd: 1, w: w('bowled') }), /off a wide/);
  assert.equal(g.api.check({ t: 'ball', wd: 1, w: w('stumped') }), null);
  assert.match(g.api.check({ t: 'ball', nb: 1, w: w('caught') }), /off a no-ball/);
  assert.match(g.api.check({ t: 'ball', r: 1, w: w('lbw') }), /No runs/);
  g.ball({ nb: 1 }); assert.equal(g.S.freeHit, true);
  assert.match(g.api.check({ t: 'ball', w: w('bowled') }), /free hit/);
  g.ball({ wd: 1 }); assert.equal(g.S.freeHit, true); g.ball(); assert.equal(g.S.freeHit, false);
});
test('retired hurt may resume; retired out and absent may not', () => {
  const g = play(); g.start(); g.put({ t: 'retire', p: 'A1', k: 'retired hurt' }); g.put({ t: 'bat', p: 'A3' });
  assert.equal(g.S.cur.wkts, 0); assert.ok(g.api.eligible().includes('A1'));
  g.put({ t: 'retire', p: 'A2', k: 'retired out' }); assert.equal(g.S.cur.wkts, 1); assert.ok(!g.api.eligible().includes('A2'));
  g.put({ t: 'absent', p: 'A11' }); assert.ok(!g.api.eligible().includes('A11'));
  g.put({ t: 'bat', p: 'A1' }); assert.equal(g.S.cur.batting.get('A1').status, 'batting');
});
test('penalty runs reach the right side and total', () => {
  const g = play(); g.start(); g.put({ t: 'pen', to: 'AAA', runs: 5 }); assert.equal(g.S.cur.runs, 5); assert.equal(g.S.cur.bowling.get('B11').runs, 0);
  g.put({ t: 'pen', to: 'BBB', runs: 5 }); g.put({ t: 'close', why: 'declared' }); g.put({ t: 'innings', bat: 'BBB' });
  assert.equal(g.S.cur.runs, 5); assert.equal(g.S.cur.extras.pen, 5);
});
test('ten wickets end the innings', () => {
  const g = play(); g.start(); let next = 3, b = 0;
  while (!g.S.cur.closed) { if (!g.S.bowler) g.put({ t: 'bowler', p: b++ % 2 ? 'B11' : 'B10' }); g.ball({ w: { k: 'bowled', out: g.S.ends.s } }); if (!g.S.cur.closed) g.put({ t: 'bat', p: 'A' + next++ }); }
  assert.deepEqual([g.S.cur.wkts, g.S.cur.closeReason, g.S.cur.balls], [10, 'all out', 10]);
  assert.match(g.api.check({ t: 'innings', bat: 'AAA' }), /other side/);
  reconciles(g.m);
});
function quick(g, bat, runs, why = 'declared') { g.start(bat); let n = 0; while (runs > 0 && !g.S.cur.closed) { if (!g.S.bowler) g.put({ t: 'bowler', p: (bat === 'AAA' ? 'B' : 'A') + (10 + n++ % 2) }); const r = runs >= 6 ? 6 : runs >= 2 ? 2 : 1; g.ball({ r, bd: r === 6 ? 6 : 0 }); runs -= r; } if (!g.S.cur.closed && why) g.put({ t: 'close', why }); }
test('Test lead, target, follow-on and results', () => {
  let g = play(); quick(g, 'AAA', 400); quick(g, 'BBB', 201); assert.equal(g.api.followOnState().available, false);
  g = play(); quick(g, 'AAA', 400); quick(g, 'BBB', 200); assert.equal(g.api.followOnState().available, true);
  quick(g, 'BBB', 150); let D = Engine.derive(g.m); assert.equal(D.headline, 'Alpha won by an innings and 50 runs'); assert.equal(D.innings[2].followOn, true);
  g = play(); quick(g, 'AAA', 247); quick(g, 'BBB', 267); quick(g, 'AAA', 83, null); D = Engine.derive(g.m);
  assert.equal(D.pos.firstLead, -20); assert.equal(D.pos.lead, 63); assert.equal(D.headline, 'Alpha lead by 63 runs');
  g.put({ t: 'close', why: 'declared' }); quick(g, 'BBB', 40, null); D = Engine.derive(g.m); assert.equal(D.pos.target, 64); assert.equal(D.pos.required, 24);
  quickMore(g, 24); D = Engine.derive(g.m); assert.equal(D.headline, 'Beta won by 10 wickets');
});
function quickMore(g, runs) { let n = 0; while (runs > 0 && !g.S.cur.closed) { if (!g.S.bowler) { const o = g.api.eligibleBowlers().find(b => b.ok); g.put({ t: 'bowler', p: o.pid }); } const r = Math.min(runs, runs >= 6 ? 6 : 1); g.ball({ r, bd: r === 6 ? 6 : 0 }); runs -= r; n++; } }
test('follow-on thresholds by match length', () => assert.deepEqual([5, 4, 3, 2, 1].map(Calc.followOnThreshold), [200, 150, 150, 100, 75]));
test('limited-overs innings stop at the over limit; bowlers have a maximum', () => {
  const g = play('T20'); g.start(); let n = 0;
  while (!g.S.cur.closed) { if (!g.S.bowler) { const o = g.api.eligibleBowlers().filter(b => b.ok); g.put({ t: 'bowler', p: o[n++ % o.length].pid }); } g.ball({ r: 1 }); }
  assert.deepEqual([g.S.cur.balls, g.S.cur.closeReason], [120, 'overs complete']); assert.ok([...g.S.cur.bowling.values()].every(b => b.balls <= 24));
});
test('results from totals: all three margins, ties and revised targets', () => {
  const r = (format, innings, extra = {}) => Results.resolve({ format, teams: ['A', 'B'], innings: innings.map(([bat, runs, wkts, closed = true]) => ({ bat, runs, wkts, closed })), ...extra });
  assert.deepEqual(r('ODI', [['A', 250, 8], ['B', 251, 4, false]]).margin, 6);
  assert.equal(r('ODI', [['A', 250, 8], ['B', 250, 10]]).tie, true);
  assert.equal(r('T20', [['A', 97, 5], ['B', 54, 5]], { target: 69 }).margin, 14);
  assert.equal(r('TEST', [['A', 200, 10], ['B', 300, 10], ['A', 50, 10]]).by, 'innings');
});
test('demonstration matches replay cleanly and reconcile', () => {
  for (let i = 0; i < DEMO_DATA.matches.length; i++) reconciles(demo(i));
  const m = demo(0), D = Engine.derive(m, m.checkpoints[1].at);
  assert.deepEqual(D.innings.map(x => [x.bat, x.runs, x.wkts]), [['RSA', 247, 10], ['ENG', 267, 10], ['RSA', 83, 2]]);
  assert.equal(D.headline, 'South Africa lead by 63 runs');
});
test('every published margin in the archive follows from its totals', () => {
  const margin = d => { const m = ARCHIVE.matches.find(x => x.d === d); return Results.resolve({ format: m.f, teams: ['ENG', 'RSA'], innings: m.i.map(([bat, runs, wkts]) => ({ bat, runs, wkts, closed: true })) }); };
  const want = { '2012-07-19': ['RSA', 'innings', 12], '2012-08-16': ['RSA', 'runs', 51], '2015-12-26': ['ENG', 'runs', 241], '2016-01-14': ['ENG', 'wickets', 7], '2016-01-22': ['RSA', 'runs', 280], '2017-07-06': ['ENG', 'runs', 211], '2017-07-14': ['RSA', 'runs', 340], '2017-07-27': ['ENG', 'runs', 239], '2017-08-04': ['ENG', 'runs', 177], '2019-12-26': ['RSA', 'runs', 107], '2020-01-03': ['ENG', 'runs', 189], '2020-01-16': ['ENG', 'innings', 53], '2020-01-24': ['ENG', 'runs', 191], '2022-08-17': ['RSA', 'innings', 12], '2022-08-25': ['ENG', 'innings', 85], '2022-09-08': ['ENG', 'wickets', 9], '2026-12-17': ['ENG', 'runs', 218], '2019-05-30': ['ENG', 'runs', 104], '2023-10-21': ['RSA', 'runs', 229], '2025-03-01': ['RSA', 'wickets', 7], '2025-09-07': ['ENG', 'runs', 342], '2016-03-18': ['ENG', 'wickets', 2], '2024-06-21': ['RSA', 'runs', 7], '2025-09-12': ['ENG', 'runs', 146] };
  for (const [d, [w, by, n]] of Object.entries(want)) { const r = margin(d); assert.deepEqual([d, r.winner, r.by, r.margin], [d, w, by, n]); }
});
const shape = m => Engine.derive(m).innings.map(i => [i.runs, i.wkts, i.balls, i.extras.total, [...i.batting.values()].map(b => [b.runs, b.balls, b.f4, b.f6]), [...i.bowling.values()].map(b => [b.runs, b.wkts, b.balls, b.maidens])]);
test('JSON, ball CSV and scorecard CSV survive a round trip', () => {
  for (const i of [0, 1, 2]) {
    const m = demo(i), D = Engine.derive(m);
    const a = Adapters.parse(Adapters.toJson(m)); assert.deepEqual(a.problems, []); assert.deepEqual(shape(a.match), shape(m));
    const b = Adapters.parse(Adapters.ballsCsv(D)); assert.deepEqual(b.problems, []); assert.deepEqual(shape(b.match), shape(m));
    const c = Adapters.parse(Adapters.scorecardCsv(D)); assert.deepEqual(c.problems, []); assert.deepEqual(shape(c.match), shape(m)); assert.equal(Engine.derive(c.match).headline, D.headline);
  }
});
test('Cricsheet JSON imports, including run outs, wides, penalties and retirements', () => {
  const d = (batter, non_striker, bowler, r, x, w) => ({ batter, non_striker, bowler, runs: { batter: r, extras: x ? Object.values(x)[0] : 0, total: r + (x ? Object.values(x)[0] : 0) }, ...(x ? { extras: x } : {}), ...(w ? { wickets: [w] } : {}) });
  const names = p => Array.from({ length: 11 }, (_, i) => `${p} Player${i + 1}`), H = names('H'), V = names('V');
  const json = { meta: { data_version: '1.1.0' }, info: { teams: ['Hosts', 'Visitors'], match_type: 'T20', overs: 20, dates: ['2024-01-01'], venue: 'Somewhere', players: { Hosts: H, Visitors: V }, toss: { winner: 'Hosts', decision: 'bat' }, outcome: { winner: 'Visitors', by: { wickets: 10 } } },
    innings: [{ team: 'Hosts', overs: [{ over: 0, deliveries: [d(H[0], H[1], V[10], 4), d(H[0], H[1], V[10], 0, { wides: 1 }), d(H[0], H[1], V[10], 1), d(H[1], H[0], V[10], 0, null, { player_out: H[1], kind: 'caught', fielders: [{ name: V[2] }] }), d(H[2], H[0], V[10], 1, null, { player_out: H[0], kind: 'run out', fielders: [{ name: V[3] }, { name: V[5] }] }), d(H[3], H[2], V[10], 0, { legbyes: 1 }), d(H[2], H[3], V[10], 6)] }] },
      { team: 'Visitors', target: { runs: 15, overs: 20 }, overs: [{ over: 0, deliveries: [d(V[0], V[1], H[10], 6), d(V[0], V[1], H[10], 6), d(V[0], V[1], H[10], 4)] }] }] };
  const res = Adapters.parse(JSON.stringify(json)); assert.deepEqual(res.problems, []);
  const D = Engine.derive(res.match); assert.deepEqual(D.innings.map(i => [i.runs, i.wkts, i.balls]), [[14, 2, 6], [16, 0, 3]]); assert.equal(D.headline, 'Visitors won by 10 wickets');
});
test('bad files are refused with a reason', () => {
  assert.throws(() => Adapters.parse('{oops'), /not valid JSON/); assert.throws(() => Adapters.parse('a,b\n1,2'), /Unrecognised CSV/); assert.throws(() => Adapters.parse(''), /empty/);
  const m = JSON.parse(Adapters.toJson(demo(1))); m.match.events.splice(5, 1); assert.ok(Adapters.parse(JSON.stringify(m)).problems.length > 0);
});
test('CSV cells cannot become spreadsheet formulas', () => assert.equal(Adapters.toCsv([['=1+1', '-5', 'a"b']]).trim(), `'=1+1,-5,"a""b"`));
test('120 simulated matches always obey the laws and reconcile', () => {
  for (let s = 1; s <= 120; s++) {
    const format = ['TEST', 'ODI', 'T20'][s % 3], m = { ...demo(0), meta: { ...demo(0).meta, format, overs: null }, events: [] }, api = Engine.create(m), r = Simulate.rng(s);
    const put = e => { const bad = api.apply(e); assert.equal(bad, null, `${format} seed ${s}: ${bad}`); m.events.push(e); };
    while (!api.S.result) {
      const had = api.S.innings; if (had.length >= api.S.fmt.innings) break;
      put({ t: 'innings', bat: had.length === 2 && api.followOnState().available ? had[1].bat : had.length ? had[had.length - 1].bowl : 'ENG' }); let e; while ((e = Simulate.nextEvent(api, r))) put(e);
    }
    reconciles(m); assert.ok(api.S.result);
  }
});
test('sector and line are mirrored for left-handers', () => {
  assert.equal(Geometry.SECTORS[Geometry.sector(100, 'R')], 'Point'); assert.equal(Geometry.SECTORS[Geometry.sector(260, 'L')], 'Point');
  assert.equal(Geometry.line(30, 'R'), 'Outside off'); assert.equal(Geometry.line(30, 'L'), 'Down leg');
});
test('nobody who bowled in the previous over may start the next, even as a mid-over replacement', () => {
  const g = play(); g.start(); g.ball(); g.ball(); g.put({ t: 'bowler', p: 'B10' }); for (let i = 0; i < 4; i++) g.ball();
  assert.match(g.api.check({ t: 'bowler', p: 'B11' }), /previous over/); assert.match(g.api.check({ t: 'bowler', p: 'B10' }), /previous over/); assert.equal(g.api.check({ t: 'bowler', p: 'B9' }), null);
  assert.deepEqual([g.S.cur.bowling.get('B11').balls, g.S.cur.bowling.get('B10').balls], [2, 4]);
});
test('a bowler replaced before delivering a ball does not appear in the figures', () => {
  const g = play(); g.start(); g.put({ t: 'bowler', p: 'B9' }); g.ball(); assert.equal(g.S.cur.bowling.has('B11'), false); assert.equal(g.S.cur.bowling.get('B9').balls, 1); reconciles(g.m);
});
test('rain resumes the same session; lunch ends it', () => {
  const g = play(); g.put({ t: 'session', s: 'Morning', day: 1 }); g.start(); g.ball({ r: 4, bd: 4 }); g.put({ t: 'break', k: 'Rain' }); assert.equal(g.S.onBreak, 'Rain');
  g.put({ t: 'session', s: 'Morning', day: 1 }); g.ball({ r: 1 }); assert.equal(g.S.onBreak, null); assert.deepEqual([g.S.sessions.length, g.S.sessions[0].runs, g.S.sessions[0].balls], [1, 5, 2]);
  g.put({ t: 'break', k: 'Lunch' }); g.put({ t: 'session', s: 'Afternoon', day: 1 }); g.ball({ r: 2 }); assert.deepEqual(g.S.sessions.map(x => x.runs), [5, 2]);
});
test('penalty runs keep their place through a ball CSV', () => {
  const g = play('T20'); g.start(); g.ball({ r: 1 }); g.put({ t: 'pen', to: 'AAA', runs: 5 }); g.ball({ r: 2 }); g.put({ t: 'pen', to: 'AAA', runs: 5 }); g.ball();
  const D = reconciles(g.m), back = Adapters.parse(Adapters.ballsCsv(D)); assert.deepEqual(back.problems, []); const E = Engine.derive(back.match);
  assert.deepEqual([E.innings[0].runs, E.innings[0].extras.pen, E.innings[0].balls], [13, 10, 3]);
});
test('penalties before the first ball survive a ball CSV', () => {
  const g = play('T20'); g.start(); g.put({ t: 'pen', to: 'AAA', runs: 5 }); g.ball({ r: 1 });
  const back = Adapters.parse(Adapters.ballsCsv(reconciles(g.m))); assert.deepEqual(back.problems, []); assert.equal(Engine.derive(back.match).innings[0].runs, 6);
});
