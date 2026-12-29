/* ============================================================
   UI — view state, shared components and small helpers.
   Views are pure functions of (derived match, view state).
   ============================================================ */
const UI = {
  view: 'match-centre', state: {},
  get(k, d) { return k in UI.state ? UI.state[k] : d; },
  set(k, v) { UI.state[k] = v; },
  /** Forget selections that belong to a particular match. */
  forgetMatch() { for (const k of Object.keys(UI.state)) if (!/^(rec|data)\.|^dls\.table$/.test(k)) delete UI.state[k]; },
};
const Views = {};

const FLAGS = {
  eng: '<rect width="60" height="40" fill="#fff"/><path d="M0 20H60M30 0V40" stroke="#C8102E" stroke-width="8"/>',
  rsa: '<rect width="60" height="20" fill="#E03C31"/><rect y="20" width="60" height="20" fill="#001489"/><path d="M0 0 30 20 0 40M30 20H60" fill="none" stroke="#fff" stroke-width="13.4"/><path d="M0 0 30 20 0 40Z" fill="#000"/><path d="M0 3 25.5 20 0 37" fill="none" stroke="#FFB81C" stroke-width="7"/><path d="M0 0 30 20 0 40M28 20H60" fill="none" stroke="#007749" stroke-width="8"/><path d="M0 8.2 17.6 20 0 31.8Z" fill="#000"/>',
};
function flag(team, w = 48) {
  const h = Math.round(w * 2 / 3);
  if (FLAGS[team.flag]) return safe(`<span class="flag"><svg width="${w}" height="${h}" viewBox="0 0 60 40" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Flag of ${escapeHtml(team.name)}">${FLAGS[team.flag]}</svg></span>`);
  return safe(`<span class="flag"><svg width="${w}" height="${h}" viewBox="0 0 60 40" role="img" aria-label="${escapeHtml(team.name)}"><rect width="60" height="40" fill="#426783"/><text x="30" y="27" text-anchor="middle" font-size="18" font-weight="700" fill="#fff">${escapeHtml(team.code)}</text></svg></span>`);
}

const pid2 = (D, pid) => html`<button class="link" data-act="player" data-arg="${pid}">${D.player(pid).name}</button>`;
const score = inn => Fmt.score(inn.runs, inn.wkts, inn.closeReason) + (inn.declared ? 'd' : '');
const bowlFig = b => `${Calc.oversShort(b.balls)}-${b.maidens}-${b.runs}-${b.wkts}`;

/** Chip shown for a delivery everywhere in the product. */
function chipParts(b) {
  if (b.w) return ['wkt', b.total && b.w.k === 'run out' ? `${b.total}W` : 'W'];
  if (b.wd) return ['ext', b.wd > 1 ? `${b.wd}wd` : 'wd'];
  if (b.nb) return ['ext', b.total > b.nb ? `${b.total}nb` : 'nb'];
  if (b.b) return ['ext', `${b.b}b`]; if (b.lb) return ['ext', `${b.lb}lb`];
  if (b.six) return ['six', '6']; if (b.four) return ['four', '4'];
  return b.bat ? ['run', String(b.bat)] : ['dot', '•'];
}
function chip(b, dim) {
  const [c, t] = chipParts(b);
  return html`<button class="ball ${c}" data-act="ball" data-arg="${b.id}" ${safe(dim ? 'style="opacity:.22"' : '')} aria-label="Ball ${b.label}, ${Commentary.outcome(b)}. Open details">${t}</button>`;
}
const chipKey = html`<div class="key"><span><i class="ball dot">•</i>Dot</span><span><i class="ball run">1</i>Runs</span><span><i class="ball four">4</i>Four</span><span><i class="ball six">6</i>Six</span><span><i class="ball ext">wd</i>Extra</span><span><i class="ball wkt">W</i>Wicket</span></div>`;

