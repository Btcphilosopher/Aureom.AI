/* ============================================================
   VIEWS — Match Centre, Live Scoreboard, Scorecard, Commentary,
   Ball-by-Ball, Partnerships
   ============================================================ */
function replayBar(D) {
  const m = D.match; if (m.source !== 'demo' || !m.full) return '';
  if (m.branched) return html`<div class="replay"><span class="badge demo">Demonstration</span><span>You have scored on from the recorded match, so replay is paused.</span>${btn('demo-reset', 'Restore the demonstration', { cls: 'small' })}</div>`;
  if (!m.checkpoints || m.full.length < 40) return html`<div class="replay"><span class="badge demo">Demonstration</span><span>${DEMO_NOTE}</span></div>`;
  return html`<div class="replay"><span class="badge demo">Demonstration</span><span class="row"><b>View the match at</b><span class="seg small" role="group">${m.checkpoints.map(c => html`<button data-act="seek" data-arg="${c.at}" aria-pressed="${c.at === m.cursor ? 'true' : 'false'}">${c.label}</button>`)}</span></span>
    <input type="range" id="replay-range" min="1" max="${m.full.length}" value="${m.cursor}" aria-label="Position in the recorded match" data-act-change="seek-range">
    <span class="row">${btn('replay-play', App.playing ? 'Pause' : 'Play', { cls: 'small', dis: m.cursor >= m.full.length, id: 'replay-play' })}${btn('replay-step', 'Next ball', { cls: 'small', dis: m.cursor >= m.full.length, id: 'replay-step' })}</span></div>`;
}

function heroFacts(D) {
  const { pos, cur: c, S } = D, f = [];
  if (!c) return [];
  if (pos.required !== undefined && !D.result) f.push(['Runs required', pos.required, '', 1]);
  else if (pos.isTest && D.innings.length > 1) f.push([pos.lead >= 0 ? 'Lead' : 'Deficit', Math.abs(pos.lead), '', 1]);
  else f.push(['Score', score(c), '', 1]);
  f.push(['Wickets remaining', pos.wicketsLeft]);
  if (pos.target !== null) f.push(['Target', pos.target]);
  f.push(['Overs', Calc.overs(c.balls), c.oversLimit ? `of ${c.oversLimit}` : '']);
  f.push(['Run rate', Fmt.num(pos.runRate, 2)]);
  if (pos.requiredRate !== undefined && !D.result) f.push(['Required rate', Fmt.num(pos.requiredRate, 2)], ['Balls remaining', pos.ballsLeft]);
  if (pos.isTest) {
    if (pos.target === null && D.innings.length > 1) f.push(['First-innings lead', Math.abs(pos.firstLead), D.team(pos.firstLeadTeam).code]);
    f.push(['Day and session', D.result ? `Day ${S.day}` : `Day ${S.day}`, S.onBreak ? S.onBreak.toLowerCase() : S.session ? S.session.name.toLowerCase() : '']);
    if (!D.result) f.push(['Overs left today', Calc.oversShort(pos.ballsLeftToday)]);
    if (!D.result && f.length < 8) f.push(['Second new ball', pos.newBall.available ? 'Available' : Calc.oversShort(pos.newBall.ballsUntil), pos.newBall.available ? '' : 'overs away']);
  }
  if (f.length % 2) f.push(['Extras this innings', c.extras.total]);
  return f;
}

function heroView(D) {
  const m = D.match.meta, cols = D.S.fmt.innings / 2, T = m.toss;
  const cell = (t, k) => { const inn = D.innings.filter(i => i.bat === t)[k]; if (!inn) return html`<div class="tot">${safe('–')}</div>`; const on = inn === D.cur || D.result; return html`<div class="tot ${on ? 'on' : ''}">${inn.runs}${inn.wkts < 10 && inn.closeReason !== 'all out' ? html`<sub>/${inn.wkts}${inn.declared ? 'd' : ''}</sub>` : ''}<small>${Calc.overs(inn.balls)} overs</small></div>`; };
  const role = t => D.result && D.result.winner === t ? 'Won' : D.cur && !D.cur.closed && !D.result ? (D.cur.bat === t ? 'Batting' : '') : '';
  const row = t => html`<div class="name">${flag(D.team(t), 54)}<span>${D.team(t).name}${role(t) ? html`<small>${role(t)}</small>` : ''}</span></div>${Array.from({ length: cols }, (_, k) => cell(t, k))}`;
  return html`<section class="hero" aria-label="Match summary"><div class="meta"><b>${m.competition}</b><span>${m.matchNo}</span><span>${m.venue}${m.city ? `, ${m.city}` : ''}</span><span>${m.dates}</span><span class="badge dark">${D.S.fmt.label}</span><span class="badge dark">${dayText(D)}</span></div>
    <div class="scores"><div class="sides" style="--cols:${cols}">${cols > 1 ? html`<div></div><div class="h">1st innings</div><div class="h">2nd innings</div>` : ''}${row(m.teams[0])}<hr>${row(m.teams[1])}</div>
      <div class="say"><h1>${D.headline}</h1><p>${[firstInningsText(D), T ? `${D.team(T.winner).name} won the toss and chose to ${T.decision}.` : ''].filter(Boolean).join(' ')}</p></div></div>
    <dl class="facts">${heroFacts(D).map(([l, v, s, k]) => html`<div class="${k ? 'key-fact' : ''}"><dt>${l}</dt><dd>${v}${s ? html` <small>${s}</small>` : ''}</dd></div>`)}</dl></section>`;
}

