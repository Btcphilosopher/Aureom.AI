/* ============================================================
   COMMENTARY — words written from recorded facts only.
   Every sentence is assembled from the delivery's own data, so
   manually scored balls receive commentary in the same way as
   the demonstration match. Nothing here changes a score.
   ============================================================ */
const Commentary = (() => {
  const person = (S, pid) => S.match.players[pid] || { name: pid, short: pid };
  const team = (S, id) => S.match.teams[id]?.name || id;

  /** "b Holloway", "c †Lockyer b Garrick", "run out (Kriel)" … */
  function dismissal(match, out) {
    if (!out) return '';
    const n = pid => match.players[pid]?.short || pid || '';
    const keeper = pid => pid && Object.values(match.teams).some(t => t.keeper === pid) ? '†' : '';
    switch (out.k) {
      case 'bowled': return `b ${n(out.bowler)}`;
      case 'lbw': return `lbw b ${n(out.bowler)}`;
      case 'caught': return out.f && out.f !== out.bowler ? `c ${keeper(out.f)}${n(out.f)} b ${n(out.bowler)}` : out.f === out.bowler ? `c & b ${n(out.bowler)}` : `c sub b ${n(out.bowler)}`;
      case 'stumped': return `st ${keeper(out.f)}${n(out.f)} b ${n(out.bowler)}`;
      case 'hit wicket': return `hit wicket b ${n(out.bowler)}`;
      case 'run out': return `run out${out.f ? ` (${keeper(out.f)}${n(out.f)}${out.f2 ? `/${keeper(out.f2)}${n(out.f2)}` : ''})` : ''}`;
      default: return out.k;
    }
  }
  /** Status text for a batting line, whatever happened to the batter. */
  const status = (match, b) => b.status === 'out' || b.status === 'retired out' ? dismissal(match, b.out) : b.status === 'batting' ? 'not out' : b.status;

  function outcome(ball) {
    if (ball.w) return ball.w.k === 'run out' ? 'Run out' : 'Wicket';
    if (ball.wd) return ball.wd > 1 ? `${ball.wd} wides` : 'Wide';
    if (ball.nb) return ball.total > 1 ? `No-ball, ${ball.total} in all` : 'No-ball';
    if (ball.lb) return Fmt.plural(ball.lb, 'leg bye');
    if (ball.b) return Fmt.plural(ball.b, 'bye');
    if (ball.six) return 'Six';
    if (ball.four) return 'Four';
    return ball.bat === 0 ? 'No run' : Fmt.plural(ball.bat, 'run');
  }

  /** Short classification used by filters and the ball inspector. */
  function classify(ball) {
    const tags = [];
    if (ball.w) tags.push('Wicket');
    if (ball.four) tags.push('Four'); if (ball.six) tags.push('Six');
    if (ball.wd) tags.push('Wide'); if (ball.nb) tags.push('No-ball');
    if (ball.b) tags.push('Byes'); if (ball.lb) tags.push('Leg byes');
    if (!ball.total && !ball.w) tags.push('Dot ball');
    if (!tags.length) tags.push(['', 'Single', 'Two', 'Three', 'Four run', 'Five'][ball.bat] || `${ball.bat} runs`);
    if (!ball.legal) tags.push('Not a legal delivery');
    if (ball.freeHit) tags.push('Free hit');
    return tags;
  }

  function delivery(ball) {
    const { ev, kind, hand } = ball;
    if (ev.le === undefined) return '';
    const len = { Yorker: 'yorker-length', Full: 'full', Good: 'good length', 'Back of a length': 'back of a length', Short: 'short' }[Geometry.length(ev.le, kind)];
    const line = { 'Wide of off': 'wide of off stump', 'Outside off': 'outside off', 'On the stumps': 'at the stumps', 'Down leg': 'drifting down leg' }[Geometry.line(ev.ln, hand)];
    return `${len} ${line}`;
  }
  const speed = ev => ev.sp ? ` at ${ev.sp}\u00a0km/h` : '';

  function ball(D, b) {
    if (b.ev.txt) return b.ev.txt;
    const bat = person(D.S, b.striker).short, del = delivery(b), Del = del ? del[0].toUpperCase() + del.slice(1) : '';
    const lead = Del ? `${Del}${hash01(b.id, 'sp') < 0.35 ? speed(b.ev) : ''}, ` : '';
    const pos = b.ev.an !== undefined ? Geometry.position(b.ev.an, b.hand, b.ev.di) : null;
    const pick = (list, salt = '') => pickBy(list, b.id, b.striker, salt);
    let s;
    if (b.w) return wicket(D.S, null, b);
    if (b.wd) s = `${lead || ''}${b.wd >= 5 ? 'past everyone and away for five wides' : b.wd > 1 ? `called wide, and they run ${b.wd - 1} more` : pick(['called wide', 'too far across and signalled wide', 'wide called'])}`;
    else if (b.nb) s = `No-ball${b.bat ? `, and ${bat} takes ${b.four ? 'four' : b.six ? 'six' : b.bat} off it` : b.b || b.lb ? `, with ${Fmt.plural(b.b + b.lb, 'extra run')} taken` : ', overstepped'}`;
    else if (b.lb) s = `${lead}off the pads for ${Fmt.plural(b.lb, 'leg bye')}`;
    else if (b.b) s = `${lead}beats bat and keeper, ${Fmt.plural(b.b, 'bye')}`;
    else if (b.six) s = `${lead}${pos ? pos === 'straight' ? pick(['lifted back over the bowler’s head for six', 'struck straight down the ground, all the way']) : pick([`struck cleanly over ${pos} for six`, `lifted high over ${pos}, all the way`, `sent into the crowd beyond ${pos}`]) : 'hit for six'}`;
    else if (b.four) s = `${lead}${pos ? fourShot(b, pos, pick) : 'four runs'}`;
    else if (b.bat >= 1) s = `${lead}${pos ? pos === 'straight' ? 'pushed back down the ground' : pick([`worked to ${pos}`, `played towards ${pos}`, `pushed to ${pos}`, `placed into the gap at ${pos}`]) : 'played away'} for ${['', 'a single', 'two', 'three', 'four, all run', 'five'][b.bat] || b.bat}`;
    else s = `${lead}${dotShot(b, pos, pick)}`;
    s = s.replace(/^\w/, c => c.toUpperCase());
    if (b.ev.drop) s += `. Dropped by ${person(D.S, b.ev.drop).short}`;
    return s + '.';
  }
  function fourShot(b, pos, pick) {
    const len = b.ev.le !== undefined ? Geometry.length(b.ev.le, b.kind) : 'Good', a = Geometry.relative(b.ev.an, b.hand);
    const verb = a > 130 && a < 192 ? ['guided', 'steered', 'edged'] : a >= 192 && a < 240 ? ['glanced', 'flicked', 'tickled']
      : len === 'Short' || len === 'Back of a length' ? (a < 180 ? ['cut hard', 'punched', 'slapped'] : ['pulled', 'swivel-pulled', 'hooked'])
      : a < 180 ? ['driven', 'drilled', 'eased'] : ['whipped', 'clipped', 'driven'];
    return `${pick(verb)} ${pos === 'straight' ? 'back down the ground' : pos.startsWith('fine') ? 'fine' : `through ${pos}`} for four`;
  }
  function dotShot(b, pos, pick) {
    const wideOff = b.ev.ln !== undefined && Geometry.line(b.ev.ln, b.hand) !== 'On the stumps';
    if (b.ev.sh === 'left') return pick(['left alone', 'shoulders arms', 'watched through to the keeper']);
    if (b.ev.sh === 'beaten') return pick(['beats the outside edge', 'past the bat', 'played at and missed']);
    if (b.ev.sh === 'appeal') return 'big appeal for leg before, turned down';
    if (pos === 'straight') return pick(['pushed back to the bowler', 'defended back down the pitch']);
    if (pos) return pick([`defended to ${pos}`, `pushed to ${pos}, no run`, `straight to the fielder at ${pos}`, 'met with a solid defensive bat']);
    return wideOff ? 'no run' : 'defended';
  }

  function wicket(S, inn, b) {
    const { k, out, f } = b.w, bat = person(S, out), bowl = person(S, b.bowler), del = delivery(b), a = b.batterAfter;
    const Del = del ? `${del[0].toUpperCase()}${del.slice(1)}` : 'Out';
    const figures = out === b.striker && a ? ` ${bat.short} goes for ${a.runs} off ${a.balls}.` : '';
    const fielder = f ? person(S, f).short : 'the fielder';
    const text = {
      bowled: `${Del} and it crashes into the stumps. ${bat.short} is bowled by ${bowl.short}.`,
      lbw: `${Del}, thudding into the pads, and the finger goes up. ${bat.short} is leg before to ${bowl.short}.`,
      caught: f === b.bowler ? `${Del}, chipped back, and ${bowl.short} holds the return catch.`
        : Object.values(S.match.teams).some(t => t.keeper === f) ? `${Del}, a thin edge, and ${fielder} takes it behind the stumps.` : `${Del}, in the air and taken by ${fielder}.`,
      stumped: `${Del}. ${bat.short} is out of the ground and ${fielder} whips off the bails.`,
      'run out': `Mix-up between the wickets. ${bat.short} is short as ${fielder} breaks the stumps.`,
      'hit wicket': `${bat.short} treads on the stumps playing ${bowl.short}. Hit wicket.`,
    }[k] || `${bat.short} is out, ${k}.`;
    return (b.ev.txt ? b.ev.txt : text) + figures;
  }
  function review(S, inn, b) {
    const r = b.ev.rv, who = team(S, r.by);
    const verdict = { upheld: 'The original decision stands and the review is lost.', overturned: 'The decision is overturned.', "umpire's call": "Umpire's call. The decision stands and the review is retained." }[r.res] || '';
    return `${who} review for ${r.type || 'lbw'}. On-field decision: ${r.orig}. ${verdict}`;
  }
  function batterMilestone(p, b) {
    const m = Math.floor(b.runs / 50) * 50;
    return `${m === 50 ? 'Half-century' : m === 100 ? 'Century' : m === 200 ? 'Double century' : m} for ${p.name}: ${b.runs} off ${b.balls} balls${b.f4 || b.f6 ? ` with ${[b.f4 && Fmt.plural(b.f4, 'four'), b.f6 && Fmt.plural(b.f6, 'six', 'sixes')].filter(Boolean).join(' and ')}` : ''}.`;
  }
  function inningsOpen(S, inn) {
    const n = team(S, inn.bat), t = inn.target;
    if (inn.followOn) return `${n} follow on.`;
    const which = S.fmt.innings > 2 ? (S.innings.filter(i => i.bat === inn.bat).length > 1 ? 'second ' : 'first ') : '';
    return `${n} begin their ${which}innings${t !== null ? `, needing ${t} to win` : ''}.`;
  }
  function inningsClose(S, inn) {
    const n = team(S, inn.bat), score = `${inn.runs}${inn.wkts < 10 ? ` for ${inn.wkts}` : ''} in ${Calc.oversShort(inn.balls)} overs`;
    return `${n} ${inn.closeReason === 'declared' ? 'declare on' : inn.closeReason === 'all out' ? 'are all out for' : 'finish on'} ${score}.`;
  }
  function session(S, s, k) {
    const best = {};
    for (const inn of S.innings) for (const b of inn.ballsList) if (b.sess === s.key) best[b.striker] = (best[b.striker] || 0) + b.bat;
    const top = Object.entries(best).sort((a, b) => b[1] - a[1])[0];
    const c = S.cur;
    return `${s.name} session: ${s.runs} for ${s.wkts} in ${Calc.oversShort(s.balls)} overs at ${Fmt.num(Calc.runRate(s.runs, s.balls), 2)} an over.${top ? ` ${person(S, top[0]).short} made ${top[1]} of them.` : ''} ${team(S, c.bat)} are ${c.wkts >= 10 ? `all out for ${c.runs}` : `${c.runs} for ${c.wkts}`} at ${k.toLowerCase()}.`;
  }
  /** Analyst's note after every tenth over, computed from the last ten. */
  function observe(S, inn, o) {
    const every = S.fmt.overs === 20 ? 5 : 10;
    if ((o.no + 1) % every) return null;
    const recent = inn.overs.slice(-every), runs = sum(recent, x => x.runs), wkts = sum(recent, x => x.wkts);
    const balls = recent.flatMap(x => x.balls), dots = balls.filter(b => b.legal && !b.total).length, legal = sum(recent, x => x.legal);
    const rate = Calc.runRate(runs, legal), whole = Calc.runRate(inn.runs, inn.balls);
    const bits = [`Last ${every} overs: ${runs} for ${wkts}, ${Fmt.pct(Calc.percentage(dots, legal))} dot balls.`];
    if (inn.target !== null && inn.oversLimit) {
      const left = inn.oversLimit * BALLS_PER_OVER - inn.balls, need = inn.target - inn.runs;
      if (left > 0 && need > 0) bits.push(`The required rate is ${Fmt.num(Calc.requiredRate(need, left), 2)}, ${Calc.requiredRate(need, left) > whole ? 'above' : 'below'} the ${Fmt.num(whole, 2)} scored so far.`);
    } else if (rate < whole * 0.75) bits.push(`${team(S, inn.bowl)} have pulled the rate back from ${Fmt.num(whole, 2)} to ${Fmt.num(rate, 2)}.`);
    else if (rate > whole * 1.25) bits.push(`Scoring has quickened to ${Fmt.num(rate, 2)} an over against ${Fmt.num(whole, 2)} for the innings.`);
    const until = S.fmt.newBall ? S.fmt.newBall * BALLS_PER_OVER - (inn.balls - inn.newBallAt) : null;
    if (until === 0) bits.push('The second new ball is now available.');
    else if (until === 60) bits.push('The second new ball is ten overs away.');
    return bits.join(' ');
  }
  return { ball, wicket, review, dismissal, status, outcome, classify, delivery, batterMilestone, inningsOpen, inningsClose, session, observe };
})();
