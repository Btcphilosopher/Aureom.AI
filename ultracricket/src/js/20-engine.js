/* ============================================================
   ENGINE — the only place cricket scoring rules live.

   A match is an append-only list of events. Everything shown in
   the interface is derived by replaying those events, so the
   scoreboard, scorecard, commentary and graphs cannot disagree.

   Event types
     innings {bat, fo?}          open an innings (fo = follow-on enforced)
     bat     {p}                 batter arrives at the vacant end
     bowler  {p, m?}             bowler for the over (m = minute of day)
     ball    {r,wd,nb,b,lb,bd,w,len..}  one delivery
     swap    {}                  batters change ends
     endover {}                  umpire closes the over early
     retire  {p, k}              'retired hurt' | 'retired out'
     absent  {p}                 absent hurt
     pen     {to, runs, why}     penalty runs awarded to a team
     newball {}                  second new ball taken
     session {day, s, m?}        a session of play begins
     break   {k}                 Lunch | Tea | Stumps | Rain …
     close   {why}               declared | all out | forfeited | overs
     revise  {overs?, target?, src}  authoritative revised conditions
     card    {…}                 whole innings imported from a scorecard
     note    {text}              analyst's observation
     result  {k}                 draw | no result
   ============================================================ */
const FORMATS = {
  TEST: { label: 'Test match', innings: 4, overs: null, bowlerMax: null, reviews: 3, freeHit: false, oversPerDay: 90, newBall: 80 },
  ODI: { label: 'One Day International', innings: 2, overs: 50, bowlerMax: 10, reviews: 2, freeHit: true,
    phases: [['Powerplay 1', 0, 10], ['Powerplay 2', 10, 40], ['Powerplay 3', 40, 50]], death: 'Powerplay 3' },
  T20: { label: 'T20 International', innings: 2, overs: 20, bowlerMax: 4, reviews: 2, freeHit: true,
    phases: [['Powerplay', 0, 6], ['Middle overs', 6, 16], ['Death overs', 16, 20]], death: 'Death overs' },
};
const BOWLER_WICKETS = ['bowled', 'caught', 'lbw', 'stumped', 'hit wicket'];
const WICKET_KINDS = [...BOWLER_WICKETS, 'run out', 'obstructing the field', 'hit the ball twice', 'timed out'];
const LEGAL_ON_WIDE = ['run out', 'stumped', 'hit wicket', 'obstructing the field'];
const LEGAL_ON_NOBALL = ['run out', 'obstructing the field', 'hit the ball twice'];
const FULL_SIDE = 11;