function creasePanel(D, cls) {
  const c = D.cur, S = D.S; if (!c) return '';
  const now = [S.ends.s, S.ends.n].filter(Boolean), bats = now.length ? now.sort((a, b) => c.batting.get(a).pos - c.batting.get(b).pos).map(p => c.batting.get(p)) : [...c.batting.values()].filter(b => b.status === 'not out');
  const last = c.overs.slice(-2).map(o => o.bowler), bowls = [...new Set([S.bowler, ...last.reverse()].filter(Boolean))].slice(0, 2).map(p => c.bowling.get(p)), part = c.parts[c.parts.length - 1], fall = c.fow[c.fow.length - 1];
  return panel(c.closed || D.result ? 'At the close' : 'At the crease', html`
    <div class="scroll"><table class="t crease"><thead><tr><th>Batter</th><th>R</th><th>B</th><th>4s</th><th>6s</th><th>SR</th></tr></thead><tbody>${bats.length ? bats.map(b => html`<tr><td class="${b.pid === S.ends.s && !c.closed ? 'on' : ''}">${pid2(D, b.pid)}</td><td><strong>${b.runs}</strong></td><td>${b.balls}</td><td>${b.f4}</td><td>${b.f6}</td><td>${Fmt.num(Calc.strikeRate(b.runs, b.balls), 1)}</td></tr>`) : html`<tr><td colspan="6">No batters at the crease</td></tr>`}</tbody></table>
    <table class="t"><thead><tr><th>Bowler</th><th>O</th><th>M</th><th>R</th><th>W</th><th>Econ</th></tr></thead><tbody>${bowls.map(b => html`<tr><td>${pid2(D, b.pid)}</td><td>${Calc.oversShort(b.balls)}</td><td>${b.maidens}</td><td>${b.runs}</td><td><strong>${b.wkts}</strong></td><td>${Fmt.num(Calc.economy(b.runs, b.balls), 2)}</td></tr>`)}</tbody></table></div>
    <div class="fow">${part ? html`<span><span class="muted">Partnership</span> <b>${part.runs}</b> off ${Fmt.plural(part.balls, 'ball')}</span>` : ''}${fall ? html`<span><span class="muted">Last wicket</span> <b>${D.player(fall.pid).short}</b> ${c.batting.get(fall.pid)?.runs}, fell at ${fall.runs}/${fall.w} in over ${fall.over}</span>` : ''}</div>`, { flush: true, cls });
}
const overRow = (D, o) => html`<div class="ov-row"><div class="hd"><b>Over ${o.no + 1}</b><span>${D.player(o.bowler).short}${o.maiden ? html` <span class="badge grey">Maiden</span>` : ''}</span><span>${Fmt.plural(o.runs, 'run')}${o.wkts ? `, ${Fmt.plural(o.wkts, 'wicket')}` : ''}</span></div><div class="over">${o.balls.map(b => chip(b))}</div></div>`;

function briefCard(D, inn) {
  const bats = [...inn.batting.values()].sort((a, b) => b.runs - a.runs || a.balls - b.balls).slice(0, 3), bowls = [...inn.bowling.values()].filter(b => b.wkts).sort((a, b) => b.wkts - a.wkts || a.runs - b.runs).slice(0, 3);
  return html`<section class="panel c6"><header><h3>${inningsLabel(D, inn, true)}</h3><div class="end"><b style="font-size:19px;letter-spacing:-.02em">${score(inn)}</b><span class="muted">${Calc.overs(inn.balls)} overs</span>${btn('card', 'Scorecard', { arg: inn.no, cls: 'small' })}</div></header>
    <div class="grid" style="gap:0">${[[bats, b => html`<strong>${b.runs}${b.status === 'out' || b.status === 'retired out' ? '' : '*'}</strong> <span class="muted">(${b.balls})</span>`], [bowls, b => html`<strong>${b.wkts}/${b.runs}</strong> <span class="muted">(${Calc.oversShort(b.balls)})</span>`]].map(([l, f]) => html`<table class="t c6"><tbody>${l.length ? l.map(x => html`<tr><td>${pid2(D, x.pid)}</td><td>${f(x)}</td></tr>`) : html`<tr><td class="muted">No wickets</td></tr>`}</tbody></table>`)}</div></section>`;
}
function infoPanel(D, cls) {
  const m = D.match.meta, o = m.officials || {}, rows = [['Competition', `${m.competition}, ${m.matchNo}`], ['Venue', [m.venue, m.city, m.country].filter(Boolean).join(', ')], ['Ends', m.ends?.join(' and ')], ['Date', m.dates], ['Toss', m.toss ? `${D.team(m.toss.winner).name}, chose to ${m.toss.decision}` : ''], ['Umpires', o.umpires?.join(', ')], ['Third umpire', o.third], ['Match referee', o.referee], ['Conditions', m.conditions]];
  return panel('Match information', html`<dl class="info">${rows.filter(r => r[1]).map(([a, b]) => html`<dt>${a}</dt><dd>${b}</dd>`)}</dl>${D.match.source === 'demo' ? html`<p class="note" style="margin-top:10px">${DEMO_NOTE}</p>` : ''}`, { cls });
}

