/* ============================================================
   STORE — the central match state. Views read Store.D and never
   keep figures of their own; all changes pass through commit().
   ============================================================ */
const Store = (() => {
  const KEY = 'ultracricket.v1';
  const matches = new Map(), listeners = new Set();
  let active = null, D = null, saveTimer = 0, storage = { ok: true, message: 'Saved in this browser', at: null };
  const settings = { url: '', header: 'Authorization', every: 0 };

  function hydrate(m) {
    const full = Codec.decode(m.log), start = m.start ?? full.length;
    return { ...m, log: undefined, teams: DEMO_DATA.teams, players: DEMO_DATA.players, full, start, events: full.slice(0, start), cursor: start, branched: false, audit: [] };
  }
  const demos = () => DEMO_DATA.matches.map(hydrate);

  function load() {
    for (const m of demos()) matches.set(m.id, m);
    let saved = null;
    try { saved = JSON.parse(localStorage.getItem(KEY) || 'null'); } catch { storage = { ok: false, message: 'Saved data could not be read, so the demonstration was loaded.' }; }
    if (saved && saved.v === 1) {
      Object.assign(settings, saved.settings || {});
      for (const s of saved.matches || []) {
        const demo = matches.get(s.id);
        try {
          if (demo && !s.branched) { demo.cursor = clamp(s.cursor, 1, demo.full.length); demo.events = demo.full.slice(0, demo.cursor); demo.audit = s.audit || []; }
          else {
            const m = demo ? { ...demo, ...s, full: demo.full } : s;
            if (Engine.derive(m).warnings.length) throw new Error('failed validation');
            matches.set(s.id, m);
          }
        } catch { storage = { ok: true, message: 'One saved match failed validation and was not restored.' }; }
      }
      if (matches.has(saved.active)) active = saved.active;
    }
    active = active || DEMO_DATA.matches[0].id;
    refresh();
  }
  function snapshot() {
    const out = [];
    for (const m of matches.values()) {
      if (m.source === 'demo' && !m.branched) { if (m.cursor !== m.start || m.audit.length) out.push({ id: m.id, cursor: m.cursor, audit: m.audit }); }
      else { const { full, checkpoints, log, ...rest } = m; if (m.source === 'demo') { delete rest.teams; delete rest.players; } out.push(rest); }
    }
    return { v: 1, active, settings, matches: out };
  }
  function save() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => {
      try { localStorage.setItem(KEY, JSON.stringify(snapshot())); storage = { ok: true, message: 'Saved in this browser', at: Date.now() }; }
      catch (e) { storage = { ok: false, message: e.name === 'QuotaExceededError' ? 'Browser storage is full. Export matches you want to keep.' : 'This browser is not allowing data to be saved. Export to keep your work.' }; }
      listeners.forEach(f => f('saved'));
    }, 250);
  }
  const match = () => matches.get(active);
  function refresh() { D = Engine.derive(match()); }
  function changed(reason = 'match') { save(); listeners.forEach(f => f(reason)); }
  function log(action, detail) { const a = match().audit; a.push({ ts: Date.now(), action, detail }); if (a.length > 600) a.splice(0, a.length - 600); }

  /**
   * Applies a group of events as one action. All succeed or none do.
   * `source` is a list, or a function that returns the next event (or null).
   */
  function commit(source, action, detail) {
    const m = match(), g = uid('g'), events = [], queue = typeof source === 'function' ? null : [...source];
    for (;;) {
      const ev = queue ? queue.shift() : source(D.api, events); if (!ev) break;
      const bad = D.api.apply(ev);
      if (bad) { refresh(); return { ok: false, message: bad }; }
      events.push(ev);
    }
    if (!events.length) return { ok: false, message: 'There was nothing to add.' };
    m.events = m.events.concat(events.map(ev => ({ ...ev, g })));
    if (m.source === 'demo') m.branched = true;
    D = D.api.finish();
    const text = typeof detail === 'function' ? detail(D) : detail;
    log(action, text || '');
    changed();
    return { ok: true, message: text };
  }
  function rewind(to, action, detail) {
    const m = match(); m.events = m.events.slice(0, to); if (m.source === 'demo') m.branched = true;
    refresh(); log(action, detail); changed();
  }
  /** Removes the most recent delivery and anything recorded after it. */
  function undoDelivery() {
    const ev = match().events, i = ev.findLastIndex(e => e.t === 'ball');
    if (i < 0) return { ok: false, message: 'There is no delivery to undo.' };
    const last = D.allBalls[D.allBalls.length - 1], text = `${D.team(D.innings[last.inn - 1].bat).code} ${last.label}, ${Commentary.outcome(last).toLowerCase()} — ${D.player(last.bowler).short} to ${D.player(last.striker).short}`;
    rewind(i, 'Undo delivery', text);
    return { ok: true, message: `Removed ${text}` };
  }
  function undoAction() {
    const ev = match().events; if (!ev.length) return { ok: false, message: 'There is nothing to undo.' };
    const last = ev[ev.length - 1]; let i = ev.length - 1; if (last.g) while (i > 0 && ev[i - 1].g === last.g) i--;
    if (last.t === 'ball' || ev.slice(i).some(e => e.t === 'ball')) return undoDelivery();
    rewind(i, 'Undo action', last.t); return { ok: true, message: 'Last action removed' };
  }

  /* Demonstration replay: moves a cursor through recorded events. */
  function seek(n, quiet) {
    const m = match(); if (m.source !== 'demo') return;
    m.branched = false; m.cursor = clamp(n, 1, m.full.length); m.events = m.full.slice(0, m.cursor); refresh();
    if (!quiet) log('Demonstration position', D.headline); changed('replay');
  }
  function step() {
    const m = match(); if (m.source !== 'demo' || m.branched || m.cursor >= m.full.length) return false;
    let n = m.cursor; do n++; while (n < m.full.length && m.full[n - 1].t !== 'ball');
    while (n < m.full.length && m.full[n].t !== 'ball' && m.full[n].t !== 'bowler') n++;
    for (const ev of m.full.slice(m.cursor, n)) D.api.apply(ev);
    m.cursor = n; m.events = m.full.slice(0, n); D = D.api.finish(); changed('replay');
    return n < m.full.length;
  }

  /* Derivations of other matches are cached by event count. */
  const cache = new Map();
  function derived(id) {
    if (id === active) return D;
    const m = matches.get(id), hit = cache.get(id);
    if (hit && hit.n === m.events && hit.D) return hit.D;
    const d = Engine.derive(m); cache.set(id, { n: m.events, D: d }); return d;
  }
  const seriesKey = m => m.meta.series ? `${m.meta.series}|${m.meta.format}` : m.id;

  return {
    load, commit, undoDelivery, undoAction, seek, step, derived, settings, seriesKey,
    get D() { return D; }, get match() { return match(); }, get storage() { return storage; },
    list: () => [...matches.values()], all: () => [...matches.keys()].map(derived),
    select(id) { if (matches.has(id)) { active = id; refresh(); changed('select'); } },
    add(m, action = 'Match added') { matches.set(m.id, { audit: [], ...m }); active = m.id; refresh(); log(action, m.meta.competition); changed('select'); },
    /** Swaps in newer data for a feed match, wherever the user is. */
    replace(id, m) { const old = matches.get(id); if (!old) return; matches.set(id, { ...m, id, audit: old.audit, source: 'provider' }); if (id === active) { refresh(); log('Feed refreshed', D.headline); } changed('match'); },
    remove(id) { const m = matches.get(id); if (!m || m.source === 'demo') return; matches.delete(id); if (active === id) active = DEMO_DATA.matches[0].id; refresh(); changed('select'); },
    reset(id = active) { const d = DEMO_DATA.matches.find(m => m.id === id); if (d) { matches.set(id, hydrate(d)); refresh(); log('Demonstration restored', D.headline); changed('select'); } },
    wipe() { try { localStorage.removeItem(KEY); } catch { /* nothing stored */ } matches.clear(); for (const m of demos()) matches.set(m.id, m); active = DEMO_DATA.matches[0].id; refresh(); changed('select'); },
    onChange(f) { listeners.add(f); }, saveSettings: save,
  };
})();

