/* ============================================================
   APP — routing, rendering, dialogs and user actions.
   Actions build events and hand them to Store.commit(); nothing
   here calculates a cricket figure.
   ============================================================ */
const NAV = [
  ['Match', [['match-centre', 'Match Centre'], ['live-scoreboard', 'Live Scoreboard'], ['full-scorecard', 'Full Scorecard'], ['commentary', 'Commentary'], ['ball-by-ball', 'Ball-by-Ball'], ['partnerships', 'Partnerships']]],
  ['Analysis', [['player-statistics', 'Player Statistics'], ['bowling-analysis', 'Bowling Analysis'], ['wagon-wheels', 'Wagon Wheels'], ['pitch-maps', 'Pitch Maps'], ['session-analysis', 'Session Analysis'], ['match-graphs', 'Match Graphs'], ['team-comparison', 'Team Comparison']]],
  ['Records', [['series-statistics', 'Series Statistics'], ['historical-records', 'Historical Records']]],
  ['Format desks', [['test-match-desk', 'Test Match Desk'], ['limited-overs-desk', 'Limited-overs Desk']]],
  ['Operations', [['score-entry', 'Score Entry'], ['data-integration', 'Data and Integration']]],
];
const VIEW_NAMES = Object.fromEntries(NAV.flatMap(([, l]) => l));
const $ = id => document.getElementById(id);