Views['match-centre'] = D => {
  if (!D.cur) return html`${heroView(D)}<div class="stack">${empty('No play yet', 'Start the first innings in Score entry.', btn('go', 'Open Score entry', { arg: 'score-entry', cls: 'primary' }))}${infoPanel(D, '')}</div>`;
  const hasBalls = D.allBalls.length > 0, sess = D.sessions.filter(s => s.balls);
  return html`${replayBar(D)}${heroView(D)}
    <div class="grid">${creasePanel(D, 'c5')}<div class="c7 stack">${hasBalls ? panel('Recent overs', html`<div class="overs" style="grid-template-columns:minmax(0,1fr)">${lastOvers(D, 4).map(o => overRow(D, o))}</div>`, { flush: true, end: btn('go', 'All overs', { arg: 'ball-by-ball', cls: 'small' }) }) : ''}</div></div>
    ${hasBalls ? html`<div class="grid">${D.pos.isTest ? Charts.panel('lead', {}, { title: 'How the lead has moved', sub: firstInningsText(D), cls: 'c8' }) : Charts.panel('worm', {}, { title: 'Worm', sub: 'Runs against overs', cls: 'c8' })}
      ${panel('Latest commentary', html`<ul class="feed">${D.feed.filter(f => f.kind === 'ball' || f.kind === 'milestone').slice(-4).reverse().map(f => feedItem(D, f))}</ul>`, { flush: true, cls: 'c4', end: btn('go', 'All', { arg: 'commentary', cls: 'small' }) })}</div>` : ''}
    <div class="grid">${D.innings.map(i => briefCard(D, i))}</div>
    <div class="grid">${infoPanel(D, sess.length > 1 ? 'c6' : 'c12')}${sess.length > 1 ? panel('Sessions', table(['Session', 'Runs', 'Wkts', 'Overs', 'Rate'], sess.slice(-7).map(s => [`Day ${s.day}, ${s.name.toLowerCase()}`, s.runs, s.wkts, Calc.overs(s.balls), Fmt.num(Calc.runRate(s.runs, s.balls), 2)])), { flush: true, cls: 'c6', end: btn('go', 'Session analysis', { arg: 'session-analysis', cls: 'small' }) }) : ''}</div>`;
};

/* ---------- Live scoreboard ---------- */
Views['live-scoreboard'] = D => {
  const c = D.cur, S = D.S, m = D.match.meta;
  if (!c) return html`${head('Live scoreboard')}${empty('Match not started', 'The board lights up with the first innings.', btn('go', 'Open Score entry', { arg: 'score-entry' }))}`;
  const bats = [S.ends.s, S.ends.n].filter(Boolean).map(p => c.batting.get(p)).sort((a, b) => a.pos - b.pos), shown = bats.length ? bats : [...c.batting.values()].filter(b => b.status === 'not out'), over = S.over || c.overs[c.overs.length - 1], bw = S.bowler || S.lastOverBowler || over?.bowler, w = bw && c.bowling.get(bw), part = c.parts[c.parts.length - 1], fall = c.fow[c.fow.length - 1], T = D.team(c.bat), pos = D.pos;
  const others = [...c.bowling.values()].filter(b => b.pid !== bw).sort((a, b) => b.wkts - a.wkts || a.runs - b.runs).slice(0, 3);
  return html`${head('Live scoreboard', D.match.source === 'demo' ? 'Demonstration data, shown as a ground or studio display.' : 'A ground or studio display of the current position.', document.fullscreenEnabled ? btn('fullscreen', 'Full screen') : '')}
  <section class="board" id="board" aria-live="polite"><div class="head">${flag(T, 40)}<b>${T.name}</b><span>${m.competition}, ${m.matchNo}</span><span>${m.venue}</span><span>${dayText(D)}</span></div>
    <div class="total"><div class="big">${c.runs}${c.wkts < 10 && c.closeReason !== 'all out' ? html`<span style="color:#8FA2B6">/${c.wkts}</span>` : ''}</div><div class="side-n">${Calc.overs(c.balls)}${c.oversLimit ? `/${c.oversLimit}` : ''}<small>Overs</small></div><div class="side-n">${Fmt.num(pos.runRate, 2)}<small>Run rate</small></div>
      ${pos.required !== undefined && !D.result ? html`<div class="side-n">${pos.required}<small>Required</small></div>${pos.requiredRate !== undefined ? html`<div class="side-n">${Fmt.num(pos.requiredRate, 2)}<small>Required rate</small></div>` : ''}<div class="side-n">${pos.target}<small>Target</small></div>` : pos.isTest && D.innings.length > 1 ? html`<div class="side-n">${Math.abs(pos.lead)}<small>${pos.lead >= 0 ? 'Lead' : 'Deficit'}</small></div>` : ''}<div class="side-n">${c.extras.total}<small>Extras</small></div></div>
    <div class="cells"><div><h3>Batting</h3>${shown.map(b => html`<div class="pl ${b.pid === S.ends.s && !c.closed ? 'on' : ''}"><span>${D.player(b.pid).short}</span><b>${b.runs}</b><small>${b.balls}</small></div>`)}</div>
      <div><h3>Bowling</h3>${w ? html`<div class="pl"><span>${D.player(bw).short}</span><b>${w.wkts}/${w.runs}</b><small>${Calc.oversShort(w.balls)}</small></div>` : ''}${others.slice(0, 1).map(b => html`<div class="pl" style="color:#A9B9C9"><span>${D.player(b.pid).short}</span><b>${b.wkts}/${b.runs}</b><small>${Calc.oversShort(b.balls)}</small></div>`)}</div>
      <div><h3>${S.over ? 'This over' : 'Last over'}</h3><div class="over">${over ? over.balls.map(b => chip(b)) : ''}</div></div>
      <div><h3>Partnership</h3><div class="fig">${part ? part.runs : 0} <small>off ${part ? part.balls : 0} balls</small></div></div>
      <div><h3>Last wicket</h3><div class="fig">${fall ? html`${D.player(fall.pid).short} ${c.batting.get(fall.pid).runs} <small>${Commentary.dismissal(D.match, c.batting.get(fall.pid).out)}</small>` : 'None'}</div></div>
      <div><h3>${D.innings.length > 1 ? 'Other innings' : 'Yet to bat'}</h3><div class="fig" style="font-size:19px">${D.innings.length > 1 ? D.innings.filter(i => i !== c).map((i, k) => html`${k ? html`<br>` : ''}${inningsLabel(D, i)} ${score(i)}`) : D.api.eligible().map(p => D.player(p).short).join(', ')}</div></div></div>
    <p class="say">${D.headline}</p></section>`;
};