/* ============================================================
   CAREERS — player records from the career log plus every loaded
   match of the chosen format.
   ============================================================ */
const Careers = (() => {
  const parse = s => s ? s.split(' ').map(x => x.split(',').map(Number)) : [];
  const logs = {};
  function log(pid) {
    if (logs[pid]) return logs[pid];
    const c = DEMO_DATA.careers[pid]; if (!c) return null;
    const bat = parse(c.bat).map(([y, o, h, r, b, f4, f6, no, pr, pb, po]) => ({ year: 2000 + y, opp: DEMO_DATA.opponents[o], home: !!h, runs: r, balls: b, f4, f6, out: !no, paceRuns: pr, paceBalls: pb, paceOut: no ? 0 : po, spinRuns: r - pr, spinBalls: b - pb, spinOut: no ? 0 : 1 - po }));
    const bowl = parse(c.bowl).map(([y, o, h, inns, balls, m, r, w, dots, fours]) => ({ year: 2000 + y, opp: DEMO_DATA.opponents[o], home: !!h, inns, balls, maidens: m, runs: r, wkts: w, dots, fours }));
    return logs[pid] = { m: c.m, bat, bowl, field: c.field };
  }
  const known = pid => pid in DEMO_DATA.careers;

  function of(D0, pid, format) {
    const base = format === 'TEST' && D0.match.players[pid] === DEMO_DATA.players[pid] ? log(pid) : null;
    const bat = base ? [...base.bat] : [], bowl = base ? [...base.bowl] : [], field = base ? { ...base.field } : { ct: 0, st: 0, ro: 0, drop: 0 };
    let m = base ? base.m : 0; const balls = [];
    const scope = Store.all().filter(D => D.match.meta.format === format && (D.match.players[pid] === D0.match.players[pid]) && D.match.players[pid]);
    for (const D of scope) {
      const mine = D.match.meta.teams.find(t => D.match.teams[t].players.includes(pid)); if (!mine) continue; m++;
      const opp = D.team(D.match.meta.teams.find(t => t !== mine)).name, home = D.match.meta.country === D.team(mine).name, year = D.match.meta.year || null;
      for (const inn of D.innings) {
        const b = inn.batting.get(pid);
        if (b && b.status !== 'absent hurt') {
          const e = { year, opp, home, runs: b.runs, balls: b.balls, f4: b.f4, f6: b.f6, out: b.status === 'out' || b.status === 'retired out', live: true, active: b.status === 'batting', paceRuns: 0, paceBalls: 0, paceOut: 0, spinRuns: 0, spinBalls: 0, spinOut: 0, split: !inn.summaryOnly };
          for (const x of inn.ballsList) if (x.striker === pid) { e[x.kind + 'Runs'] += x.bat; if (x.faced) e[x.kind + 'Balls']++; if (x.w && x.w.out === pid) e[x.kind + 'Out']++; balls.push(x); }
          bat.push(e);
        }
        const w = inn.bowling.get(pid);
        if (w) bowl.push({ year, opp, home, inns: inn.no, balls: w.balls, maidens: w.maidens, runs: w.runs, wkts: w.wkts, dots: w.dots, fours: w.f4 === null ? null : w.f4 + w.f6, live: true });
        const f = inn.fielding.get(pid); if (f) for (const k of Object.keys(field)) field[k] += f[k];
      }
    }
    return { matches: m, bat, bowl, field, balls, hasLog: !!base };
  }
  function batting(list) {
    const runs = sum(list, x => x.runs), balls = sum(list, x => x.balls), outs = list.filter(x => x.out).length, f4 = sum(list, x => x.f4), f6 = sum(list, x => x.f6);
    const hs = list.reduce((a, x) => !a || x.runs > a.runs || (x.runs === a.runs && !x.out) ? x : a, null);
    return { inns: list.length, notOuts: list.length - outs, runs, balls, f4, f6, avg: Calc.battingAverage(runs, outs), sr: Calc.strikeRate(runs, balls), hs: hs ? hs.runs + (hs.out ? '' : '*') : '–',
      hundreds: list.filter(x => x.runs >= 100).length, fifties: list.filter(x => x.runs >= 50 && x.runs < 100).length, ducks: list.filter(x => x.runs === 0 && x.out).length, boundaryPct: Calc.percentage(f4 * 4 + f6 * 6, runs) };
  }
  const versus = (list, k) => { const l = list.filter(x => x[k + 'Balls'] > 0); const r = sum(l, x => x[k + 'Runs']), b = sum(l, x => x[k + 'Balls']), o = sum(l, x => x[k + 'Out']); return { runs: r, balls: b, outs: o, avg: Calc.battingAverage(r, o), sr: Calc.strikeRate(r, b) }; };
  function bowling(list) {
    const balls = sum(list, x => x.balls), runs = sum(list, x => x.runs), wkts = sum(list, x => x.wkts), det = list.filter(x => x.dots !== null);
    const best = list.reduce((a, x) => !a || x.wkts > a.wkts || (x.wkts === a.wkts && x.runs < a.runs) ? x : a, null);
    return { inns: list.length, balls, runs, wkts, maidens: sum(list, x => x.maidens), avg: Calc.bowlingAverage(runs, wkts), econ: Calc.economy(runs, balls), sr: Calc.bowlingStrikeRate(balls, wkts), best: best && best.wkts ? `${best.wkts}/${best.runs}` : '–', fives: list.filter(x => x.wkts >= 5).length,
      dotPct: Calc.percentage(sum(det, x => x.dots), sum(det, x => x.balls)), boundaryRate: Calc.ratio(sum(det, x => x.balls), sum(det, x => x.fours)) };
  }
  return { of, batting, bowling, versus, known };
})();