const App = {
  playing: false, imported: null, feedTimer: 0, feedMatch: null,
  providers: { http: new Adapters.HttpProvider(), file: new Adapters.FileProvider() },
  _frame: 0, _view: null, _tick: 0,

  /* ---------- Rendering ---------- */
  render() { if (!App._frame) App._frame = requestAnimationFrame(() => { App._frame = 0; App.draw(); }); },
  draw() {
    const D = Store.D, main = $('view'), same = App._view === UI.view, keep = same ? App.snapshot(main) : null;
    let out; try { out = Views[UI.view](D); } catch (e) { console.error(e); out = empty('This page could not be shown', `Something went wrong while drawing it: ${e.message}`, btn('go', 'Go to Match Centre', { arg: 'match-centre' })); }
    main.innerHTML = out.toString(); App._view = UI.view;
    Charts.hideTip(); Charts.mount(main);
    $('strip').innerHTML = stripView(D).toString();
    if (keep) App.restore(main, keep); else scrollTo(0, 0);
    App.chrome(D);
  },
  /** Parts of the frame that depend on the match or the route. */
  chrome(D) {
    const m = D.match, sel = $('match-select'), src = { demo: ['demo', 'Demonstration', 'Not live data'], manual: ['grey', 'Manual scoring', 'Scored on this device'], import: ['grey', 'Imported file', 'Not live data'], provider: ['good', 'Data feed', App.providers.http.updated && App.feedMatch === m.id ? `Updated ${Fmt.time(App.providers.http.updated)}` : 'Not refreshing'] }[m.source] || ['grey', 'Unknown source', ''];
    sel.innerHTML = Store.list().map(x => html`<option value="${x.id}" ${safe(x.id === m.id ? 'selected' : '')}>${x.meta.teams.map(t => x.teams[t].code).join(' v ')}, ${x.meta.matchNo}, ${x.meta.competition}</option>`).join('');
    $('source').innerHTML = html`<span class="txt">${src[2]}</span><span class="badge ${src[0]}">${src[1]}</span>`.s;
    document.querySelectorAll('[data-nav]').forEach(a => a.dataset.nav === UI.view ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
    document.title = `${D.cur ? `${D.team(D.cur.bat).code} ${score(D.cur)} – ` : ''}${VIEW_NAMES[UI.view]} – UltraCricket`;
  },
  /** Focus, scroll positions, open sections and unsaved text survive a redraw. */
  snapshot(main) {
    main.querySelectorAll('details[data-act-toggle]').forEach(x => UI.set(x.dataset.actToggle, x.open ? '1' : ''));      // the toggle event can arrive after this redraw
    const a = document.activeElement, inside = main.contains(a) ? a : null, d = inside?.dataset || {};
    return { id: inside?.id, match: inside && !inside.id && d.act ? [d.act, d.arg, d.key, d.val] : null, sel: inside && 'selectionStart' in inside ? (() => { try { return [inside.selectionStart, inside.selectionEnd]; } catch { return null; } })() : null,
      scroll: [...main.querySelectorAll('.scroll, .seg, [style*="overflow"]')].map(x => [x.scrollLeft, x.scrollTop]), open: [...main.querySelectorAll('details')].map(x => x.open),
      text: [...main.querySelectorAll('textarea[id]:not([data-bind]), input[id]:not([data-bind]):not([type=range]):not([type=file])')].map(x => [x.id, x.value]) };
  },
  restore(main, k) {
    const boxes = main.querySelectorAll('.scroll, .seg, [style*="overflow"]'); if (boxes.length === k.scroll.length) boxes.forEach((x, i) => { [x.scrollLeft, x.scrollTop] = k.scroll[i]; });
    const det = main.querySelectorAll('details'); if (det.length === k.open.length) det.forEach((x, i) => { if (!x.dataset.actToggle) x.open = k.open[i]; });
    k.text.forEach(([id, v]) => { const x = $(id); if (x && v) x.value = v; });
    if (document.querySelector('dialog[open]')) return;
    const el = k.id ? $(k.id) : k.match ? [...main.querySelectorAll('[data-act]')].find(x => ['act', 'arg', 'key', 'val'].every((n, i) => x.dataset[n] === k.match[i])) : null;
    if (el && !el.disabled) { el.focus({ preventScroll: true }); if (k.sel && k.sel[0] !== null) try { el.setSelectionRange(...k.sel); } catch { /* not a text field */ } }
  },

  /* ---------- Routing ---------- */
  route() {
    const id = location.hash.slice(1), view = Views[id] ? id : 'match-centre', moved = view !== UI.view; UI.view = view; App.menu(false);
    App.draw(); if (moved) $('view').focus({ preventScroll: true });
  },
  go(id) { if (location.hash === '#' + id) App.route(); else location.hash = id; },
  menu(on) { document.body.classList.toggle('nav-open', on); $('menu-btn').setAttribute('aria-expanded', String(on)); if (on) document.querySelector('.side a[aria-current], .side a')?.focus(); },

  /* ---------- Dialogs and messages ---------- */
  dialog({ title, body, foot = '' }) {
    const d = $('dlg'); d.innerHTML = html`<div class="dlg-h"><h2 id="dlg-title">${title}</h2><button type="button" data-act="dlg-close" aria-label="Close">×</button></div><div class="dlg-b">${body}</div>${foot ? html`<div class="dlg-f">${foot}</div>` : ''}`.s;
    if (!d.open) d.showModal();
  },
  close() { const d = $('dlg'); if (d.open) d.close(); },
  confirm(title, text, label, fn, danger) { App._ok = fn; App.dialog({ title, body: html`<p>${text}</p>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('dlg-ok', label, { cls: danger ? 'danger' : 'primary' })}` }); },
  toast(text, bad) { const t = $('toast'); t.textContent = text; t.className = 'on' + (bad ? ' bad' : ''); clearTimeout(App._t); App._t = setTimeout(() => { t.className = ''; }, bad ? 5200 : 2800); },
  say(text) { $('live').textContent = text; },

  /** Commits events and reports a refusal in words the scorer can act on. */
  commit(events, action, detail, quiet) {
    const r = Store.commit(events, action, detail);
    if (!r.ok) App.toast(r.message, true); else { if (!quiet) App.toast(r.message || action); App.say(`${action}. ${Store.D.headline}`); }
    return r.ok;
  },

  /* ---------- Demonstration replay ---------- */
  play(on) { clearInterval(App._tick); App.playing = on; if (on) App._tick = setInterval(() => { if (!document.hidden && !$('dlg').open && !Store.step()) App.play(false); }, 1100); App.render(); },
};

/* ---------- Scoring helpers ---------- */
const ballDetail = D => { const b = D.allBalls[D.allBalls.length - 1]; return `${D.team(D.innings[b.inn - 1].bat).code} ${b.label}, ${Commentary.outcome(b).toLowerCase()} — ${D.player(b.bowler).short} to ${D.player(b.striker).short}. ${b.scoreAfter}/${b.wktsAfter}`; };
Object.assign(Entry, {
  /** The session of play that follows the current position. */
  nextSession(S) {
    if (S.session) return { t: 'session', day: S.day, s: S.session.name };
    const last = S.sessions[S.sessions.length - 1], start = S.match.meta.start ?? 660; if (!last) return { t: 'session', day: 1, s: 'Morning', m: start };
    const at = { Morning: ['Afternoon', start + 160], Afternoon: ['Evening', start + 300] }[last.name];
    return S.onBreak === 'Stumps' || !at ? { t: 'session', day: S.day + 1, s: 'Morning', m: start } : { t: 'session', day: S.day, s: at[0], m: at[1] };
  },
  resume(S) { return S.match.meta.format === 'TEST' && (S.onBreak || !S.session) ? [Entry.nextSession(S)] : []; },
  record(ev, next) {
    const D = Store.D; if (!App.commit([...Entry.resume(D.S), ev], ev.w ? 'Wicket' : 'Delivery', ballDetail, true)) return false;
    Entry.clear(); const N = Store.D, c = N.cur;
    if (next && !c.closed && !N.result && (!N.S.ends.s || !N.S.ends.n) && N.api.eligible().includes(next)) App.commit([{ t: 'bat', p: next }], 'New batter', N.player(next).name, true);
    return true;
  },
  /** Generator for Store.commit: plays on until `until` is satisfied. */
  simulator(until) {
    const r = Simulate.rng((Date.now() ^ Store.match.events.length * 7919) >>> 0), from = Store.D.cur.overs.length, no = Store.D.cur.no; let balls = 0;
    return api => {
      const S = api.S, test = S.match.meta.format === 'TEST';
      if (S.cur.no !== no || S.cur.closed || S.result || balls > 1500) return null;
      if (until === 'ball' && balls && S.ends.s && S.ends.n) return null;
      if (until === 'over' && balls && !S.over && S.ends.s && S.ends.n) return null;
      if (test && !S.over && S.session && !S.onBreak && S.session.balls >= (S.match.meta.oversPerDay || 90) * 2) return { t: 'break', k: { Morning: 'Lunch', Afternoon: 'Tea' }[S.session.name] || 'Stumps' };
      if (test && S.onBreak === 'Stumps' && S.day >= (S.match.meta.days || 5)) return { t: 'result', k: 'draw' };
      if (test && (S.onBreak || !S.session)) return Entry.nextSession(S);
      const ev = Simulate.nextEvent(api, r); if (ev?.t === 'ball') { balls++; ev.sim = 1; } return ev;
    };
  },
});

/* ---------- Wicket dialog ---------- */
const Wicket = {
  open() { const D = Store.D, kinds = Wicket.kinds(D); Wicket.v = { k: kinds.includes('caught') ? 'caught' : kinds[0], out: D.S.ends.s, f: '', f2: '', runs: 0, end: '', next: D.api.eligible().find(p => !D.cur.batting.has(p)) || D.api.eligible()[0] || '' }; Wicket.draw(); },
  kinds(D) { const mod = UI.get('sc.mod'), all = ['bowled', 'caught', 'lbw', 'run out', 'stumped', 'hit wicket', 'obstructing the field', 'hit the ball twice']; return all.filter(k => (mod !== 'wd' || LEGAL_ON_WIDE.includes(k)) && (!(mod === 'nb' || D.S.freeHit) || LEGAL_ON_NOBALL.includes(k)) && (!(mod === 'b' || mod === 'lb') || ['run out', 'obstructing the field'].includes(k))); },
  /** Runs can only be completed when the wicket falls while running. */
  running: k => ['run out', 'obstructing the field'].includes(k),
  draw() {
    const D = Store.D, v = Wicket.v, S = D.S, mod = UI.get('sc.mod'), nm = p => D.player(p).name, field = D.team(D.cur.bowl).players, kinds = Wicket.kinds(D), run = Wicket.running(v.k), sel = (k, label, opts) => html`<label class="field"><span>${label}</span><select id="wk-${k}" data-wk="${k}">${opts.map(([a, b]) => html`<option value="${a}" ${safe(String(a) === String(v[k]) ? 'selected' : '')}>${b}</option>`)}</select></label>`;
    const names = field.map(p => [p, nm(p)]), kp = D.team(D.cur.bowl).keeper, more = D.api.eligible(), last = D.cur.wkts >= 9;
    App.dialog({ title: `Wicket: ${D.player(S.bowler).short} to ${D.player(S.ends.s).short}`, body: html`${mod || S.freeHit ? html`<p class="prompt">${mod ? `This ball is recorded as ${{ wd: 'a wide', nb: 'a no-ball', b: 'byes', lb: 'leg byes' }[mod]}` : 'This is a free hit'}, so only the dismissals the laws allow are listed.</p>` : ''}
      <div class="form">${sel('k', 'How out', kinds.map(k => [k, k === 'lbw' ? 'Leg before wicket' : k[0].toUpperCase() + k.slice(1)]))}
      ${run ? sel('out', 'Batter out', [[S.ends.s, `${nm(S.ends.s)} (striker)`], [S.ends.n, `${nm(S.ends.n)} (non-striker)`]]) : ''}
      ${v.k === 'caught' ? sel('f', 'Caught by', [['', 'Choose a fielder'], ...names.map(([p, n]) => [p, p === S.bowler ? `${n} (caught and bowled)` : p === kp ? `${n} (wicketkeeper)` : n])]) : v.k === 'stumped' ? sel('f', 'Stumped by', names.map(([p, n]) => [p, p === kp ? `${n} (wicketkeeper)` : n])) : v.k === 'run out' ? html`${sel('f', 'Run out by', [['', 'Choose a fielder'], ...names])}${sel('f2', 'Assisted by', [['', 'Nobody'], ...names.filter(x => x[0] !== v.f)])}` : ''}
      ${run ? html`${sel('runs', mod === 'wd' ? 'Further runs completed' : 'Runs completed', [0, 1, 2, 3].map(n => [n, n]))}${sel('end', 'Wicket put down at', [['', 'Work it out from the runs'], ['s', 'The striker’s end after the runs'], ['n', 'The other end']])}` : ''}
      ${more.length > 0 && !last ? sel('next', 'Next batter', more.map(p => [p, nm(p)])) : ''}</div>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('wicket-ok', 'Record wicket', { cls: 'danger', dis: ['caught', 'run out'].includes(v.k) && !v.f })}` });
  },
  change(k, value) { const v = Wicket.v; v[k] = value; if (k === 'k') { const D = Store.D; v.f = value === 'stumped' ? D.team(D.cur.bowl).keeper || D.team(D.cur.bowl).players[0] : ''; v.f2 = ''; v.out = D.S.ends.s; v.runs = 0; v.end = ''; } Wicket.draw(); $('wk-' + k)?.focus(); },
  save() {
    const v = Wicket.v, run = Wicket.running(v.k), was = UI.get('sc.run'); UI.set('sc.run', '1');
    const w = { k: v.k, out: run ? v.out : Store.D.S.ends.s }; if (v.f) w.f = v.f; if (v.f2) w.f2 = v.f2; if (run && v.end) w.end = v.end;
    const ev = Entry.build(run ? +v.runs : 0); delete ev.bd; delete ev.drop; ev.w = w; if (was) UI.set('sc.run', was); else UI.set('sc.run', '');
    if (Entry.record(ev, v.next)) App.close();
  },
};

/* ---------- New match ---------- */
const NewMatch = {
  squad: t => DEMO_DATA.teams[t].players.map(p => { const x = DEMO_DATA.players[p], T = DEMO_DATA.teams[t]; return [x.name, x.bat, x.bowl, T.captain === p ? 'captain' : '', T.keeper === p ? 'keeper' : ''].filter(Boolean).join(', '); }).join('\n'),
  open() {
    const f = (id, label, value = '', attr = '') => html`<label class="field"><span>${label}</span><input id="nm-${id}" value="${value}" ${safe(attr)}></label>`, today = new Date().toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
    App.dialog({ title: 'New match', body: html`<div class="form"><label class="field"><span>Format</span><select id="nm-format">${[['T20', 'T20'], ['ODI', 'One-day'], ['TEST', 'Test or multi-day']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select></label>${f('overs', 'Overs an innings', '20', 'type="number" min="1" max="50"')}${f('days', 'Scheduled days (multi-day)', '5', 'type="number" min="1" max="5" disabled')}${f('comp', 'Competition', '')}${f('no', 'Match', 'Match 1')}${f('dates', 'Date', today)}${f('venue', 'Ground')}${f('city', 'Town or city')}${f('t1', 'First team')}${f('t2', 'Second team')}<label class="field"><span>Toss won by</span><select id="nm-toss"><option value="0">First team</option><option value="1">Second team</option></select></label><label class="field"><span>And chose to</span><select id="nm-dec"><option value="bat">bat</option><option value="bowl">bowl</option></select></label>
      ${['First', 'Second'].map((n, i) => html`<label class="field" style="grid-column:span 1"><span>${n} team players, one a line</span><textarea id="nm-p${i + 1}" style="min-height:190px" placeholder="Name, LHB, Right-arm fast-medium, captain"></textarea></label>`)}</div><p class="note" style="margin-top:10px">Only the name is needed. You can add RHB or LHB, a bowling style, captain and keeper after commas.</p><div class="row" style="margin-top:10px">${btn('nm-fill', 'Use numbered players', { arg: 'numbers', cls: 'small' })}${btn('nm-fill', 'Use the demonstration squads', { arg: 'demo', cls: 'small' })}</div><div id="nm-error" role="alert"></div>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('nm-create', 'Create match', { cls: 'primary' })}` });
  },
  format() { const f = $('nm-format').value; $('nm-overs').disabled = f === 'TEST'; $('nm-days').disabled = f !== 'TEST'; if (f !== 'TEST') $('nm-overs').value = FORMATS[f].overs; },
  fill(kind) {
    for (const i of [1, 2]) { const t = ['ENG', 'RSA'][i - 1]; if (kind === 'demo') $('nm-p' + i).value = NewMatch.squad(t); else { const n = $('nm-t' + i).value.trim() || ['Home', 'Away'][i - 1]; $('nm-p' + i).value = Array.from({ length: 11 }, (_, k) => `${n} ${k + 1}`).join('\n'); } if (!$('nm-t' + i).value.trim()) $('nm-t' + i).value = kind === 'demo' ? `${DEMO_DATA.teams[t].name} (sample)` : ['Home', 'Away'][i - 1]; }
  },
  create() {
    const v = id => $('nm-' + id).value.trim(), format = v('format'), problems = [], players = {}, teams = {}, names = [v('t1'), v('t2')];
    if (!names[0] || !names[1]) problems.push('Name both teams.'); else if (names[0].toLowerCase() === names[1].toLowerCase()) problems.push('The two teams need different names.');
    const code = (n, other) => { const w = n.replace(/[^\p{L}\p{N} ]/gu, '').split(/\s+/).filter(Boolean); let c = (w.length > 1 ? w.map(x => x[0]).join('') : (w[0] || 'T')).slice(0, 3).toUpperCase(); if (c.length < 3 && w[0]) c = w[0].slice(0, 3).toUpperCase(); return c === other ? c.slice(0, 2) + '2' : c; };
    const c1 = code(names[0]), codes = [c1, code(names[1], c1)];
    [1, 2].forEach(i => {
      const list = v('p' + i).split('\n').map(x => x.trim()).filter(Boolean), T = teams['T' + i] = { id: 'T' + i, name: names[i - 1], code: codes[i - 1], players: [] }; if (list.length < 2 || list.length > 16) problems.push(`${names[i - 1] || `Team ${i}`}: enter between 2 and 16 players (11 is usual).`);
      const seen = new Set(); list.forEach((line, k) => { const [name, ...rest] = line.split(',').map(x => x.trim()), id = `T${i}P${k + 1}`, p = players[id] = { id, name: name.slice(0, 60), bat: 'RHB' }; if (seen.has(name.toLowerCase())) problems.push(`${names[i - 1]}: ${name} is listed twice.`); seen.add(name.toLowerCase());
        const parts = name.split(/\s+/); p.short = parts.length > 1 && !/^\d+$/.test(parts[parts.length - 1]) ? parts.slice(1).join(' ') : name;
        for (const x of rest) if (/^[LR]HB$/i.test(x)) p.bat = x.toUpperCase(); else if (/^(c|captain)$/i.test(x)) T.captain = id; else if (/^(wk|keeper|wicketkeeper)$/i.test(x)) T.keeper = id; else if (x) p.bowl = x.slice(0, 50); T.players.push(id); });
    });
    const overs = +v('overs'); if (format !== 'TEST' && !(Number.isInteger(overs) && overs >= 1 && overs <= FORMATS[format].overs)) problems.push(`Overs must be a whole number from 1 to ${FORMATS[format].overs}.`);
    if (problems.length) { $('nm-error').innerHTML = html`<div class="problem"><b>Please check</b><ul>${problems.map(p => html`<li>${p}</li>`)}</ul></div>`.s; $('nm-error').scrollIntoView({ block: 'nearest' }); return; }
    const meta = { teams: ['T1', 'T2'], format, competition: v('comp') || 'Friendly', matchNo: v('no') || 'Match', venue: v('venue') || 'Ground not given', city: v('city'), country: '', dates: v('dates'), year: new Date().getFullYear(), toss: { winner: 'T' + (+v('toss') + 1), decision: v('dec') }, officials: {} };
    if (format === 'TEST') Object.assign(meta, { days: clamp(+v('days') || 5, 1, 5), oversPerDay: 90, changeOvers: 2, start: 660, close: 1080 }); else meta.overs = overs;
    UI.forgetMatch(); Store.add({ id: uid('m'), source: 'manual', meta, teams, players, events: [] }, 'Match created'); UI.set('sc.bat', meta.toss.decision === 'bat' ? meta.toss.winner : meta.toss.winner === 'T1' ? 'T2' : 'T1'); App.close(); App.go('score-entry');
  },
};

/* ---------- Export ---------- */
const Export = {
  open(kind) {
    const D = Store.D, m = D.match, base = `${m.teams[m.meta.teams[0]].code}-${m.teams[m.meta.teams[1]].code}-${m.meta.matchNo}`.toLowerCase().replace(/[^a-z0-9]+/g, '-'), [name, type, text] = { json: [`${base}.json`, 'application/json', () => Adapters.toJson(m)], balls: [`${base}-deliveries.csv`, 'text/csv', () => Adapters.ballsCsv(D)], card: [`${base}-scorecard.csv`, 'text/csv', () => Adapters.scorecardCsv(D)] }[kind];
    Export.file = { name, type, text: text() }; const kb = Export.file.text.length / 1024;
    App.dialog({ title: `Export ${name}`, body: html`<p class="muted" style="margin-bottom:8px">${Export.file.text.split('\n').length.toLocaleString('en-GB')} lines, ${kb < 1024 ? `${Math.ceil(kb)} KB` : `${(kb / 1024).toFixed(1)} MB`}.${Export.blocked ? ' Files cannot be saved here, so copy the text instead.' : ''}</p><label class="field"><span class="sr">File contents</span><textarea id="export-text" readonly style="min-height:260px;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;white-space:pre">${Export.file.text}</textarea></label>`, foot: html`${btn('export-copy', 'Copy')}${Export.blocked ? '' : btn('export-save', 'Download', { cls: 'primary' })}` });
  },
  /** In the claude.ai viewer, files are saved through the host; `null` means it cannot save them. Elsewhere this stays undefined. */
  host: undefined,
  async connect() { if (!window.claude?.use) return; Export.host = window.claude.use('downloads').catch(() => null); if (!await Export.host) { Export.blocked = true; $('dlg').querySelector('[data-act="export-save"]')?.remove(); } },
  async save() {
    const f = Export.file, text = f.type === 'text/csv' ? '\ufeff' + f.text : f.text;
    if (Export.host) {
      const h = await Export.host; if (!h) return App.toast('Files cannot be saved here. Copy the text instead.', true);
      try { await h.save({ filename: f.name, data: text }); App.toast(`${f.name} saved`); } catch (e) { App.toast(e?.code === 'declined' ? 'Not saved' : 'The file could not be saved here. Copy the text instead.', true); }
      return;
    }
    const a = document.createElement('a'), url = URL.createObjectURL(new Blob([text], { type: f.type + ';charset=utf-8' })); a.href = url; a.download = f.name; document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 4000); App.toast(`${f.name} sent to your downloads`);
  },
  async copy() { const t = $('export-text'); try { await navigator.clipboard.writeText(Export.file.text); } catch { t.focus(); t.select(); if (!document.execCommand('copy')) return App.toast('Press Ctrl or ⌘ and C to copy the selected text', true); } App.toast('Copied'); },
};