/* ---------- Full scorecard ---------- */
function scorecard(D, inn) {
  const bats = [...inn.batting.values()], e = inn.extras, open = UI.get('card.open'), dnb = D.team(inn.bat).players.filter(p => !inn.batting.has(p) && !inn.absent.includes(p)), key = b => `${inn.no}:${b.pid}`;
  const exText = [['b', e.b], ['lb', e.lb], ['w', e.wd], ['nb', e.nb], ['pen', e.pen]].filter(x => x[1]).map(([k, v]) => `${k} ${v}`).join(', ');
  const share = b => Fmt.num(Calc.strikeRate(b.runs, b.balls), 1);
  const detail = b => { const mine = inn.ballsList.filter(x => x.striker === b.pid), v = k => { const l = mine.filter(x => x.kind === k), r = sum(l, x => x.bat), n = l.filter(x => x.faced).length; return n ? `${r} off ${n}` : 'none faced'; };
    return html`<tr class="detail"><td colspan="8"><div class="row" style="gap:6px 22px"><span><span class="muted">Dots</span> <b>${b.dots}</b> (${Fmt.pct(Calc.percentage(b.dots, b.balls))})</span><span><span class="muted">Ones</span> <b>${b.scoring[1]}</b></span><span><span class="muted">Twos</span> <b>${b.scoring[2]}</b></span><span><span class="muted">Threes</span> <b>${b.scoring[3]}</b></span><span><span class="muted">Runs in boundaries</span> <b>${b.f4 * 4 + b.f6 * 6}</b> (${Fmt.pct(Calc.percentage(b.f4 * 4 + b.f6 * 6, b.runs))})</span><span><span class="muted">Against pace</span> <b>${v('pace')}</b></span><span><span class="muted">Against spin</span> <b>${v('spin')}</b></span>${b.start !== null ? html`<span><span class="muted">At the crease</span> <b>about ${Math.max(1, Math.round((b.end ?? D.S.play) - b.start))} min</b></span>` : ''}${btn('wheel', 'Wagon wheel', { arg: key(b), cls: 'small' })}</div></td></tr>`; };
  return html`<section class="panel"><div class="card-head">${flag(D.team(inn.bat), 36)}<h2>${inningsLabel(D, inn, true)}</h2>${inn.followOn ? html`<span class="badge dark">Following on</span>` : ''}${inn.declared ? html`<span class="badge dark">Declared</span>` : ''}<div class="tot">${score(inn)} <small>${Calc.overs(inn.balls)} overs, ${Fmt.num(Calc.runRate(inn.runs, inn.balls), 2)} an over</small></div></div>
    <div class="scroll"><table class="t bat-card"><thead><tr><th>Batter</th><th class="l howcol">Dismissal</th><th>R</th><th>B</th><th>4s</th><th>6s</th><th>SR</th><th class="howcol"><span class="sr">Details</span></th></tr></thead><tbody>
      ${bats.map(b => { const p = D.player(b.pid), t = D.team(inn.bat), how = Commentary.status(D.match, b); return html`<tr class="${b.status === 'batting' ? 'now' : ''}"><td><span class="muted num" style="display:inline-block;width:20px">${b.pos}</span>${pid2(D, b.pid)}${t.captain === b.pid ? html` <span class="role">(c)</span>` : ''}${t.keeper === b.pid ? html` <span class="role">†</span>` : ''}<span class="how">${how}</span></td><td class="l how howcol w">${how}</td><td><strong>${b.runs}${b.status === 'batting' || b.status === 'not out' ? '*' : ''}</strong></td><td>${b.balls}</td><td>${b.f4}</td><td>${b.f6}</td><td>${share(b)}</td><td class="howcol">${inn.summaryOnly ? '' : html`<button class="btn small" data-act="toggle" data-key="card.open" data-val="${key(b)}" aria-expanded="${open === key(b) ? 'true' : 'false'}" aria-label="Innings detail for ${p.name}">${open === key(b) ? 'Hide' : 'Detail'}</button>`}</td></tr>${open === key(b) ? detail(b) : ''}`; })}
      ${inn.absent.map(p => html`<tr><td>${D.player(p).name}<span class="how">absent hurt</span></td><td class="l how howcol">absent hurt</td><td>–</td><td>–</td><td>–</td><td>–</td><td>–</td><td class="howcol"></td></tr>`)}
      <tr><td>Extras<span class="how">${exText}</span></td><td class="l how howcol">${exText || 'none'}</td><td><strong>${e.total}</strong></td><td colspan="4"></td><td class="howcol"></td></tr></tbody>
      <tfoot><tr><td>Total</td><td class="l howcol">${inn.closed ? { 'all out': 'All out', declared: 'Declared', 'target reached': 'Target reached', 'overs complete': 'Overs complete', forfeited: 'Forfeited' }[inn.closeReason] || inn.closeReason : 'In progress'}, ${Fmt.plural(inn.wkts, 'wicket')}</td><td><strong>${inn.runs}</strong></td><td colspan="4">${Calc.overs(inn.balls)} overs</td><td class="howcol"></td></tr></tfoot></table></div>
    ${dnb.length ? html`<div class="fow"><span><span class="muted">${inn.closed ? 'Did not bat' : 'Yet to bat'}</span> ${dnb.map((p, i) => html`${i ? ', ' : ''}${pid2(D, p)}`)}</span></div>` : ''}
    <div class="grid" style="gap:0;border-top:1px solid var(--line)"><div class="c7"><div class="scroll"><table class="t"><thead><tr><th>Bowler</th><th>O</th><th>M</th><th>R</th><th>W</th><th>Econ</th><th>WD</th><th>NB</th><th>Dot %</th><th>Bdry %</th><th>SR</th><th>Avg</th></tr></thead><tbody>${[...inn.bowling.values()].map(b => html`<tr class="${b.pid === D.S.bowler && inn === D.cur ? 'now' : ''}"><td>${pid2(D, b.pid)}</td><td>${Calc.overs(b.balls)}</td><td>${b.maidens}</td><td>${b.runs}</td><td><strong>${b.wkts}</strong></td><td>${Fmt.num(Calc.economy(b.runs, b.balls), 2)}</td><td>${b.wd}</td><td>${b.nb}</td><td>${b.dots === null ? '–' : Fmt.pct(Calc.percentage(b.dots, b.balls))}</td><td>${b.f4 === null ? '–' : Fmt.pct(Calc.percentage(b.f4 + b.f6, b.balls), 1)}</td><td>${Fmt.num(Calc.bowlingStrikeRate(b.balls, b.wkts), 1)}</td><td>${Fmt.num(Calc.bowlingAverage(b.runs, b.wkts), 1)}</td></tr>`)}</tbody></table></div></div>
      <div class="c5" style="border-left:1px solid var(--line-2)">${inn.fow.length ? table(['Fall', 'Batter', 'Over', 'Stand'], inn.fow.map(f => [html`<strong>${f.runs}</strong>/${f.w}`, D.player(f.pid).short, f.over || '–', f.part]), { left: 2 }) : html`<div class="empty">No wickets have fallen.</div>`}</div></div></section>`;
}
Views['full-scorecard'] = D => {
  if (!D.innings.length) return html`${head('Full scorecard')}${empty('No innings yet', 'Scorecards appear once an innings starts.')}`;
  const sel = UI.get('card.inn', D.cur.no), list = sel === '' ? D.innings : D.innings.filter(i => i.no === +sel);
  return html`${head('Full scorecard', D.headline, html`${btn('export', 'Export', { arg: 'card' })}`)}<div class="filters">${inningsSeg('card.inn', D, sel, { all: true })}</div>${(list.length ? list : D.innings).map(i => scorecard(D, i))}`;
};