const Engine = (() => {

  const kindOf = player => player && /spin|orthodox|break|SL[AC]|OB|LB/i.test(player.bowl || '') ? 'spin' : 'pace';

  function newBatting(pid, pos) {
    return { pid, pos, runs: 0, balls: 0, f4: 0, f6: 0, dots: 0, scoring: { 1: 0, 2: 0, 3: 0 }, status: 'batting', out: null, start: null, end: null, controlled: 0 };
  }
  function newBowling(pid) {
    return { pid, balls: 0, maidens: 0, runs: 0, wkts: 0, wd: 0, nb: 0, dots: 0, f4: 0, f6: 0, overs: [], delivered: 0 };
  }
  function newInnings(no, bat, bowl, opts) {
    return {
      no, bat, bowl, runs: 0, wkts: 0, balls: 0, extras: { b: 0, lb: 0, wd: 0, nb: 0, pen: 0, total: 0 }, batRuns: 0,
      batting: new Map(), bowling: new Map(), fielding: new Map(), order: [], absent: [], fow: [], parts: [], ballsList: [], overs: [],
      closed: false, closeReason: null, followOn: !!opts.fo, target: null, summaryOnly: false,
      oversLimit: opts.overs ?? null, newBallAt: 0, reviews: { bat: 0, bowl: 0 }, penLog: [],
    };
  }

  /** Incremental reducer. `apply` folds one event; `finish` computes positions. */
  function create(match) {
    const fmt = FORMATS[match.meta.format];
    const teams = match.meta.teams;
    const S = {
      match, fmt, teams, innings: [], cur: null, ends: { s: null, n: null }, bowler: null, lastOverBowler: null, lastOverBowlers: [], over: null,
      freeHit: false, day: 1, session: null, sessions: [], onBreak: null, feed: [], play: 0, pendingPen: {}, declared: null,
      oversLimit: match.meta.overs ?? fmt.overs, revised: null, result: null, eventCount: 0, warnings: [],
    };
    const P = pid => match.players[pid];
    const nameOf = id => match.teams[id]?.name || id;

    const feed = (kind, data) => S.feed.push({ kind, id: S.feed.length, inn: S.cur ? S.cur.no : 0, day: S.day, ...data });

    function openPartnership(inn, a, b, resumed) {
      inn.parts.push({ no: inn.parts.length + 1, wicket: inn.wkts + 1, a, b, aRuns: 0, bRuns: 0, aBalls: 0, bBalls: 0, extras: 0, runs: 0, balls: 0,
        start: S.play, end: S.play, startRuns: inn.runs, startBalls: inn.balls, f4: 0, f6: 0, unbroken: true, resumed: !!resumed });
    }
    const curPart = inn => inn.parts[inn.parts.length - 1];

    function closePartnership(inn, why) { const p = curPart(inn); if (p && p.unbroken) { p.unbroken = false; p.ended = why; p.end = S.play; } }

    function endOver(early) {
      const o = S.over, inn = S.cur;
      if (!o) return;
      o.complete = !early; o.early = !!early;
      o.maiden = o.legal === BALLS_PER_OVER && o.bowlers.length === 1 && o.charged === 0;
      if (o.maiden) inn.bowling.get(o.bowler).maidens++;
      o.score = inn.runs; o.wktsAfter = inn.wkts;
      S.ends = { s: S.ends.n, n: S.ends.s };
      S.lastOverBowler = o.bowlers[o.bowlers.length - 1]; S.lastOverBowlers = o.bowlers; S.bowler = null; S.over = null;
      feed('over', { over: o.no, bowler: o.bowler, ref: o });
      const observation = Commentary.observe(S, inn, o);
      if (observation) feed('note', { text: observation, auto: true, over: o.no });
    }

    function closeInnings(why) {
      const inn = S.cur;
      if (S.over) { const o = S.over; o.score = inn.runs; o.wktsAfter = inn.wkts; o.complete = o.legal === BALLS_PER_OVER;
        o.maiden = o.complete && o.bowlers.length === 1 && o.charged === 0; if (o.maiden) inn.bowling.get(o.bowler).maidens++; feed('over', { over: o.no, bowler: o.bowler, ref: o }); }
      inn.closed = true; inn.closeReason = why; S.over = null; S.bowler = null;
      const p = curPart(inn); if (p && p.unbroken) p.end = S.play;
      for (const b of inn.batting.values()) if (b.status === 'batting') b.status = 'not out';
      settle();
      feed('innings', { text: Commentary.inningsClose(S, inn), ref: inn });
      if (S.result) feed('result', { text: Results.text(S.result, nameOf) });
    }

    function settle() {
      if (S.result && S.result.manual) return;
      const inn = S.cur;
      S.result = Results.resolve({ format: match.meta.format, innings: S.innings, teams, target: inn && inn.target, ballsLeft: ballsLeft(inn) });
    }
    const ballsLeft = inn => inn && inn.oversLimit ? inn.oversLimit * BALLS_PER_OVER - inn.balls : null;

    /** Batters who may still come in, including a retired-hurt batter resuming. */
    function eligible() {
      const inn = S.cur; if (!inn) return [];
      return match.teams[inn.bat].players.filter(pid => {
        const b = inn.batting.get(pid);
        return !inn.absent.includes(pid) && (!b || b.status === 'retired hurt');
      });
    }
    function eligibleBowlers() {
      const inn = S.cur; if (!inn) return [];
      const max = S.fmt.bowlerMax && inn.oversLimit ? Math.ceil(inn.oversLimit / 5) : null;
      return match.teams[inn.bowl].players.map(pid => {
        const b = inn.bowling.get(pid);
        const reason = S.lastOverBowlers.includes(pid) ? 'bowled the previous over'
          : (max && b && b.balls >= max * BALLS_PER_OVER) ? `has bowled the maximum ${max} overs` : null;
        return { pid, ok: !reason, reason };
      });
    }

    function defaultRunOutEnd(ev) {
      const strikerOut = ev.w.out === S.ends.s, odd = Calc.tally(ev).crossed % 2 === 1;
      return (strikerOut !== odd) ? 'n' : 's';
    }

    /** Rule check. Returns a readable reason, or null when the event is allowed. */
    function check(ev) {
      const inn = S.cur, open = inn && !inn.closed;
      switch (ev.t) {
        case 'innings': {
          if (open) return 'Close the current innings before starting another.';
          if (S.result) return 'The match is over.';
          if (!teams.includes(ev.bat)) return 'The batting side is not part of this match.';
          if (S.innings.length >= fmt.innings) return `A ${fmt.label} has ${fmt.innings} innings.`;
          const had = S.innings.filter(i => i.bat === ev.bat).length;
          if (had >= fmt.innings / 2) return `${nameOf(ev.bat)} have already completed their innings.`;
          if (S.innings.length === 1 && S.innings[0].bat === ev.bat) return 'The other side must bat next.';
          if (S.innings.length === 2 && S.innings[1].bat === ev.bat && !followOnState().available) return 'The follow-on is not available, so the other side bats next.';
          return null;
        }
        case 'bat':
          if (!open) return 'There is no innings in progress.';
          if (S.ends.s && S.ends.n) return 'Both batters are already at the crease.';
          if (!eligible().includes(ev.p)) return `${P(ev.p)?.name || 'That player'} cannot bat now.`;
          return null;
        case 'bowler': {
          if (!open) return 'There is no innings in progress.';
          const b = eligibleBowlers().find(x => x.pid === ev.p);
          if (!b) return 'The bowler must be in the fielding side.';
          return b.ok ? null : `${P(ev.p).name} ${b.reason}.`;
        }
        case 'ball': return checkBall(ev, inn, open);
        case 'swap': return open && S.ends.s && S.ends.n ? null : 'Two batters are needed to change ends.';
        case 'endover': return S.over ? null : 'No over is in progress.';
        case 'retire': return open && (ev.p === S.ends.s || ev.p === S.ends.n) ? null : 'Only a batter at the crease can retire.';
        case 'absent': return open && eligible().includes(ev.p) && !inn.batting.get(ev.p) ? null : 'Only a batter who has not batted can be absent.';
        case 'close': return open ? null : 'There is no innings in progress.';
        case 'pen': return inn && teams.includes(ev.to) && ev.runs > 0 ? null : 'Penalty runs need an innings, a team and a positive number of runs.';
        case 'newball': return !open ? 'There is no innings in progress.' : fmt.newBall && inn.balls - inn.newBallAt >= fmt.newBall * BALLS_PER_OVER ? null : 'The new ball is not yet available.';
        case 'revise': return ev.target === undefined && ev.overs === undefined ? 'Give a revised target or overs limit.' : fmt.overs ? null : 'Only limited-overs matches can be revised.';
        default: return null;
      }
    }
    function checkBall(ev, inn, open) {
      if (S.result) return 'The match is over.';
      if (!open) return 'Start an innings before scoring.';
      if (!S.ends.s || !S.ends.n) return 'Select the incoming batter first.';
      if (!S.bowler) return 'Select a bowler for the over.';
      const t = Calc.tally(ev);
      if ([t.bat, t.wd, t.b, t.lb].some(v => !Number.isInteger(v) || v < 0 || v > 7)) return 'Runs must be a whole number from 0 to 7.';
      if (t.wd && (t.bat || t.nb || t.b || t.lb)) return 'Everything run on a wide is scored as wides.';
      if (t.b && t.lb) return 'A delivery cannot be both byes and leg byes.';
      if (t.bat && (t.b || t.lb)) return 'Runs off the bat cannot also be byes or leg byes.';
      if (ev.w) {
        const k = ev.w.k;
        if (!WICKET_KINDS.includes(k)) return `Unknown dismissal "${k}".`;
        if (ev.w.out !== S.ends.s && ev.w.out !== S.ends.n) return 'The dismissed player must be at the crease.';
        if (!['run out', 'obstructing the field', 'timed out'].includes(k) && ev.w.out !== S.ends.s) return `Only the striker can be out ${k}.`;
        if (t.wd && !LEGAL_ON_WIDE.includes(k)) return `A batter cannot be out ${k} off a wide.`;
        if (t.nb && !LEGAL_ON_NOBALL.includes(k)) return `A batter cannot be out ${k} off a no-ball.`;
        if (S.freeHit && !LEGAL_ON_NOBALL.includes(k)) return `A batter cannot be out ${k} on a free hit.`;
        if (BOWLER_WICKETS.includes(k) && (t.bat || t.b || t.lb)) return `No runs can be scored when a batter is out ${k}.`;
      }
      return null;
    }

    function followOnState() {
      const days = match.meta.days || 5, threshold = Calc.followOnThreshold(days);
      if (match.meta.format !== 'TEST' || S.innings.length < 2) return { applies: match.meta.format === 'TEST', threshold, available: false };
      const [a, b] = S.innings, deficit = a.runs - b.runs;
      return { applies: true, threshold, deficit, available: b.closed && deficit >= threshold && S.innings.length === 2,
        toAvoid: Math.max(0, a.runs - threshold + 1 - b.runs), decided: b.closed, enforced: !!(S.innings[2] && S.innings[2].followOn) };
    }

    function ensureSession() {
      if (S.session) return S.session;
      S.session = { key: S.sessions.length, day: S.day, name: match.meta.format === 'TEST' ? 'Morning' : 'Innings play', runs: 0, wkts: 0, balls: 0, per: [], boundaries: 0, dots: 0 };
      S.sessions.push(S.session);
      return S.session;
    }

    const handlers = {
      innings(ev) {
        const bowl = teams.find(t => t !== ev.bat);
        const inn = newInnings(S.innings.length + 1, ev.bat, bowl, { fo: ev.fo ?? (S.innings.length === 2 && S.innings[1].bat === ev.bat), overs: S.oversLimit });
        if (S.innings.length === fmt.innings - 1) {
          inn.target = S.revised?.target ?? (fmt.overs ? S.innings[0].runs + 1 : -Calc.lead(S.innings, ev.bat) + 1);
        }
        S.innings.push(inn); S.cur = inn; S.ends = { s: null, n: null }; S.bowler = null; S.lastOverBowler = null; S.lastOverBowlers = []; S.over = null; S.freeHit = false;
        if (S.pendingPen[ev.bat]) { inn.extras.pen += S.pendingPen[ev.bat]; retotal(inn); S.pendingPen[ev.bat] = 0; }
        feed('innings', { text: Commentary.inningsOpen(S, inn), ref: inn });
      },
      bat(ev) {
        const inn = S.cur, end = S.ends.s === null ? 's' : 'n';
        let b = inn.batting.get(ev.p);
        if (b) b.status = 'batting';
        else { inn.order.push(ev.p); b = newBatting(ev.p, inn.order.length); b.start = S.play; inn.batting.set(ev.p, b); }
        S.ends[end] = ev.p;
        if (S.ends.s && S.ends.n) openPartnership(inn, ...[S.ends.s, S.ends.n].sort((x, y) => inn.batting.get(x).pos - inn.batting.get(y).pos), inn.fow.length !== inn.parts.filter(p => p.ended === 'wicket').length);
      },
      bowler(ev) {
        const inn = S.cur, before = S.bowler && inn.bowling.get(S.bowler);
        if (before && S.bowler !== ev.p && !before.delivered) inn.bowling.delete(S.bowler);   // replaced before bowling a ball
        if (!inn.bowling.has(ev.p)) inn.bowling.set(ev.p, newBowling(ev.p));
        S.bowler = ev.p;
        if (S.over) { if (!S.over.bowlers.includes(ev.p)) S.over.bowlers.push(ev.p); }
        else S.pendingStart = ev.m ?? null;
      },
      ball(ev) { applyBall(ev); },
      swap() { S.ends = { s: S.ends.n, n: S.ends.s }; },
      endover() { endOver(true); },
      retire(ev) {
        const inn = S.cur, b = inn.batting.get(ev.p), end = S.ends.s === ev.p ? 's' : 'n';
        b.status = ev.k; b.end = S.play;
        closePartnership(inn, ev.k);
        if (ev.k === 'retired out') { b.out = { k: 'retired out' }; recordFall(inn, ev.p, null); }
        S.ends[end] = null;
        feed('note', { text: `${P(ev.p).name} has ${ev.k === 'retired out' ? 'retired out' : 'retired hurt'} on ${b.runs}.`, auto: true });
        if (inn.wkts >= 10 || (!eligible().length)) closeInnings('all out');
      },
      absent(ev) { S.cur.absent.push(ev.p); if ((!S.ends.s || !S.ends.n) && S.cur.order.length >= 2 && !eligible().length) closeInnings('all out'); },
      pen(ev) {
        const inn = ev.to === S.cur.bat && !S.cur.closed ? S.cur : [...S.innings].reverse().find(i => i.bat === ev.to && i.closed) || null;
        if (inn) {
          inn.extras.pen += ev.runs; retotal(inn);
          if (inn === S.cur) inn.penLog.push({ after: Math.max(0, inn.ballsList.length - 1), runs: ev.runs });
          if (S.cur !== inn && S.cur.target !== null && !S.revised) S.cur.target += ev.runs;
        } else S.pendingPen[ev.to] = (S.pendingPen[ev.to] || 0) + ev.runs;
        feed('note', { text: `${Fmt.plural(ev.runs, 'penalty run')} awarded to ${nameOf(ev.to)}${ev.why ? ` — ${ev.why}` : ''}.`, auto: true });
        if (S.cur.target !== null && S.cur.runs >= S.cur.target && !S.cur.closed) closeInnings('target reached');
      },
      newball() { S.cur.newBallAt = S.cur.balls; feed('note', { text: `${nameOf(S.cur.bowl)} take the second new ball after ${Calc.oversShort(S.cur.balls)} overs.`, auto: true }); },
      session(ev) {
        S.onBreak = null;
        if (S.session && S.session.name === ev.s && S.session.day === (ev.day ?? S.day)) return;      // play resumes after rain
        S.day = ev.day ?? S.day;
        S.session = { key: S.sessions.length, day: S.day, name: ev.s, runs: 0, wkts: 0, balls: 0, per: [], boundaries: 0, dots: 0, start: ev.m ?? null };
        S.sessions.push(S.session);
        if (ev.m !== undefined) S.clock = ev.m;
      },
      break(ev) {
        S.onBreak = ev.k;
        if (S.session && S.session.balls) feed('session', { text: Commentary.session(S, S.session, ev.k), ref: S.session, title: `${ev.k}${match.meta.format === 'TEST' ? `, day ${S.day}` : ''}` });
        if (['Lunch', 'Tea', 'Stumps'].includes(ev.k)) S.session = null;
      },
      close(ev) { if (ev.why === 'declared') S.cur.declared = true; closeInnings(ev.why); },
      revise(ev) {
        S.revised = { ...(S.revised || {}), ...ev };
        if (ev.overs !== undefined) { S.oversLimit = ev.overs; if (S.cur && !S.cur.closed) S.cur.oversLimit = ev.overs; }
        if (ev.target !== undefined && S.cur && S.cur.no === 2 && !S.cur.closed) S.cur.target = ev.target;
        feed('note', { text: `Conditions revised${ev.target !== undefined ? `: target ${ev.target}` : ''}${ev.overs !== undefined ? ` (${ev.overs} overs)` : ''}. Source: ${ev.src || 'not stated'}.`, auto: true });
        if (S.cur && !S.cur.closed) checkClosure(S.cur);
      },
      card(ev) { importCard(ev); },
      note(ev) { feed('note', { text: ev.text, over: S.over ? S.over.no : null }); },
      result(ev) { S.result = ev.k === 'draw' ? { draw: true, manual: true } : { none: true, manual: true }; feed('result', { text: Results.text(S.result, nameOf) }); },
    };

    function retotal(inn) {
      const e = inn.extras; e.total = e.b + e.lb + e.wd + e.nb + e.pen;
      inn.runs = Calc.inningsTotal(inn.batRuns, e);
    }
    function recordFall(inn, pid, ball) {
      inn.wkts++;
      const p = curPart(inn);
      inn.fow.push({ w: inn.wkts, runs: inn.runs, pid, over: ball ? ball.label : Calc.overs(inn.balls), balls: inn.balls, part: p ? p.runs : 0, ball });
    }

    function applyBall(ev) {
      const inn = S.cur, t = Calc.tally(ev), sess = ensureSession();
      S.onBreak = null;
      if (!S.over) {
        S.over = { no: inn.overs.length, bowler: S.bowler, bowlers: [S.bowler], balls: [], legal: 0, runs: 0, charged: 0, wkts: 0, inn: inn.no,
          day: S.day, sess: sess.key, start: S.pendingStart ?? null, startScore: inn.runs, startWkts: inn.wkts, complete: false, maiden: false };
        // Playing time: use recorded start times, capped so intervals never count.
        const prev = inn.overs[inn.overs.length - 1];
        if (prev) S.play = prev.play + ((S.over.start !== null && prev.start !== null && prev.day === S.day) ? clamp(S.over.start - prev.start, 2, 9) : 4.2);
        else if (inn.overs.length === 0 && S.innings.length > 1) S.play += 10;
        S.over.play = S.play;
        inn.overs.push(S.over);
      }
      const o = S.over, striker = S.ends.s, nonStriker = S.ends.n;
      const ball = {
        id: `${inn.no}-${inn.ballsList.length}`, i: inn.ballsList.length, inn: inn.no, over: o.no, label: `${o.no}.${o.legal + 1}`,
        striker, nonStriker, bowler: S.bowler, ev, ...t, runs: t.total, w: ev.w || null, day: S.day, sess: sess.key,
        kind: kindOf(P(S.bowler)), hand: P(striker)?.bat === 'LHB' ? 'L' : 'R', freeHit: S.freeHit,
        play: o.play + Math.min(o.balls.length, 7) * 0.62, clock: o.start !== null ? o.start + Math.min(o.balls.length, 7) * 0.62 : null,
        four: ev.bd === 4 && t.bat >= 4, six: ev.bd === 6 && t.bat === 6,
      };
      S.play = Math.max(S.play, ball.play);
      const bat = inn.batting.get(striker), bowl = inn.bowling.get(S.bowler), part = curPart(inn);

      // Batter
      inn.batRuns += t.bat; bat.runs += t.bat;
      if (t.faced) { bat.balls++; if (!t.bat) bat.dots++; }
      if (ball.four) bat.f4++; else if (ball.six) bat.f6++; else if (bat.scoring[t.bat] !== undefined) bat.scoring[t.bat]++;
      // Extras and total
      inn.extras.b += t.b; inn.extras.lb += t.lb; inn.extras.wd += t.wd; inn.extras.nb += t.nb; retotal(inn);
      // Bowler
      bowl.delivered++; bowl.runs += t.charged; bowl.wd += t.wd; bowl.nb += t.nb;
      if (t.legal) { bowl.balls++; inn.balls++; o.legal++; if (!t.charged) bowl.dots++; }
      if (ball.four) bowl.f4++; if (ball.six) bowl.f6++;
      if (bowl.overs[bowl.overs.length - 1] !== o) bowl.overs.push(o);
      // Over, partnership, session
      o.runs += t.total; o.charged += t.charged; o.balls.push(ball);
      part.runs += t.total; part.extras += t.extras; part.end = ball.play + 0.62;
      if (t.faced) part.balls++;
      if (part.a === striker) { part.aRuns += t.bat; if (t.faced) part.aBalls++; } else { part.bRuns += t.bat; if (t.faced) part.bBalls++; }
      if (ball.four) part.f4++; if (ball.six) part.f6++;
      sess.runs += t.total; if (t.legal) sess.balls++; if (t.legal && !t.total) sess.dots++; if (ball.four || ball.six) sess.boundaries++;
      let per = sess.per.find(x => x.inn === inn.no);
      if (!per) sess.per.push(per = { inn: inn.no, bat: inn.bat, runs: 0, wkts: 0, balls: 0 });
      per.runs += t.total; if (t.legal) per.balls++;

      ball.scoreAfter = inn.runs; ball.batterAfter = { runs: bat.runs, balls: bat.balls }; ball.bowlerAfter = { balls: bowl.balls, runs: bowl.runs };
      ball.lead = Calc.lead(S.innings, inn.bat);
      inn.ballsList.push(ball);
      const field = pid => { if (!pid) return {}; if (!inn.fielding.has(pid)) inn.fielding.set(pid, { ct: 0, st: 0, ro: 0, drop: 0 }); return inn.fielding.get(pid); };
      if (ev.drop) field(ev.drop).drop++;
      if (ev.rv && ev.rv.res === 'upheld') inn.reviews[ev.rv.by === inn.bat ? 'bat' : 'bowl']++;

      // Strike
      if (t.crossed % 2) S.ends = { s: S.ends.n, n: S.ends.s };

      // Wicket
      if (ev.w) {
        const { k, out, f, f2 } = ev.w, victim = inn.batting.get(out);
        const survivor = out === striker ? nonStriker : striker;
        if (!['run out', 'obstructing the field'].includes(k)) S.ends = { s: null, n: survivor };
        else {
          const end = ev.w.end || (() => { S.ends = { s: striker, n: nonStriker }; return defaultRunOutEnd(ev); })();
          S.ends = end === 's' ? { s: null, n: survivor } : { s: survivor, n: null };
        }
        const credited = BOWLER_WICKETS.includes(k);
        victim.status = 'out'; victim.out = { k, bowler: credited ? S.bowler : null, f: f || null, f2: f2 || null, ball }; victim.end = ball.play;
        if (credited) bowl.wkts++;
        if (k === 'caught') field(f || S.bowler).ct++;
        if (k === 'stumped') field(f).st++;
        if (k === 'run out') { field(f).ro++; if (f2) field(f2).ro++; }
        o.wkts++; sess.wkts++; per.wkts++;
        recordFall(inn, out, ball); closePartnership(inn, 'wicket');
        ball.bowlerAfter.wkts = bowl.wkts;
      }
      ball.wktsAfter = inn.wkts; ball.bowlerAfter.wkts = bowl.wkts;
      feed('ball', { ball });
      if (ev.w) feed('wicket', { ball, text: Commentary.wicket(S, inn, ball) });
      if (ev.rv) feed('review', { ball, text: Commentary.review(S, inn, ball) });
      milestones(inn, ball, bat, bowl, part);

      if (fmt.freeHit) S.freeHit = t.nb > 0 || (S.freeHit && !t.legal);
      if (S.over && o.legal >= BALLS_PER_OVER) { if (!checkClosure(inn, true)) endOver(false); }
      checkClosure(inn);
    }

    function milestones(inn, ball, bat, bowl, part) {
      const crossed = (now, gain, step) => gain > 0 && Math.floor(now / step) > Math.floor((now - gain) / step);
      const add = (text, tag) => feed('milestone', { ball, text, tag });
      const b = P(ball.striker);
      if (crossed(bat.runs, ball.bat, 50)) add(Commentary.batterMilestone(b, bat), 'bat');
      if (ball.w && [5, 10].includes(bowl.wkts) && BOWLER_WICKETS.includes(ball.w.k)) add(`${P(ball.bowler).name} has ${bowl.wkts === 5 ? 'five' : 'ten'} wickets in the innings: ${bowl.wkts} for ${bowl.runs}.`, 'bowl');
      if (!ball.w && crossed(part.runs, ball.total, 50)) add(`${Math.floor(part.runs / 50) * 50} partnership between ${P(part.a).short} and ${P(part.b).short} off ${part.balls} balls.`, 'part');
      if (crossed(inn.runs, ball.total, 100)) add(`${nameOf(inn.bat)} reach ${Math.floor(inn.runs / 100) * 100} in ${Calc.overs(inn.balls)} overs.`, 'team');
      if (ball.w && BOWLER_WICKETS.includes(ball.w.k)) {
        const mine = inn.ballsList.filter(x => x.bowler === ball.bowler).slice(-3);
        if (mine.length === 3 && mine.every(x => x.w && BOWLER_WICKETS.includes(x.w.k))) add(`Hat-trick for ${P(ball.bowler).name}.`, 'bowl');
      }
    }

    /** Closes the innings when the laws require it. `peek` only reports. */
    function checkClosure(inn, peek) {
      if (inn.closed) return true;
      const why = inn.target !== null && inn.runs >= inn.target ? 'target reached'
        : inn.wkts >= 10 || ((!S.ends.s || !S.ends.n) && inn.order.length >= 2 && !eligible().length) ? 'all out'
        : inn.oversLimit && inn.balls >= inn.oversLimit * BALLS_PER_OVER ? 'overs complete' : null;
      if (why && !peek) closeInnings(why);
      return !!why;
    }

    function importCard(ev) {
      const bowlSide = teams.find(t => t !== ev.bat);
      const inn = newInnings(S.innings.length + 1, ev.bat, bowlSide, { fo: ev.fo, overs: S.oversLimit });
      inn.summaryOnly = true;
      ev.batting.forEach((r, i) => {
        const b = newBatting(r.p, i + 1);
        Object.assign(b, { runs: r.r, balls: r.b, f4: r.f4 || 0, f6: r.f6 || 0, status: r.k === 'not out' ? 'not out' : ['retired hurt', 'absent hurt'].includes(r.k) ? r.k : 'out' });
        if (b.status === 'absent hurt') { inn.absent.push(r.p); return; }
        if (b.status === 'out') { b.out = { k: r.k, bowler: r.bowler || null, f: r.f || null, f2: null }; }
        inn.order.push(r.p); inn.batting.set(r.p, b); inn.batRuns += r.r;
      });
      ev.bowling.forEach(r => inn.bowling.set(r.p, Object.assign(newBowling(r.p), { balls: r.balls, maidens: r.m || 0, runs: r.r, wkts: r.w, wd: r.wd || 0, nb: r.nb || 0, dots: null, f4: null, f6: null })));
      Object.assign(inn.extras, { b: 0, lb: 0, wd: 0, nb: 0, pen: 0 }, ev.extras);
      retotal(inn);
      inn.wkts = ev.wkts ?? [...inn.batting.values()].filter(b => b.status === 'out').length;
      inn.balls = ev.balls ?? sum([...inn.bowling.values()], b => b.balls);
      (ev.fow || []).forEach((f, i, all) => inn.fow.push({ w: i + 1, runs: f.runs, pid: f.p, over: f.over || '', balls: Calc.oversToBalls(f.over || '0') || 0, part: f.runs - (i ? all[i - 1].runs : 0), ball: null }));
      if (S.innings.length === fmt.innings - 1) inn.target = fmt.overs ? S.innings[0].runs + 1 : -Calc.lead(S.innings, ev.bat) + 1;
      S.innings.push(inn); S.cur = inn; S.ends = { s: null, n: null }; S.bowler = null; S.over = null;
      inn.closed = ev.closed !== false; inn.closeReason = ev.why || (inn.wkts >= 10 ? 'all out' : 'overs complete'); inn.declared = ev.why === 'declared';
      settle(); if (!inn.closed) inn.partial = true;
    }

    const api = {
      S, check, eligible, eligibleBowlers, followOnState,
      apply(ev) {
        const problem = check(ev);
        if (problem) { S.warnings.push({ at: S.eventCount, type: ev.t, problem }); S.eventCount++; return problem; }
        handlers[ev.t]?.(ev);
        S.eventCount++;
        return null;
      },
      finish() { return finish(api); },
    };
    return api;
  }

  /** Match-level numbers read by every panel. */
  function position(S) {
    const { match, innings, cur, fmt } = S, meta = match.meta, isTest = meta.format === 'TEST';
    const pos = { isTest, format: fmt, innings: innings.length };
    if (!cur) return pos;
    pos.batting = cur.bat; pos.bowling = cur.bowl;
    pos.runRate = Calc.runRate(cur.runs, cur.balls);
    pos.wicketsLeft = 10 - cur.wkts;
    pos.target = cur.target;
    pos.lead = Calc.lead(innings, cur.bat);
    if (innings.length > 1) {
      pos.firstLead = innings[0].runs - innings[1].runs;                 // positive: side batting first led
      pos.firstLeadTeam = pos.firstLead >= 0 ? innings[0].bat : innings[1].bat;
    }
    if (cur.target !== null) {
      pos.required = Math.max(0, cur.target - cur.runs);
      if (cur.oversLimit) { pos.ballsLeft = Math.max(0, cur.oversLimit * BALLS_PER_OVER - cur.balls); pos.requiredRate = Calc.requiredRate(pos.required, pos.ballsLeft); }
    } else if (cur.oversLimit) pos.ballsLeft = Math.max(0, cur.oversLimit * BALLS_PER_OVER - cur.balls);

    if (isTest) {
      const days = meta.days || 5, perDay = meta.oversPerDay || fmt.oversPerDay;
      const today = sum(innings, i => i.overs.filter(o => o.day === S.day).reduce((a, o) => a + o.legal, 0));
      const changes = innings.filter((i, n) => n > 0 && i.overs[0] && i.overs[0].day === S.day && innings[n - 1].overs.some(o => o.day === S.day)).length;
      const quota = Math.max(0, perDay - changes * (meta.changeOvers ?? 2)) * BALLS_PER_OVER;
      const done = S.onBreak === 'Stumps' || S.result;
      pos.dayBalls = today; pos.dayQuota = quota;
      pos.ballsLeftToday = done ? 0 : Math.max(0, quota - today);
      pos.daysLeft = Math.max(0, days - S.day);
      pos.ballsLeftInMatch = S.result ? 0 : pos.ballsLeftToday + pos.daysLeft * perDay * BALLS_PER_OVER;
      pos.minutesLeft = Math.round(pos.ballsLeftInMatch / BALLS_PER_OVER * 4);
      pos.scheduledClose = meta.close ?? 18 * 60;
      if (cur.target !== null) pos.theoreticalRate = Calc.requiredRate(pos.required, pos.ballsLeftInMatch);
      const newBallDue = cur.newBallAt + fmt.newBall * BALLS_PER_OVER;
      pos.newBall = { due: newBallDue, available: cur.balls >= newBallDue, ballsUntil: Math.max(0, newBallDue - cur.balls), taken: cur.newBallAt > 0 };
      pos.avoidInnings = innings.length === 3 && pos.lead < 0 ? -pos.lead : null;
    }
    return pos;
  }

  /** One-line statement of where the match stands. */
  function headline(D) {
    const { S, pos } = D, name = id => S.match.teams[id].name;
    if (!S.cur) return 'Match not started';
    if (S.result) return Results.text(S.result, name);
    const c = S.cur;
    if (c.target !== null) return `${name(c.bat)} need ${Fmt.plural(pos.required, 'run')}${pos.ballsLeft !== undefined ? ` from ${Fmt.plural(pos.ballsLeft, 'ball')}` : ''} with ${Fmt.plural(pos.wicketsLeft, 'wicket')} remaining`;
    if (S.innings.length === 1) return c.closed ? `${name(c.bat)} ${c.declared ? 'declared' : 'all out'} for ${c.runs}` : `${name(c.bat)} are batting first`;
    if (pos.lead === 0) return 'Scores are level';
    return pos.lead > 0 ? `${name(c.bat)} lead by ${Fmt.plural(pos.lead, 'run')}` : `${name(c.bat)} trail by ${Fmt.plural(-pos.lead, 'run')}`;
  }

  function finish(api) {
    const S = api.S;
    const D = { match: S.match, S, innings: S.innings, cur: S.cur, sessions: S.sessions, feed: S.feed, result: S.result, warnings: S.warnings, api };
    D.pos = position(S);
    D.pos.followOn = api.followOnState();
    D.headline = headline(D);
    D.player = pid => S.match.players[pid] || { id: pid, name: pid, short: pid };
    D.team = id => S.match.teams[id];
    D.allBalls = S.innings.flatMap(i => i.ballsList);
    D.tracked = D.allBalls.some(b => b.ev.le !== undefined);
    return D;
  }

  function derive(match, upto = match.events.length) {
    const api = create(match);
    for (let i = 0; i < upto; i++) api.apply(match.events[i]);
    return finish(api);
  }

  /** Cross-foots a derived match. Every line must reconcile. */
  function audit(D) {
    const out = [];
    const line = (inn, label, a, b) => out.push({ inn: inn.no, label, a, b, ok: a === b });
    for (const inn of D.innings) {
      const bats = [...inn.batting.values()], bowls = [...inn.bowling.values()], e = inn.extras;
      line(inn, 'Batters’ runs + extras = innings total', sum(bats, b => b.runs) + e.total, inn.runs);
      line(inn, 'Bowlers’ runs + byes, leg byes and penalties = innings total', sum(bowls, b => b.runs) + e.b + e.lb + e.pen, inn.runs);
      line(inn, 'Bowlers’ legal balls = innings legal balls', sum(bowls, b => b.balls), inn.balls);
      line(inn, 'Dismissed batters = wickets', bats.filter(b => b.status === 'out' || b.status === 'retired out').length, inn.wkts);
      if (!inn.summaryOnly) {
        line(inn, 'Sum of deliveries + penalties = innings total', sum(inn.ballsList, b => b.total) + e.pen, inn.runs);
        line(inn, 'Partnership runs + penalties = innings total', sum(inn.parts, p => p.runs) + e.pen, inn.runs);
        line(inn, 'Runs by over + penalties = innings total', sum(inn.overs, o => o.runs) + e.pen, inn.runs);
      }
    }
    return out;
  }

  return { create, derive, audit, kindOf, position };
})();