/* ---------- Data in ---------- */
const Intake = {
  async file(options) {
    const p = App.providers.file, job = p.load(options); App.render();
    try { const res = await job; App.imported = res; UI.forgetMatch(); Store.add(res.match, 'Match imported'); App.toast(`${res.kind} imported and opened`); } catch { App.toast(p.error.message, true); App.render(); }
  },
  async feed(auto) {
    const p = App.providers.http, S = Store.settings, get = (k, d) => UI.get('data.' + k, d); if (p.status === 'loading') return;
    if (!auto) { Object.assign(S, { url: get('url', S.url).trim(), header: get('header', S.header).trim(), every: +get('every', S.every) }); Store.saveSettings(); }
    const job = p.load({ url: S.url, header: S.header, key: get('key', '') }); App.render();
    try { const res = await job; if (App.feedMatch && Store.list().some(m => m.id === App.feedMatch)) Store.replace(App.feedMatch, res.match); else { UI.forgetMatch(); Store.add({ ...res.match, source: 'provider' }, 'Feed connected'); App.feedMatch = Store.match.id; } if (!auto) App.toast('Feed loaded'); }
    catch { if (!auto) App.toast(p.error.message, true); App.render(); }
    clearTimeout(App.feedTimer); App.feedTimer = S.every && App.feedMatch ? setTimeout(() => Intake.feed(true), S.every * 1000) : 0;
  },
  stop() { clearTimeout(App.feedTimer); App.feedTimer = 0; App.feedMatch = null; const p = App.providers.http; Object.assign(p, { status: 'idle', error: null, updated: null }); UI.set('data.key', ''); App.toast('Feed disconnected. The key has been forgotten.'); App.render(); },
  /** Resource table: overs left, then the percentage for 0 to 9 wickets lost. */
  table(text) {
    const rows = Adapters.parseCsv(text).filter(r => r.some(x => x.trim())), out = {}, bad = m => { throw new Error(m); }; if (rows.length && Number.isNaN(Number(rows[0][0]))) rows.shift(); if (!rows.length) bad('Paste the table first.');
    rows.forEach((r, i) => { const n = r.map(x => Number(x)); if (n.length !== 11 || n.some(x => !Number.isFinite(x))) bad(`Row ${i + 1} needs 11 numbers.`); const [o, ...p] = n; if (!Number.isInteger(o) || o < 0 || o > 50) bad(`Row ${i + 1}: overs left must be a whole number from 0 to 50.`); if (p.some((x, k) => x < 0 || x > 100 || (k && x > p[k - 1]))) bad(`Row ${i + 1}: percentages must lie between 0 and 100 and fall as wickets are lost.`); out[o] = p; });
    const keys = Object.keys(out).map(Number).sort((a, b) => a - b); for (let i = 1; i < keys.length; i++) if (out[keys[i]][0] < out[keys[i - 1]][0]) bad('Resources must rise with overs left.'); return out;
  },
};