/* ---------- Commentary ---------- */
const wk = (D, b) => { const x = D.innings[b.inn - 1].batting.get(b.w.out); return `${x.runs} off ${Fmt.plural(x.balls, 'ball')}`; };
function feedItem(D, f) {
  if (f.kind === 'ball') { const b = f.ball, P = D.player.bind(D); return html`<li><span class="ov">${b.label}</span>${chip(b)}<div><span class="who">${P(b.bowler).short} to ${P(b.striker).short}</span><span class="out">, ${Commentary.outcome(b).toLowerCase()}</span><br>${b.w ? html`<strong>${P(b.w.out).name}</strong> ${Commentary.dismissal(D.match, D.innings[b.inn - 1].batting.get(b.w.out)?.out)}, ${wk(D, b)}` : Commentary.ball(D, b)}</div></li>`; }
  if (f.kind === 'over') { const o = f.ref, last = o.balls[o.balls.length - 1], inn = D.innings[o.inn - 1]; if (!last) return ''; return html`<li class="mark"><div class="sum"><b>End of over ${o.no + 1}</b><span>${D.team(inn.bat).code} ${last.scoreAfter}/${last.wktsAfter}</span><span>${o.maiden ? 'Maiden' : Fmt.plural(o.runs, 'run')}${o.wkts ? `, ${Fmt.plural(o.wkts, 'wicket')}` : ''}</span><span class="muted">${D.player(o.bowler).short} ${last.bowlerAfter.wkts}/${last.bowlerAfter.runs} from ${Calc.oversShort(last.bowlerAfter.balls)}</span></div></li>`; }
  const title = { wicket: 'Wicket', milestone: 'Milestone', review: 'Review', session: f.title, innings: 'Innings', note: f.auto ? 'Match observation' : 'Analyst’s note', result: 'Result' }[f.kind];
  return html`<li class="mark ${f.kind}"><b>${title}</b><span class="${f.kind === 'wicket' || f.kind === 'milestone' ? '' : 'muted'}">${f.text}</span></li>`;
}
Views.commentary = D => {
  if (!D.feed.length) return html`${head('Commentary')}${empty('Nothing to report yet', 'Commentary is written as each ball is scored.')}`;
  const inn = UI.get('com.inn', D.cur ? D.cur.no : ''), type = UI.get('com.type', 'all'), q = UI.get('com.q', '').trim().toLowerCase(), limit = UI.get('com.n', 60);
  const test = { all: () => true, boundary: f => f.kind === 'ball' && (f.ball.four || f.ball.six), wicket: f => f.kind === 'wicket' || (f.kind === 'ball' && f.ball.w), milestone: f => f.kind === 'milestone', over: f => f.kind === 'over' || f.kind === 'session' || f.kind === 'note', review: f => f.kind === 'review' }[type];
  let list = D.feed.filter(f => (inn === '' || f.inn === +inn) && test(f)).reverse();
  if (q) list = list.filter(f => (f.kind === 'ball' ? `${D.player(f.ball.bowler).name} ${D.player(f.ball.striker).name} ${Commentary.ball(D, f.ball)}` : f.text || '').toLowerCase().includes(q));
  return html`${head('Commentary', D.match.source === 'demo' ? 'Written from the recorded facts of each delivery. This is demonstration commentary.' : 'Written from the recorded facts of each delivery.')}
    <div class="filters">${inningsSeg('com.inn', D, inn, { all: true })}${seg('com.type', [['all', 'All commentary'], ['boundary', 'Boundaries'], ['wicket', 'Wickets'], ['milestone', 'Milestones'], ['over', 'Overs'], ['review', 'Reviews']], type)}<label class="field" style="flex:1 1 180px;max-width:280px"><span>Search player or words</span><input id="com-q" type="search" data-bind="com.q" data-live="1" value="${UI.get('com.q', '')}"></label></div>
    <div class="grid"><section class="panel c8"><ul class="feed">${list.slice(0, limit).map(f => feedItem(D, f))}</ul>${list.length ? '' : html`<div class="empty"><b>No entries match</b>Try another filter or innings.</div>`}${list.length > limit ? html`<div class="body" style="text-align:center">${btn('more', `Show more (${(list.length - limit).toLocaleString('en-GB')} remaining)`, { arg: 'com.n' })}</div>` : ''}</section>
      <div class="c4 stack">${panel('Add an observation', html`<label class="field"><span>Your note appears in the feed at this point in the match</span><textarea id="note-text" maxlength="400" style="min-height:84px"></textarea></label><div class="row" style="margin-top:8px">${btn('note', 'Add to commentary', { cls: 'primary' })}</div>`)}
        ${panel('Turning points', html`<ul class="feed">${D.feed.filter(f => ['wicket', 'session', 'result'].includes(f.kind) && (inn === '' || f.inn === +inn)).slice(-7).reverse().map(f => feedItem(D, f))}</ul>`, { flush: true })}</div></div>`;
};

