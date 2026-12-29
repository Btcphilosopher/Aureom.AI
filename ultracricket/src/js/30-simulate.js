/* ============================================================
   SIMULATE — a probabilistic delivery model.
   Used to build the demonstration data and by the "Simulate"
   buttons in score entry. Output is ordinary ball events, which
   the engine checks and scores like any other.
   ============================================================ */
const Simulate = (() => {
  /** Mulberry32: small, fast and repeatable from a seed. */
  function rng(seed) {
    let a = seed >>> 0;
    const next = () => { a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    next.normal = (m, sd) => m + sd * Math.sqrt(-2 * Math.log(1 - next())) * Math.cos(2 * Math.PI * next());
    next.weighted = pairs => { let r = next() * pairs.reduce((s, p) => s + p[1], 0); for (const [v, w] of pairs) if ((r -= w) < 0) return v; return pairs[pairs.length - 1][0]; };
    return next;
  }
  const BASE = {
    TEST: { w: 0.0178, 1: 0.158, 2: 0.036, 3: 0.008, 4: 0.064, 6: 0.0045, wd: 0.006, nb: 0.005, b: 0.005, lb: 0.011 },
    ODI: { w: 0.0245, 1: 0.335, 2: 0.056, 3: 0.006, 4: 0.082, 6: 0.02, wd: 0.022, nb: 0.003, b: 0.003, lb: 0.012 },
    T20: { w: 0.044, 1: 0.375, 2: 0.07, 3: 0.004, 4: 0.118, 6: 0.057, wd: 0.034, nb: 0.004, b: 0.003, lb: 0.012 },
  };
  const rating = (p, k, d) => (p.skill && p.skill[k]) ?? d;

  function delivery(S, r) {
    const { match, cur: inn } = S, p = pid => match.players[pid];
    const striker = p(S.ends.s), bowler = p(S.bowler), fmtKey = match.meta.format, base = BASE[fmtKey];
    const batQ = rating(striker, 'bat', 0.5), bowlQ = rating(bowler, 'bowl', 0.45), kind = Engine.kindOf(bowler);
    const faced = inn.batting.get(S.ends.s).balls, over = inn.overs.length;
    let wM = Math.exp((0.62 - batQ) * 2.1) * Math.exp((bowlQ - 0.6) * 1.3) * (faced < 15 ? 1.3 : faced > 70 ? 0.85 : 1);
    let sM = Math.exp((batQ - 0.6) * 0.5) * Math.exp((0.6 - bowlQ) * 0.7) * rating(striker, 'tempo', 1);
    if (fmtKey === 'TEST') { if (over < 12) { wM *= 1.12; sM *= 0.9; } if (inn.no >= 3 && kind === 'spin') wM *= 1.25; }
    else {
      const limit = inn.oversLimit, phase = over / limit;
      if (phase > 0.8) { sM *= 1.35; wM *= 1.55; } else if (phase < 0.25) { sM *= 1.05; }
      if (inn.target !== null) { const rr = Calc.requiredRate(inn.target - inn.runs, limit * 6 - inn.balls) || 6, par = fmtKey === 'T20' ? 8 : 5.4; const push = clamp(rr / par, 0.8, 1.7); sM *= push ** 0.7; wM *= push ** 0.8; }
    }
    const P = [['w', base.w * wM * (S.freeHit ? 0 : 1)], [1, base[1] * (0.6 + 0.4 * sM)], [2, base[2] * sM], [3, base[3] * sM], [4, base[4] * sM], [6, base[6] * sM * (kind === 'spin' ? 1.5 : 1)],
      ['wd', base.wd], ['nb', base.nb], ['b', base.b], ['lb', base.lb]];
    P.push([0, Math.max(0.05, 1 - P.reduce((s, x) => s + x[1], 0))]);
    const res = r.weighted(P), ev = { t: 'ball', r: 0 };

    // Where it pitched and how fast
    const slower = fmtKey !== 'TEST' && r() < 0.18;
    ev.le = kind === 'pace' ? clamp(r.normal(res === 4 ? 6.6 : 7.4, 2), 0.6, 14) : clamp(r.normal(4.7, 1.05), 0.8, 9.5);
    let offLine = kind === 'pace' ? r.normal(19, 15) : r.normal(12, 13);
    if (res === 'wd') offLine = r() < 0.55 ? 75 + r() * 25 : -50 - r() * 30;
    if (res === 'lb') offLine = r.normal(-6, 8);
    const hand = striker.bat === 'LHB' ? 'L' : 'R', toAbs = x => Math.round(hand === 'L' ? -x : x);
    ev.sp = Math.round(clamp(r.normal(rating(bowler, 'speed', kind === 'pace' ? 132 : 84), kind === 'pace' ? 3.2 : 3.6) - (slower ? (kind === 'pace' ? 22 : 8) : 0), 60, 154));

    const shot = (zone, lo, hi) => { ev.an = Math.round(hand === 'L' ? (360 - zone + 360) % 360 : (zone + 360) % 360); ev.di = Math.round(lo + r() * (hi - lo)); };
    const zoneFor = () => {
      const short = ev.le > (kind === 'pace' ? 8.8 : 6.2), leg = offLine < -4 || r() < 0.34;
      if (short) return leg ? r.normal(275, 22) : r.normal(100, 18);
      if (leg) return r() < 0.32 ? r.normal(222, 13) : r.normal(302, 24);
      return r() < 0.2 ? r.normal(146, 13) : r.normal(52, 25);
    };
    switch (res) {
      case 'w': wicket(S, ev, r, { kind, inn, striker, hand, offLine }); if (ev.w && ['bowled', 'lbw'].includes(ev.w.k)) offLine = r.normal(1, 6); break;
      case 'wd': ev.wd = r() < 0.07 ? 5 : r() < 0.08 ? 2 : 1; break;
      case 'nb': ev.nb = 1; if (r() < 0.35) { ev.r = r() < 0.5 ? 4 : 1; shot(zoneFor(), 30, 60); if (ev.r === 4) { ev.bd = 4; ev.di = 70; } } break;
      case 'b': ev.b = r() < 0.4 ? 4 : r() < 0.3 ? 2 : 1; break;
      case 'lb': ev.lb = r() < 0.18 ? 4 : 1; break;
      case 4: ev.r = 4; ev.bd = 4; shot(zoneFor(), 66, 73); break;
      case 6: ev.r = 6; ev.bd = 6; shot(r() < 0.75 ? r.normal(kind === 'spin' ? 340 : 300, 32) : r.normal(40, 20), 74, 98); break;
      case 0: {
        const x = r();
        if (x < 0.2 && offLine > 16) ev.sh = 'left';
        else if (x < 0.3) ev.sh = 'beaten';
        else shot(zoneFor(), 4, 26);
        if (Math.abs(offLine) < 11 && r() < 0.045) { ev.sh = 'appeal'; delete ev.an; delete ev.di; const left = S.fmt.reviews - inn.reviews.bowl; if (left > 0 && r() < 0.4) ev.rv = { by: inn.bowl, type: 'lbw', orig: 'Not out', res: r() < 0.45 ? "umpire's call" : 'upheld' }; }
        break;
      }
      default: ev.r = res; shot(zoneFor(), res === 1 ? 18 : 42, res === 1 ? 56 : 64);
    }
    if (!ev.w && ev.di > 6 && r() < 0.004) ev.drop = r.weighted(fielders(S, r));
    ev.ln = toAbs(offLine); ev.le = Math.round(ev.le * 10) / 10;
    return ev;
  }
  const fielders = S => S.match.teams[S.cur.bowl].players.filter(p => p !== S.match.teams[S.cur.bowl].keeper && p !== S.bowler).map(p => [p, rating(S.match.players[p], 'field', 1)]);

  function wicket(S, ev, r, { kind, inn, hand }) {
    const keeper = S.match.teams[inn.bowl].keeper, out = S.ends.s;
    const k = r.weighted([['keeper', 0.21], ['caught', 0.39], ['bowled', 0.18], ['lbw', 0.155], ['run out', 0.03], ['c&b', 0.02], ['stumped', kind === 'spin' ? 0.07 : 0]]);
    const angle = z => { ev.an = Math.round(((hand === 'L' ? 360 - z : z) + 360) % 360); };
    if (k === 'keeper') { ev.w = { k: 'caught', out, f: keeper }; angle(r.normal(178, 5)); ev.di = 12; }
    else if (k === 'caught') { ev.w = { k, out, f: r.weighted(fielders(S)) }; const slip = r() < 0.45; angle(slip ? r.normal(158, 8) : r.normal(r() < 0.6 ? 290 : 60, 30)); ev.di = Math.round(slip ? 14 : 30 + r() * 34); }
    else if (k === 'c&b') { ev.w = { k: 'caught', out, f: S.bowler }; angle(0); ev.di = 18; }
    else if (k === 'stumped') ev.w = { k, out, f: keeper };
    else if (k === 'run out') { const who = r() < 0.5 ? S.ends.s : S.ends.n; ev.w = { k, out: who, f: r.weighted(fielders(S)) }; ev.r = r() < 0.3 ? 1 : 0; angle(r.normal(290, 40)); ev.di = 34; }
    else ev.w = { k, out };
    if (k === 'lbw' && r() < 0.42 && S.fmt.reviews - inn.reviews.bat > 0) ev.rv = { by: inn.bat, type: 'lbw', orig: 'Out', res: r() < 0.4 ? "umpire's call" : 'upheld' };
    else if (k === 'lbw' && r() < 0.18) ev.rv = { by: inn.bowl, type: 'lbw', orig: 'Not out', res: 'overturned' };
  }

  /** Chooses the next bowler from legal options, by role, spell and rest. */
  function nextBowler(api, r) {
    const S = api.S, inn = S.cur, over = inn.overs.length, test = S.match.meta.format === 'TEST', limit = inn.oversLimit;
    const options = api.eligibleBowlers().filter(b => b.ok && rating(S.match.players[b.pid], 'bowl', 0) > 0);
    const weights = options.map(({ pid }) => {
      const p = S.match.players[pid], b = inn.bowling.get(pid), kind = Engine.kindOf(p), q = rating(p, 'bowl', 0.3);
      const bowled = new Set((b ? b.overs : []).map(o => o.no)); let spell = 0;
      for (let o = over - 2; bowled.has(o); o -= 2) spell++;
      let w = Math.exp(q * 4);
      const since = over - (inn.newBallAt / 6);
      if (since < 10) w *= rating(p, 'newBall', 0) ? 14 : 0.12;
      if (spell > 0) w *= test ? (kind === 'spin' ? 9 : spell < 5 ? 14 : spell < 7 ? 3 : 0.15) : 1.8;
      else if (b && test) { const last = Math.max(...bowled); if (over - last < 10 && kind === 'pace') w *= 0.12; }
      if (kind === 'spin') w *= test ? (since < 14 ? 0.05 : inn.no >= 3 ? 1.6 : 1) : over / limit < 0.3 || over / limit > 0.8 ? 0.25 : 2.2;
      if (!test && rating(p, 'newBall', 0) && over / limit > 0.3 && over / limit < 0.75) w *= 0.25;
      return [pid, w];
    });
    return weights.length ? r.weighted(weights) : null;
  }

  /** Fills any vacancy and returns the next event needed to keep playing. */
  function nextEvent(api, r) {
    const S = api.S;
    if (!S.cur || S.cur.closed || S.result) return null;
    if (!S.ends.s || !S.ends.n) { const p = api.eligible().find(pid => !S.cur.batting.has(pid)) || api.eligible()[0]; return p ? { t: 'bat', p } : null; }
    if (!S.bowler) { const p = nextBowler(api, r); return p ? { t: 'bowler', p } : null; }
    return delivery(S, r);
  }
  return { rng, delivery, nextBowler, nextEvent };
})();