/* ---------- Actions ---------- */
const nameList = (id, label, list, D) => html`<label class="field"><span>${label}</span><select id="${id}">${list.map(p => html`<option value="${p}">${D.player(p).name}</option>`)}</select></label>`;
const Actions = {
  go: id => App.go(id), menu: () => App.menu(!document.body.classList.contains('nav-open')), 'menu-close': () => App.menu(false),
  set: (_, el) => { UI.set(el.dataset.key, el.dataset.val); App.render(); },
  toggle: (_, el) => { const { key, val } = el.dataset; UI.set(key, UI.get(key) === val ? '' : val); App.render(); },
  more: k => { UI.set(k, UI.get(k, 60) + 60); App.render(); },
  'clear-ns': ns => { for (const k of Object.keys(UI.state)) if (k.startsWith(ns + '.')) delete UI.state[k]; App.render(); },
  'graph-inn': n => { const off = UI.get('gr.off', []); UI.set('gr.off', off.includes(+n) ? off.filter(x => x !== +n) : [...off, +n]); App.render(); },
  'chart-view': (k, el) => { Charts.setTable(k, el.dataset.val === '1'); App.render(); },
  player: pid => { UI.set('pl.id', pid); App.close(); App.go('player-statistics'); },
  card: n => { UI.set('card.inn', +n); App.go('full-scorecard'); },
  wheel: a => { const [inn, pid] = a.split(':'); UI.set('ww.inn', +inn); UI.set('ww.batter', pid); App.go('wagon-wheels'); },
  ball: id => { const d = ballDialog(Store.D, id); if (d) App.dialog(d); },
  match: id => { if (id === Store.match.id) return; App.play(false); UI.forgetMatch(); Store.select(id); App.toast(`${Store.match.meta.matchNo}, ${Store.match.meta.competition}`); },
  fullscreen: () => { if (document.fullscreenElement) document.exitFullscreen(); else $('view').requestFullscreen().catch(() => App.toast('Full screen is not available here', true)); },
  'dlg-close': () => App.close(), 'dlg-ok': () => { App.close(); App._ok?.(); },

  /* Demonstration */
  seek: n => { App.play(false); Store.seek(+n); },
  'replay-play': () => App.play(!App.playing), 'replay-step': () => { App.play(false); Store.step(); },
  'demo-reset': id => { const m = Store.list().find(x => x.id === (id || Store.match.id)); App.confirm('Restore the demonstration', 'This removes everything you have scored in this sample match and returns it to its original position.', 'Restore', () => { App.play(false); UI.forgetMatch(); Store.reset(m.id); App.toast('Demonstration restored'); }); },

  /* Scoring */
  mod: k => { UI.set('sc.mod', UI.get('sc.mod') === k ? '' : k); App.render(); },
  run: n => Entry.record(Entry.build(+n)),
  wicket: () => Wicket.open(), 'wicket-ok': () => Wicket.save(),
  undo: () => { App.play(false); const r = Store.undoDelivery(); App.toast(r.message, !r.ok); App.say(r.message); },
  'undo-action': () => { const r = Store.undoAction(); App.toast(r.message, !r.ok); },
  swap: () => App.commit([{ t: 'swap' }], 'Ends changed', D => `${D.player(D.S.ends.s).name} is on strike`),
  'end-over': () => App.confirm('End this over early', `Only ${Store.D.S.over.legal} legal balls have been bowled. Do this only if the umpire miscounted.`, 'End over', () => App.commit([{ t: 'endover' }], 'Over ended early', D => `After ${Calc.overs(D.cur.balls)} overs`)),
  'send-batter': p => App.commit([{ t: 'bat', p }], 'New batter', D => D.player(p).name),
  'set-bowler': p => App.commit([...Entry.resume(Store.D.S), { t: 'bowler', p }], 'Bowler', D => `${D.player(p).name} to bowl over ${D.cur.overs.length + 1}`, true),
  'start-innings': a => { const [bat, s, n, b] = a.split('|'), D = Store.D; if (App.commit([...Entry.resume(D.S), { t: 'innings', bat }, { t: 'bat', p: s }, { t: 'bat', p: n }, { t: 'bowler', p: b }], 'Innings started', D => `${D.team(bat).name}: ${D.player(s).short} and ${D.player(n).short}, ${D.player(b).short} to bowl`)) for (const k of ['bat', 'o1', 'o2', 'ob']) delete UI.state['sc.' + k]; },
  'end-innings': why => { const D = Store.D, T = D.team(D.cur.bat).name; App.confirm(why === 'declared' ? `${T} declare` : 'End the innings', `The innings closes at ${score(D.cur)} after ${Calc.overs(D.cur.balls)} overs.`, why === 'declared' ? 'Declare' : 'End innings', () => App.commit([{ t: 'close', why }], why === 'declared' ? 'Declaration' : 'Innings closed', d => `${T} ${score(d.cur)}`)); },
  'new-ball': () => App.commit([{ t: 'newball' }], 'New ball', D => `Taken after ${Calc.oversShort(D.cur.balls)} overs`),
  retire: () => { const D = Store.D; App.dialog({ title: 'Retire a batter', body: html`<div class="form">${nameList('rt-p', 'Batter', [D.S.ends.s, D.S.ends.n], D)}<label class="field"><span>Reason</span><select id="rt-k"><option value="retired hurt">Retired hurt (may resume)</option><option value="retired out">Retired out (counts as a wicket)</option></select></label></div>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('retire-ok', 'Retire', { cls: 'primary' })}` }); },
  'retire-ok': () => { const p = $('rt-p').value, k = $('rt-k').value; if (App.commit([{ t: 'retire', p, k }], 'Retirement', D => `${D.player(p).name} ${k}`)) App.close(); },
  absent: () => { const D = Store.D, list = D.api.eligible().filter(p => !D.cur.batting.has(p)); if (!list.length) return App.toast('Everyone has already batted', true); App.dialog({ title: 'Batter absent hurt', body: html`<div class="form">${nameList('ab-p', 'Player who will not bat', list, D)}</div>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('absent-ok', 'Mark absent', { cls: 'primary' })}` }); },
  'absent-ok': () => { const p = $('ab-p').value; if (App.commit([{ t: 'absent', p }], 'Absent hurt', D => D.player(p).name)) App.close(); },
  penalty: () => { const D = Store.D; App.dialog({ title: 'Penalty runs', body: html`<div class="form"><label class="field"><span>Awarded to</span><select id="pn-to">${D.match.meta.teams.map(t => html`<option value="${t}">${D.team(t).name}</option>`)}</select></label><label class="field"><span>Runs</span><input id="pn-r" type="number" min="1" max="20" value="5"></label><label class="field wide"><span>Reason</span><input id="pn-w" maxlength="120" placeholder="Ball struck the helmet behind the keeper"></label></div>`, foot: html`${btn('dlg-close', 'Cancel')}${btn('penalty-ok', 'Award runs', { cls: 'primary' })}` }); },
  'penalty-ok': () => { const to = $('pn-to').value, runs = Math.floor(+$('pn-r').value), why = $('pn-w').value.trim(); if (!(runs >= 1 && runs <= 20)) return App.toast('Enter from 1 to 20 runs', true); if (App.commit([{ t: 'pen', to, runs, why }], 'Penalty runs', D => `${runs} to ${D.team(to).name}`)) App.close(); },
  break: k => { const D = Store.D; if (D.S.over && k !== 'Rain') return App.toast('Finish the over before the interval', true); App.commit([{ t: 'break', k }], k === 'Rain' ? 'Rain stops play' : k, d => d.cur ? `${d.team(d.cur.bat).code} ${score(d.cur)}` : ''); },
  session: () => { const ev = Entry.nextSession(Store.D.S); if (ev.day > (Store.match.meta.days || 5)) return App.toast('The last scheduled day is over. Record the result instead.', true); App.commit([ev], 'Play resumes', `Day ${ev.day}, ${ev.s.toLowerCase()} session`); },
  'finish-match': k => App.confirm(k === 'draw' ? 'Match drawn' : 'No result', 'This closes the match without a winner.', k === 'draw' ? 'Record a draw' : 'Record no result', () => App.commit([{ t: 'result', k }], 'Match closed', D => D.headline)),
  sim: until => { App.play(false); const before = Store.D.allBalls.length; App.commit(Entry.simulator(until), 'Simulated play', D => { const n = D.allBalls.length - before; return n === 1 ? ballDetail(D) : `${Fmt.plural(n, 'ball')}, ${D.team(D.cur.bat).code} ${score(D.cur)}`; }, until !== 'innings'); Entry.clear(); },
  note: () => { const text = $('note-text').value.trim(); if (!text) return App.toast('Write something first', true); $('note-text').value = ''; App.commit([{ t: 'note', text }], 'Note added', text.slice(0, 80)); },

  /* DLS */
  'dls-table': () => { try { const t = Intake.table($('dls-csv').value); UI.set('dls.table', t); App.toast(`Table loaded, ${Object.keys(t).length} rows`); App.render(); } catch (e) { App.toast(e.message, true); } },
  'dls-apply': t => App.confirm('Apply the revised target', `The target becomes ${t}. The source you named is recorded in the log.`, 'Apply', () => App.commit([{ t: 'revise', target: +t, src: UI.get('dls.src', '').trim() }], 'Target revised', `${t}, from ${UI.get('dls.src', '').trim()}`)),

  /* Data */
  'new-match': () => NewMatch.open(), 'nm-fill': k => NewMatch.fill(k), 'nm-create': () => NewMatch.create(),
  export: k => Export.open(k), 'export-save': () => Export.save(), 'export-copy': () => Export.copy(),
  paste: () => { const el = $('paste'), text = el.value; if (!text.trim()) return App.toast('Paste some data first', true); el.value = ''; Intake.file({ text }); },
  'feed-load': () => Intake.feed(false), 'feed-stop': () => Intake.stop(),
  'delete-match': id => { const m = Store.list().find(x => x.id === id); App.confirm('Delete this match', `${m.meta.matchNo}, ${m.meta.competition}, will be removed from this browser. Export it first if you want a copy.`, 'Delete', () => { if (App.imported?.match.id === id) App.imported = null; if (Store.match.id === id) UI.forgetMatch(); Store.remove(id); App.toast('Match deleted'); }, true); },
  wipe: () => App.confirm('Clear everything saved here', 'All matches you have scored or imported in this browser will be deleted, and the demonstration restored.', 'Clear everything', () => { App.play(false); App.imported = null; Intake.stop(); UI.state = {}; Store.wipe(); App.toast('Saved data cleared'); }, true),
};
const Changes = {
  'seek-range': el => { App.play(false); Store.seek(+el.value); },
  strike: el => { const S = Store.D.S; if ((el.id === 'sc-striker' ? S.ends.s : S.ends.n) !== el.value) Actions.swap(); },
  bowler: el => App.commit([{ t: 'bowler', p: el.value }], 'Bowler changed', D => D.player(el.value).name),
  'bowl-side': el => { UI.set('sc.bat', Store.D.match.meta.teams.find(t => t !== el.value)); App.render(); },
  file: el => { if (el.files[0]) Intake.file({ file: el.files[0] }); },
};