/* ---------- Ball by ball ---------- */
const peopleOptions = (D, ids, all) => [['', all], ...ids.map(p => [p, D.player(p).name])];
Views['ball-by-ball'] = D => {
  if (!D.allBalls.length) return html`${head('Ball by ball')}${noBalls(D)}`;
  const inn = innFor('bbb.inn', D, true), bowler = UI.get('bbb.bowler', ''), batter = UI.get('bbb.batter', ''), result = UI.get('bbb.result', ''), newest = UI.get('bbb.order', 'new') === 'new';
  const hit = new Set(Pick.balls(D, { inn: inn.no, bowler, batter, result }).map(b => b.id)), filtered = bowler || batter || result;
  let overs = inn.overs.filter(o => o.balls.some(b => hit.has(b.id))); if (newest) overs = [...overs].reverse();
  const shown = inn.ballsList.filter(b => hit.has(b.id)), legal = shown.filter(b => b.legal).length;
  return html`${head('Ball by ball', 'Every delivery, over by over. Choose a ball to open its full record.', btn('export', 'Export deliveries', { arg: 'balls' }))}
    <div class="filters">${inningsSeg('bbb.inn', D, inn.no, { balls: true })}${pick('bbb.bowler', 'Bowler', peopleOptions(D, [...inn.bowling.keys()], 'All bowlers'), bowler)}${pick('bbb.batter', 'Batter', peopleOptions(D, inn.order, 'All batters'), batter)}${pick('bbb.result', 'Outcome', [['', 'All outcomes'], ['wicket', 'Wickets'], ['boundary', 'Boundaries'], ['runs', 'Ones, twos and threes'], ['dot', 'Dot balls']], result)}${seg('bbb.order', [['new', 'Latest first'], ['old', 'From the start']], newest ? 'new' : 'old')}</div>
    ${kpis([['Deliveries', shown.length, shown.length - legal ? `${shown.length - legal} not legal` : 'all legal'], ['Legal balls', legal, `${Calc.overs(legal)} overs`], ['Runs', sum(shown, b => b.total)], ['Wickets', shown.filter(b => b.w).length], ['Dot balls', Fmt.pct(Calc.percentage(shown.filter(b => b.legal && !b.total).length, legal))], ['Fours and sixes', `${shown.filter(b => b.four).length} / ${shown.filter(b => b.six).length}`]])}
    <section class="panel"><header><h2>${inningsLabel(D, inn, true)}</h2><p>${filtered ? `${shown.length} matching deliveries in ${overs.length} overs` : `${inn.overs.length} overs`}</p><div class="end">${chipKey}</div></header><div class="overs">${overs.map(o => filtered ? html`<div class="ov-row"><div class="hd"><b>Over ${o.no + 1}</b><span>${D.player(o.bowler).short}</span><span>${Fmt.plural(o.runs, 'run')}</span></div><div class="over">${o.balls.map(b => chip(b, !hit.has(b.id)))}</div></div>` : overRow(D, o))}</div>${overs.length ? '' : html`<div class="empty"><b>No deliveries match</b>Clear a filter to see more.</div>`}</section>`;
};