function seg(key, options, current, small) {
  return html`<div class="seg ${small ? 'small' : ''}" role="group">${options.map(([v, l]) => html`<button data-act="set" data-key="${key}" data-val="${v}" aria-pressed="${String(v) === String(current) ? 'true' : 'false'}">${l}</button>`)}</div>`;
}
function pick(key, label, options, current, id = key.replace(/\W/g, '-')) {
  return html`<label class="field"><span>${label}</span><select id="${id}" data-bind="${key}">${options.map(([v, l, dis]) => html`<option value="${v}" ${safe(String(v) === String(current ?? '') ? 'selected' : '')} ${safe(dis ? 'disabled' : '')}>${l}</option>`)}</select></label>`;
}
const inningsSeg = (key, D, current, { all = false, balls = false } = {}) => {
  const list = D.innings.filter(i => !balls || i.ballsList.length);
  return seg(key, [...(all ? [['', 'All innings']] : []), ...list.map(i => [i.no, inningsLabel(D, i)])], current);
};
/** Innings chosen for a view, falling back to one that has data. */
function innFor(key, D, needBalls) {
  const list = D.innings.filter(i => !needBalls || i.ballsList.length), want = +UI.get(key, 0);
  return list.find(i => i.no === want) || [...list].reverse().find(i => i.balls > 0) || list[list.length - 1] || null;
}
function table(head, rows, { left = 1, cls = '', foot = null, now = null } = {}) {
  const cell = (tag, v, i) => html`${safe(`<${tag}${i < left ? ' class="l"' : ''}>`)}${v}${safe(`</${tag}>`)}`;
  return html`<div class="scroll"><table class="t ${cls}"><thead><tr>${head.map((h, i) => cell('th', h, i))}</tr></thead><tbody>${rows.map((r, n) => html`<tr class="${now && now(n) ? 'now' : ''}">${r.map((v, i) => cell('td', v, i))}</tr>`)}</tbody>${foot ? html`<tfoot><tr>${foot.map((v, i) => cell('td', v, i))}</tr></tfoot>` : ''}</table></div>`;
}
const panel = (title, body, { sub = '', end = '', cls = '', flush = false } = {}) => html`<section class="panel ${cls}"><header><h2>${title}</h2>${sub ? html`<p>${sub}</p>` : ''}${end ? html`<div class="end">${end}</div>` : ''}</header><div class="body ${flush ? 'flush' : ''}">${body}</div></section>`;
const kpis = list => html`<dl class="kpis panel">${list.filter(Boolean).map(([l, v, s]) => html`<div class="kpi"><dt>${l}</dt><dd>${v}${s ? html` <small>${s}</small>` : ''}</dd></div>`)}</dl>`;
const head = (title, sub, tools) => html`<div class="page-head"><div><h1>${title}</h1>${sub ? html`<p>${sub}</p>` : ''}</div>${tools ? html`<div class="tools">${tools}</div>` : ''}</div>`;
const empty = (title, text, action) => html`<div class="panel"><div class="empty"><b>${title}</b>${text}${action ? html`<div style="margin-top:12px">${action}</div>` : ''}</div></div>`;
const btn = (act, label, { arg = '', cls = '', dis = false, id = '' } = {}) => html`<button class="btn ${cls}" data-act="${act}" data-arg="${arg}" ${safe(dis ? 'disabled' : '')} ${safe(id ? `id="${id}"` : '')}>${label}</button>`;
const noBalls = D => empty('No ball-by-ball data', D.innings.length ? 'This match was imported as a scorecard, so there are no deliveries to analyse.' : 'Start an innings in Score entry to begin.', btn('go', 'Open Score entry', { arg: 'score-entry' }));

const DEMO_NOTE = 'Demonstration data. Players, ground, officials and events are invented.';

/** "Day 4, morning session" or the interval in force. */
function dayText(D) {
  const S = D.S; if (!D.pos.isTest) return S.onBreak || (D.result ? 'Complete' : 'In play');
  if (D.result) return `Finished on day ${S.day}`;
  return S.onBreak ? `${S.onBreak}, day ${S.day}` : S.session ? `Day ${S.day}, ${S.session.name.toLowerCase()} session` : `Day ${S.day}`;
}
function firstInningsText(D) {
  if (D.innings.length < 2 || !D.innings[1].closed || D.S.fmt.innings < 4) return '';
  const l = D.pos.firstLead; return l === 0 ? 'First-innings scores were level.' : `${D.team(D.pos.firstLeadTeam).name} led by ${Fmt.plural(Math.abs(l), 'run')} after the first innings.`;
}
const lastOvers = (D, n) => D.cur ? D.cur.overs.slice(-n).reverse() : [];

/* ---------- Sticky score strip ---------- */
function stripView(D) {
  if (!D.cur) return html`<div class="team"><b>${D.match.meta.teams.map(t => D.team(t).code).join(' v ')}</b></div><div class="state">Match not started</div>`;
  const c = D.cur, S = D.S, live = !c.closed && !D.result;
  const line = t => { const inns = D.innings.filter(i => i.bat === t), T = D.team(t); return html`<div class="team">${flag(T, 27)}<i>${T.code}</i>${inns.length ? inns.map((i, k) => html`${k ? html`<i>&amp;</i>` : ''}<b>${score(i)}</b>`) : html`<i>Yet to bat</i>`}${inns.includes(c) && !c.closed ? html`<i>(${Calc.overs(c.balls)})</i>` : ''}</div>`; };
  const b = p => { const x = p && c.batting.get(p); return x ? html`<b>${D.player(p).short}${p === S.ends.s ? '*' : ''}</b> ${x.runs} (${x.balls})` : ''; };
  const bw = S.bowler || S.lastOverBowler, w = bw && c.bowling.get(bw), recent = c.ballsList.slice(-6);
  return html`${D.match.meta.teams.map(line)}<div class="state">${D.headline}</div>
    ${live && S.ends.s && S.ends.n ? html`<div class="who">${b(S.ends.s)}</div><div class="who">${b(S.ends.n)}</div>` : ''}${live && w ? html`<div class="who"><b>${D.player(bw).short}</b> ${bowlFig(w)}</div>` : ''}
    ${recent.length && live ? html`<div class="balls">${recent.map(x => { const [k, t] = chipParts(x); return html`<span class="ball ${k}">${t}</span>`; })}</div>` : ''}`;
}