/* ---------- Events ---------- */
function listen() {
  document.addEventListener('click', e => {
    const svg = e.target.closest('svg[data-track]');
    if (svg) {
      const r = svg.getBoundingClientRect(), [, , vw, vh] = svg.getAttribute('viewBox').split(' ').map(Number), k = Math.min(r.width / vw, r.height / vh), x = (e.clientX - r.left - (r.width - vw * k) / 2) / k, y = (e.clientY - r.top - (r.height - vh * k) / 2) / k;
      if (svg.dataset.track === 'pitch') { UI.set('sc.ln', Math.round(clamp((120 - x) / 0.59, -150, 150))); UI.set('sc.le', Math.round(clamp((y - 10) / 17, 0, 14.6) * 10) / 10); }
      else { UI.set('sc.an', Math.round((Math.atan2(x - 130, 130 - y) * 180 / Math.PI + 360) % 360)); UI.set('sc.di', Math.round(clamp(Math.hypot(x - 130, y - 130) / 108 * 70, 1, 74))); }
      return App.render();
    }
    const el = e.target.closest('[data-act]'); if (!el || el.disabled || el.type === 'file') return;
    const f = Actions[el.dataset.act]; if (f) f(el.dataset.arg, el);
  });
  document.addEventListener('change', e => {
    const el = e.target, d = el.dataset;
    if (d.wk) return Wicket.change(d.wk, el.value);
    if (el.id === 'match-select') return Actions.match(el.value);
    if (el.id === 'nm-format') return NewMatch.format();
    if (d.actChange) return Changes[d.actChange]?.(el);
    if (!d.bind) return;
    UI.set(d.bind, el.type === 'checkbox' ? (el.checked ? '1' : '') : el.value);
    // Text fields wait for the next action, so a click straight after typing is never lost.
    if (el.matches('select, [type=checkbox]')) App.render();
  });
  document.addEventListener('input', e => { const { bind, live } = e.target.dataset; if (bind && live) { UI.set(bind, e.target.value); App.render(); } });
  document.addEventListener('toggle', e => { const k = e.target.dataset?.actToggle; if (k) UI.set(k, e.target.open ? '1' : ''); }, true);
  // Browsers insert thousands of pasted lines one at a time, which can freeze the page for a minute. Set large pastes in one step.
  document.addEventListener('paste', e => { const t = e.target, text = e.clipboardData?.getData('text/plain') ?? ''; if (t.tagName === 'TEXTAREA' && text.length > 4000) { e.preventDefault(); t.setRangeText(text, t.selectionStart, t.selectionEnd, 'end'); } });
  document.addEventListener('dragover', e => { const d = e.target.closest?.('#drop'); if (d) { e.preventDefault(); d.classList.add('over'); } });
  document.addEventListener('dragleave', e => e.target.closest?.('#drop')?.classList.remove('over'));
  document.addEventListener('drop', e => { if (e.target.closest?.('#drop')) { e.preventDefault(); const f = e.dataTransfer.files[0]; if (f) Intake.file({ file: f }); } });
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && document.body.classList.contains('nav-open')) { App.menu(false); $('menu-btn').focus(); }
    if (UI.view !== 'score-entry' || e.ctrlKey || e.metaKey || e.altKey || e.repeat || $('dlg').open || e.target.closest?.('input, select, textarea')) return;
    const k = e.key.toLowerCase(), press = sel => { const b = document.querySelector(`#view .pad ${sel}`); if (b && !b.disabled) { e.preventDefault(); b.click(); } };
    if (/^[0-6]$/.test(k)) press(`[data-act="run"][data-arg="${k}"]`); else if ({ d: 'wd', n: 'nb', b: 'b', l: 'lb' }[k]) press(`[data-act="mod"][data-arg="${{ d: 'wd', n: 'nb', b: 'b', l: 'lb' }[k]}"]`); else if (k === 'w') press('[data-act="wicket"]'); else if (k === 'u') press('[data-act="undo"]'); else if (k === 'escape' && UI.get('sc.mod')) Actions.mod('');
  });
  $('dlg').addEventListener('click', e => { if (e.target === $('dlg')) App.close(); });
  addEventListener('hashchange', App.route);
  Charts.listen(b => Actions.ball(b.id));
}

function boot() {
  $('nav').innerHTML = NAV.map(([group, list]) => html`<h2>${group}</h2>${list.map(([id, name]) => html`<a href="#${id}" data-nav="${id}">${name}</a>`)}`).join('');
  $('version').textContent = APP_VERSION;
  Store.load(); listen(); Export.connect();
  Store.onChange(reason => { if (reason === 'saved') { if (UI.view === 'data-integration') App.render(); } else App.render(); });
  UI.view = Views[location.hash.slice(1)] ? location.hash.slice(1) : 'match-centre';
  App.draw();
  if (Store.storage.message !== 'Saved in this browser') App.toast(Store.storage.message, !Store.storage.ok);
}
boot();