/** Complete record of one delivery, opened from any chip or chart mark. */
function ballDialog(D, id) {
  const [i, n] = id.split('-').map(Number), inn = D.innings[i - 1], b = inn?.ballsList[n]; if (!b) return null;
  const P = p => D.player(p).name, e = b.ev, o = { inn: i };
  const rows = [['Striker', P(b.striker)], ['Non-striker', P(b.nonStriker)], ['Bowler', `${P(b.bowler)}, ${(D.player(b.bowler).bowl || b.kind).toLowerCase()}`], ['Runs off the bat', b.bat], ['Extras', b.extras ? [b.wd && Fmt.plural(b.wd, 'wide'), b.nb && Fmt.plural(b.nb, 'no-ball'), b.b && Fmt.plural(b.b, 'bye'), b.lb && Fmt.plural(b.lb, 'leg bye')].filter(Boolean).join(', ') : 'None'], ['Classification', Commentary.classify(b).join(', ')],
    b.w && ['Wicket', `${P(b.w.out)}, ${Commentary.dismissal(D.match, inn.batting.get(b.w.out)?.out)}`], e.sp && ['Speed', `${e.sp} km/h (${Math.round(e.sp * 0.6214)} mph)`], e.le !== undefined && ['Pitched', `${e.le} m from the stumps, ${Commentary.delivery(b)}`], e.an !== undefined && ['Shot', `${Geometry.position(e.an, b.hand, e.di)}, about ${e.di} m`], e.drop && ['Dropped by', P(e.drop)], e.sim && ['Origin', 'Simulated by the probability model'], ['Score after', `${b.scoreAfter}/${b.wktsAfter}`], ['Batter after', `${b.batterAfter.runs} off ${b.batterAfter.balls}`], ['Bowler after', `${Calc.oversShort(b.bowlerAfter.balls)} overs, ${b.bowlerAfter.wkts}/${b.bowlerAfter.runs}`], ['When', `${D.pos.isTest ? `Day ${b.day}, ${D.sessions[b.sess].name.toLowerCase()}` : 'Match day'}${b.clock ? `, about ${Fmt.clock(b.clock)}` : ''}`]].filter(Boolean);
  const pw = e.le !== undefined ? safe(`<svg viewBox="0 0 120 190" width="120" height="190" role="img" aria-label="Pitching point"><rect x="20" y="6" width="80" height="180" fill="#F3ECD8"/><rect x="54" y="6" width="12" height="180" fill="#fff" fill-opacity=".6"/><path d="M55 4V12M60 4V12M65 4V12" stroke="#14202E" stroke-width="2"/><line x1="20" x2="100" y1="24" y2="24" stroke="#fff" stroke-width="2"/><circle cx="${clamp(60 - e.ln * 0.27, 8, 112)}" cy="${10 + e.le * 12}" r="6" fill="${b.w ? COLOR.red : b.four || b.six ? COLOR.gold : COLOR.blue}" stroke="#fff" stroke-width="2"/></svg>`) : '';
  const a = (e.an || 0) * Math.PI / 180, d = Math.min(e.di || 0, 84) / 70 * 72, gw = e.an !== undefined ? safe(`<svg viewBox="0 0 190 190" width="190" height="190" role="img" aria-label="Shot direction"><circle cx="95" cy="95" r="72" fill="#E8F0EA" stroke="#8FB39D" stroke-width="2"/><rect x="92" y="74" width="6" height="21" fill="#DCCFA8"/><line x1="95" y1="95" x2="${95 + Math.sin(a) * d}" y2="${95 - Math.cos(a) * d}" stroke="${COLOR.blue}" stroke-width="2.5"/><circle cx="${95 + Math.sin(a) * d}" cy="${95 - Math.cos(a) * d}" r="5" fill="${b.w ? COLOR.red : COLOR.blue}" stroke="#fff" stroke-width="2"/></svg>`) : '';
  const go = k => { const t = inn.ballsList[n + k]; return t ? t.id : ''; };
  return { title: `Over ${b.label}: ${Commentary.outcome(b)}`, body: html`<p style="font-size:16px;font-weight:560;margin-bottom:14px">${Commentary.ball(D, b)}</p>${e.rv ? html`<p class="note" style="margin:-6px 0 14px">${Commentary.review(D.S, inn, b)}</p>` : ''}<div class="row" style="gap:20px;align-items:flex-start"><dl class="info" style="flex:1 1 300px">${rows.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl><div class="row" style="flex:0 1 auto;gap:14px">${pw}${gw}</div></div>${e.le === undefined && e.an === undefined ? html`<p class="note" style="margin-top:12px">No tracking was recorded for this ball.</p>` : ''}`,
    foot: html`${btn('ball', 'Previous ball', { arg: go(-1), dis: !go(-1) })}${btn('ball', 'Next ball', { arg: go(1), dis: !go(1) })}` };
}

/* ---------- Partnerships ---------- */
Views.partnerships = D => {
  if (!D.allBalls.length) return html`${head('Partnerships')}${noBalls(D)}`;
  const inn = innFor('part.inn', D, true), parts = inn.parts.filter(p => p.balls || p.runs), best = [...parts].sort((a, b) => b.runs - a.runs)[0], all = D.innings.flatMap(i => i.parts.map(p => ({ p, i }))).filter(x => x.p.runs).sort((a, b) => b.p.runs - a.p.runs).slice(0, 8), cur = !inn.closed ? inn.parts[inn.parts.length - 1] : null, need = cur && D.pos.required, pair = p => `${D.player(p.a).short} and ${D.player(p.b).short}`;
  return html`${head('Partnerships', 'Runs, balls and time together for each wicket.')}<div class="filters">${inningsSeg('part.inn', D, inn.no, { balls: true })}</div>
    ${kpis([['Highest stand', best ? best.runs : 0, best ? pair(best) : ''], ['Opening stand', parts[0] ? parts[0].runs : 0, parts[0] ? `${parts[0].balls} balls` : ''], ['Fifty or more', parts.filter(p => p.runs >= 50).length, `of ${parts.length}`], ['Average stand', Fmt.num(Calc.ratio(sum(parts, p => p.runs), inn.wkts), 1), 'runs a wicket'], cur && ['Current stand', cur.runs, `off ${cur.balls} balls`], need && ['Still required', need, `${D.pos.wicketsLeft} wickets left`]])}
    <div class="grid">${Charts.panel('partnerships', { inn: inn.no }, { title: inningsLabel(D, inn, true), sub: 'Bar length is runs; shades show who scored them', cls: 'c7' })}<div class="c5 stack">${panel('Highest stands in the match', table(['Pair', 'Innings', 'Wicket', 'Runs', 'Balls'], all.map(({ p, i }) => [pair(p), inningsLabel(D, i), Fmt.ordinal(p.wicket), html`<strong>${p.runs}${p.unbroken && !i.closed ? '*' : ''}</strong>`, p.balls])), { flush: true })}
      ${panel('By wicket across the match', table(['Wicket', ...D.innings.filter(i => i.parts.length).map(i => inningsLabel(D, i))], Array.from({ length: 10 }, (_, k) => [Fmt.ordinal(k + 1), ...D.innings.filter(i => i.parts.length).map(i => { const l = i.parts.filter(p => p.wicket === k + 1); return l.length ? sum(l, p => p.runs) : '–'; })])), { flush: true })}</div></div>`;
};
