/* ============================================================
   ADAPTERS — everything that enters or leaves the application.

   Every source, whatever its shape, is normalised into the same
   event list and replayed through the Engine before it is accepted,
   so imported matches obey the same laws as scored ones.
   ============================================================ */
const Adapters = (() => {
  const SCHEMA = 'ultracricket.match';

  /* ---------- CSV ---------- */
  function parseCsv(text) {
    const rows = []; let row = [], cell = '', quoted = false;
    const src = text.replace(/^\uFEFF/, '');
    for (let i = 0; i < src.length; i++) {
      const c = src[i];
      if (quoted) { if (c === '"') { if (src[i + 1] === '"') { cell += '"'; i++; } else quoted = false; } else cell += c; }
      else if (c === '"') quoted = true;
      else if (c === ',') { row.push(cell); cell = ''; }
      else if (c === '\n' || c === '\r') { if (c === '\r' && src[i + 1] === '\n') i++; row.push(cell); cell = ''; if (row.some(x => x !== '')) rows.push(row); row = []; }
      else cell += c;
    }
    row.push(cell); if (row.some(x => x !== '')) rows.push(row);
    if (quoted) throw new Error('The CSV has an unclosed quotation mark.');
    return rows;
  }
  /** Quotes where needed and neutralises spreadsheet formulas. */
  const csvCell = v => { let s = String(v ?? ''); if (/^[=+@\t\r]/.test(s) || (/^-/.test(s) && !/^-?\d+(\.\d+)?$/.test(s))) s = "'" + s; return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s; };
  const toCsv = rows => rows.map(r => r.map(csvCell).join(',')).join('\r\n') + '\r\n';
  function table(rows) {
    const head = rows[0].map(h => h.trim().toLowerCase());
    return rows.slice(1).map((r, i) => Object.assign(Object.fromEntries(head.map((h, j) => [h, (r[j] ?? '').trim()])), { _line: i + 2 }));
  }

  /* ---------- Building teams from names ---------- */
  function roster() {
    const players = {}, teams = {}, byName = {};
    let n = 0;
    return {
      players, teams,
      team(name) {
        const known = Object.values(teams).find(t => t.name === name); if (known) return known.id;
        const word = name.replace(/[^A-Za-z ]/g, '').trim(), auto = (word.includes(' ') ? word.split(/\s+/).map(w => w[0]).join('') : word.slice(0, 3)).toUpperCase().slice(0, 4) || 'TM';
        const code = { England: 'ENG', 'South Africa': 'RSA', Australia: 'AUS', India: 'IND', 'New Zealand': 'NZL', Pakistan: 'PAK', 'Sri Lanka': 'SRI', 'West Indies': 'WIN', Bangladesh: 'BAN', Ireland: 'IRE', Afghanistan: 'AFG', Zimbabwe: 'ZIM' }[name] || auto;
        let id = code, k = 2; while (teams[id]) id = code + k++;
        teams[id] = { id, name, code, flag: { ENG: 'eng', RSA: 'rsa' }[id] || null, players: [] };
        return id;
      },
      player(name, teamId) {
        const key = teamId + '|' + name; if (byName[key]) return byName[key];
        const id = 'p' + (++n), parts = name.split(/\s+/);
        players[id] = { id, name, short: parts.length > 1 ? parts[parts.length - 1] : name, role: 'Player', bat: 'RHB', imported: true };
        byName[key] = id; teams[teamId].players.push(id);
        return id;
      },
    };
  }

  /**
   * Turns delivery rows that name both batters into engine events, inserting
   * arrivals, changes of end and closures where the source implies them.
   */
  function buildEvents(match, sides, outcome = {}) {
    const api = Engine.create(match), S = api.S, problems = [];
    const put = (ev, where) => { const bad = api.apply(ev); if (bad) { problems.push(`${where}: ${bad}`); return false; } match.events.push(ev); return true; };
    sides.forEach((side, n) => {
      const at = `Innings ${n + 1}`;
      if (side.target?.overs || side.target?.runs) { if (side.target.overs && side.target.overs !== S.oversLimit) put({ t: 'revise', overs: side.target.overs, src: 'imported data' }, at); }
      if (side.card) { put({ ...side.card, t: 'card' }, at); return; }
      if (!put({ t: 'innings', bat: side.bat }, at)) return;
      if (side.target?.runs && S.cur.target !== null && S.cur.target !== side.target.runs) put({ t: 'revise', target: side.target.runs, src: 'imported data' }, at);
      let over = null;
      for (const b of side.balls) {
        const where = `${at}, over ${b.over}`;
        if (S.cur.closed) { problems.push(`${where}: deliveries continue after the innings ended`); break; }
        if (b.day && (b.day !== S.day || b.session !== S.session?.name)) { if (S.session) put({ t: 'break', k: { Afternoon: 'Lunch', Evening: 'Tea', Morning: 'Stumps' }[b.session] || 'Interval' }, where); put({ t: 'session', day: b.day, s: b.session || 'Session' }, where); }
        if (over !== null && b.over !== over && S.over) put({ t: 'endover' }, where);
        over = b.over;
        for (const p of [b.striker, b.nonStriker]) if (p !== S.ends.s && p !== S.ends.n) {
          if (S.ends.s && S.ends.n) { const gone = [S.ends.s, S.ends.n].find(x => x !== b.striker && x !== b.nonStriker); put({ t: 'retire', p: gone, k: 'retired hurt' }, where); }
          put({ t: 'bat', p }, where);
        }
        if (S.ends.s !== b.striker) put({ t: 'swap' }, where);
        if (S.bowler !== b.bowler) put({ t: 'bowler', p: b.bowler }, where);
        put(b.ev, where);
        if (b.pen) put({ t: 'pen', to: side.bat, runs: b.pen }, where);
        for (const r of b.retired || []) if (S.ends.s === r.p || S.ends.n === r.p) put({ t: 'retire', p: r.p, k: r.k }, where);
        if (problems.length > 25) return;
      }
      const last = n === sides.length - 1;
      if (!S.cur.closed && (!last || side.closure || outcome.decided)) put({ t: 'close', why: side.closure || (S.fmt.overs ? 'overs complete' : 'declared') }, at);
    });
    if (!S.result && outcome.draw) put({ t: 'result', k: 'draw' }, 'Result');
    if (!S.result && outcome.none) put({ t: 'result', k: 'none' }, 'Result');
    return problems;
  }

  const blank = (id, meta, r) => ({ id, source: 'import', meta, teams: r.teams, players: r.players, events: [], audit: [] });

  /* ---------- Cricsheet JSON (open ball-by-ball format) ---------- */
  function fromCricsheet(json) {
    const info = json.info, r = roster();
    if (!info || !Array.isArray(info.teams) || info.teams.length !== 2) throw new Error('This Cricsheet file does not name two teams.');
    const ids = info.teams.map(t => r.team(t));
    info.teams.forEach((t, i) => (info.players?.[t] || []).forEach(p => r.player(p, ids[i])));
    const type = String(info.match_type || '').toUpperCase(), format = /TEST|MDM/.test(type) ? 'TEST' : /ODI|ODM/.test(type) ? 'ODI' : 'T20';
    const sides = json.innings.filter(i => !i.super_over).map(inn => {
      const bat = r.team(inn.team), bowl = ids.find(t => t !== bat), balls = [];
      for (const o of inn.overs || []) for (const d of o.deliveries) {
        const x = d.extras || {}, ev = { t: 'ball', r: d.runs.batter };
        if (x.wides) ev.wd = x.wides; if (x.noballs) ev.nb = x.noballs; if (x.byes) ev.b = x.byes; if (x.legbyes) ev.lb = x.legbyes;
        if ((ev.r === 4 || ev.r === 6) && !d.runs.non_boundary) ev.bd = ev.r;
        const retired = [];
        for (const w of d.wickets || []) {
          if (/^retired/.test(w.kind)) { retired.push({ p: r.player(w.player_out, bat), k: w.kind === 'retired out' ? 'retired out' : 'retired hurt' }); continue; }
          const fs = (w.fielders || []).filter(f => f.name).map(f => r.player(f.name, bowl));
          ev.w = { k: w.kind === 'caught and bowled' ? 'caught' : w.kind, out: r.player(w.player_out, bat) };
          if (w.kind === 'caught and bowled') ev.w.f = r.player(d.bowler, bowl); else if (fs[0]) ev.w.f = fs[0];
          if (fs[1]) ev.w.f2 = fs[1];
          if (!WICKET_KINDS.includes(ev.w.k)) ev.w.k = 'obstructing the field';
        }
        balls.push({ over: o.over, striker: r.player(d.batter, bat), nonStriker: r.player(d.non_striker, bat), bowler: r.player(d.bowler, bowl), ev, pen: x.penalty || 0, retired });
      }
      return { bat, balls, closure: inn.declared ? 'declared' : inn.forfeited ? 'forfeited' : null, target: format === 'TEST' ? null : inn.target };
    });
    const oc = info.outcome || {}, dates = info.dates || [];
    const m = blank(uid('cs'), {
      teams: ids, format, competition: info.event?.name || `${info.teams[0]} v ${info.teams[1]}`, matchNo: info.event?.match_number ? `Match ${info.event.match_number}` : FORMATS[format].label,
      venue: info.venue || 'Venue not stated', city: info.city || '', country: '', dates: dates.length > 1 ? `${dates[0]} to ${dates[dates.length - 1]}` : dates[0] || '', year: Number(String(dates[0] || info.season || '').slice(0, 4)) || null, days: format === 'TEST' ? 5 : 1,
      overs: format === 'TEST' ? null : info.overs || FORMATS[format].overs, toss: info.toss ? { winner: r.team(info.toss.winner), decision: info.toss.decision } : null,
      officials: { umpires: info.officials?.umpires || [], third: info.officials?.tv_umpires?.[0] || '', referee: info.officials?.match_referees?.[0] || '' },
    }, r);
    return { match: m, problems: buildEvents(m, sides, { decided: !!oc.winner, draw: oc.result === 'draw', none: oc.result === 'no result' }), kind: 'Cricsheet JSON' };
  }

  /* ---------- Ball-by-ball CSV (Cricsheet column names plus tracking) ---------- */
  const BALL_COLUMNS = ['match_id', 'format', 'competition', 'venue', 'start_date', 'innings', 'ball', 'day', 'session', 'batting_team', 'bowling_team', 'striker', 'non_striker', 'bowler', 'runs_off_bat', 'extras', 'wides', 'noballs', 'byes', 'legbyes', 'penalty', 'wicket_type', 'player_dismissed', 'fielder', 'boundary', 'length_m', 'line_cm', 'speed_kmh', 'shot_angle', 'shot_distance_m', 'closure'];
  function ballsCsv(D) {
    const m = D.match, n = pid => pid ? D.player(pid).name : '';
    const rows = [BALL_COLUMNS];
    for (const inn of D.innings) inn.ballsList.forEach((b, i) => {
      const e = b.ev;
      rows.push([m.id, m.meta.format, m.meta.competition, m.meta.venue, m.meta.dates, inn.no, b.label, b.day, D.sessions[b.sess]?.name, D.team(inn.bat).name, D.team(inn.bowl).name, n(b.striker), n(b.nonStriker), n(b.bowler),
        b.bat, b.extras, b.wd || '', b.nb || '', b.b || '', b.lb || '', sum(inn.penLog.filter(p => p.after === i), p => p.runs) || '', e.w?.k || '', n(e.w?.out), n(e.w?.f), e.bd || '', e.le ?? '', e.ln ?? '', e.sp ?? '', e.an ?? '', e.di ?? '', i === inn.ballsList.length - 1 && inn.closeReason === 'declared' ? 'declared' : '']);
    });
    return toCsv(rows);
  }
  function fromBallsCsv(rows) {
    const need = ['innings', 'ball', 'batting_team', 'striker', 'non_striker', 'bowler', 'runs_off_bat'], first = rows[0];
    const missing = need.filter(k => !(k in first)); if (missing.length) throw new Error(`Missing columns: ${missing.join(', ')}.`);
    const r = roster(), names = [...new Set(rows.flatMap(x => [x.batting_team, x.bowling_team]).filter(Boolean))];
    if (names.length !== 2) throw new Error(`A match needs exactly two teams; this file names ${names.length}.`);
    const ids = names.map(t => r.team(t)), num = (x, k) => { const v = x[k] === '' || x[k] === undefined ? 0 : Number(x[k]); if (!Number.isFinite(v)) throw new Error(`Line ${x._line}: ${k} is not a number.`); return v; };
    const sides = Object.values(groupBy(rows, x => x.innings)).map(list => {
      const bat = r.team(list[0].batting_team), bowl = ids.find(t => t !== bat);
      const balls = list.map(x => {
        const ev = { t: 'ball', r: num(x, 'runs_off_bat') };
        for (const [k, c] of [['wd', 'wides'], ['nb', 'noballs'], ['b', 'byes'], ['lb', 'legbyes']]) if (num(x, c)) ev[k] = num(x, c);
        if (x.boundary !== undefined ? num(x, 'boundary') : ev.r === 4 || ev.r === 6) ev.bd = num(x, 'boundary') || ev.r;
        for (const [k, c] of [['le', 'length_m'], ['ln', 'line_cm'], ['sp', 'speed_kmh'], ['an', 'shot_angle'], ['di', 'shot_distance_m']]) if (x[c]) ev[k] = num(x, c);
        const retired = [];
        if (x.wicket_type) {
          const out = r.player(x.player_dismissed || x.striker, bat);
          if (/^retired/.test(x.wicket_type)) retired.push({ p: out, k: x.wicket_type });
          else { ev.w = { k: x.wicket_type === 'caught and bowled' ? 'caught' : x.wicket_type, out }; if (x.wicket_type === 'caught and bowled') ev.w.f = r.player(x.bowler, bowl); else if (x.fielder) ev.w.f = r.player(x.fielder, bowl); }
        }
        return { over: Number(x.ball.split('.')[0]), striker: r.player(x.striker, bat), nonStriker: r.player(x.non_striker, bat), bowler: r.player(x.bowler, bowl), ev, pen: num(x, 'penalty'), retired, day: x.day ? num(x, 'day') : null, session: x.session };
      });
      return { bat, balls, closure: list[list.length - 1].closure || null };
    });
    const maxOver = Math.max(...rows.map(x => Number(x.ball) || 0)), fmtIn = String(first.format || '').toUpperCase();
    const format = FORMATS[fmtIn] ? fmtIn : sides.length > 2 || maxOver > 50 ? 'TEST' : maxOver > 20 ? 'ODI' : 'T20';
    const m = blank(uid('csv'), { teams: ids, format, competition: first.competition || 'Imported match', matchNo: FORMATS[format].label, venue: first.venue || 'Venue not stated', city: '', country: '', dates: first.start_date || '', days: format === 'TEST' ? 5 : 1, overs: FORMATS[format].overs, toss: null, officials: { umpires: [] } }, r);
    return { match: m, problems: buildEvents(m, sides), kind: 'Ball-by-ball CSV' };
  }

  /* ---------- Scorecard CSV (innings summaries, no deliveries) ---------- */
  const CARD_COLUMNS = ['record', 'innings', 'team', 'player', 'how_out', 'bowler', 'fielder', 'runs', 'balls', 'fours', 'sixes', 'overs', 'maidens', 'wickets', 'wides', 'noballs', 'byes', 'legbyes', 'penalty', 'closure', 'format', 'venue', 'competition'];
  function scorecardCsv(D) {
    const m = D.match.meta, n = pid => pid ? D.player(pid).name : '', rows = [CARD_COLUMNS];
    for (const inn of D.innings) {
      const row = o => rows.push(CARD_COLUMNS.map(c => o[c] ?? ''));
      const e = inn.extras;
      row({ record: 'innings', innings: inn.no, team: D.team(inn.bat).name, runs: inn.runs, wickets: inn.wkts, overs: Calc.overs(inn.balls), wides: e.wd, noballs: e.nb, byes: e.b, legbyes: e.lb, penalty: e.pen, closure: inn.closed ? inn.closeReason : 'in progress', format: m.format, venue: m.venue, competition: m.competition });
      for (const b of inn.batting.values()) row({ record: 'batting', innings: inn.no, team: D.team(inn.bat).name, player: n(b.pid), how_out: b.out ? b.out.k : b.status === 'batting' ? 'not out' : b.status, bowler: n(b.out?.bowler), fielder: n(b.out?.f), runs: b.runs, balls: b.balls, fours: b.f4, sixes: b.f6 });
      for (const pid of inn.absent) row({ record: 'batting', innings: inn.no, team: D.team(inn.bat).name, player: n(pid), how_out: 'absent hurt', runs: 0, balls: 0 });
      for (const b of inn.bowling.values()) row({ record: 'bowling', innings: inn.no, team: D.team(inn.bowl).name, player: n(b.pid), overs: Calc.overs(b.balls), maidens: b.maidens, runs: b.runs, wickets: b.wkts, wides: b.wd, noballs: b.nb });
      for (const f of inn.fow) row({ record: 'fall', innings: inn.no, team: D.team(inn.bat).name, player: n(f.pid), runs: f.runs, wickets: f.w, overs: f.over });
    }
    return toCsv(rows);
  }
  function fromScorecardCsv(rows) {
    const r = roster(), tops = rows.filter(x => x.record === 'innings'); if (!tops.length) throw new Error('No "innings" rows were found.');
    const names = [...new Set(rows.map(x => x.team).filter(Boolean))]; if (names.length !== 2) throw new Error(`A scorecard needs exactly two teams; this file names ${names.length}.`);
    const ids = names.map(t => r.team(t)), format = FORMATS[tops[0].format] ? tops[0].format : tops.length > 2 ? 'TEST' : 'ODI';
    const num = (x, k) => { const v = Number(x[k] || 0); if (!Number.isFinite(v)) throw new Error(`Line ${x._line}: ${k} is not a number.`); return v; };
    const balls = (x, k) => { const v = Calc.oversToBalls(x[k] || '0'); if (Number.isNaN(v)) throw new Error(`Line ${x._line}: "${x[k]}" is not valid overs notation.`); return v; };
    const sides = tops.map(top => {
      const mine = rows.filter(x => x.innings === top.innings), bat = r.team(top.team), bowl = ids.find(t => t !== bat);
      const card = {
        bat, balls: balls(top, 'overs'), wkts: num(top, 'wickets'), closed: top.closure !== 'in progress', why: top.closure || undefined,
        batting: mine.filter(x => x.record === 'batting').map(x => ({ p: r.player(x.player, bat), r: num(x, 'runs'), b: num(x, 'balls'), f4: num(x, 'fours'), f6: num(x, 'sixes'), k: x.how_out || 'not out', bowler: x.bowler ? r.player(x.bowler, bowl) : null, f: x.fielder ? r.player(x.fielder, bowl) : null })),
        bowling: mine.filter(x => x.record === 'bowling').map(x => ({ p: r.player(x.player, bowl), balls: balls(x, 'overs'), m: num(x, 'maidens'), r: num(x, 'runs'), w: num(x, 'wickets'), wd: num(x, 'wides'), nb: num(x, 'noballs') })),
        extras: { b: num(top, 'byes'), lb: num(top, 'legbyes'), wd: num(top, 'wides'), nb: num(top, 'noballs'), pen: num(top, 'penalty') },
        fow: mine.filter(x => x.record === 'fall').map(x => ({ p: r.player(x.player, bat), runs: num(x, 'runs'), over: x.overs })),
      };
      const total = sum(card.batting, b => b.r) + sum(Object.values(card.extras));
      if (top.runs && total !== num(top, 'runs')) throw new Error(`Innings ${top.innings}: batters and extras add up to ${total}, but the total is given as ${top.runs}.`);
      return { bat, card };
    });
    const m = blank(uid('card'), { teams: ids, format, competition: tops[0].competition || 'Imported scorecard', matchNo: FORMATS[format].label, venue: tops[0].venue || 'Venue not stated', city: '', country: '', dates: '', days: format === 'TEST' ? 5 : 1, overs: FORMATS[format].overs, toss: null, officials: { umpires: [] } }, r);
    return { match: m, problems: buildEvents(m, sides), kind: 'Scorecard CSV' };
  }

  /* ---------- Native JSON ---------- */
  /* One event per line: compact, and still readable in a diff. */
  const toJson = match => {
    const { events, checkpoints, full, ...rest } = match, head = JSON.stringify({ schema: SCHEMA, version: 1, exportedAt: new Date().toISOString(), match: rest });
    return `${head.slice(0, -2)}${Object.keys(rest).length ? ',' : ''}"events":[\n${events.map(e => JSON.stringify(e)).join(',\n')}\n]}}`;
  };
  function fromNative(json) {
    const m = json.match, problems = [];
    const need = (ok, msg) => { if (!ok) problems.push(msg); };
    need(m && typeof m === 'object', 'The file has no match.'); if (problems.length) return { match: null, problems, kind: 'UltraCricket JSON' };
    need(FORMATS[m.meta?.format], 'The match format must be TEST, ODI or T20.');
    need(Array.isArray(m.meta?.teams) && m.meta.teams.length === 2 && m.meta.teams.every(t => m.teams?.[t]), 'Two teams must be defined.');
    need(m.players && typeof m.players === 'object', 'Players are missing.');
    need(Array.isArray(m.events), 'The event list is missing.');
    if (!problems.length) for (const t of m.meta.teams) need(Array.isArray(m.teams[t].players) && m.teams[t].players.every(p => m.players[p]), `${m.teams[t].name} refers to players that are not defined.`);
    if (!problems.length) { const D = Engine.derive(m); D.warnings.slice(0, 25).forEach(w => problems.push(`Event ${w.at + 1} (${w.type}): ${w.problem}`)); }
    return { match: { audit: [], ...m, id: uid('imp'), source: 'import' }, problems, kind: 'UltraCricket JSON' };
  }

  /** Detects the format, normalises, then checks that every innings reconciles. */
  function parse(text) {
    const src = String(text).trim(); if (!src) throw new Error('The file is empty.');
    let res;
    if (src[0] === '{') {
      let json; try { json = JSON.parse(src); } catch (e) { throw new Error(`This is not valid JSON. ${e.message}`); }
      if (json.schema === SCHEMA || json.match) res = fromNative(json);
      else if (json.info && json.innings) res = fromCricsheet(json);
      else throw new Error('Unrecognised JSON. Expected an UltraCricket export or a Cricsheet match file.');
    } else {
      const rows = table(parseCsv(src)); if (!rows.length) throw new Error('The CSV has a header but no rows.');
      if ('record' in rows[0]) res = fromScorecardCsv(rows);
      else if ('striker' in rows[0]) res = fromBallsCsv(rows);
      else throw new Error('Unrecognised CSV. Expected ball-by-ball columns (striker, bowler, …) or scorecard columns (record, player, …).');
    }
    if (res.match && !res.problems.length) {
      const D = Engine.derive(res.match);
      Engine.audit(D).filter(x => !x.ok).forEach(x => res.problems.push(`Innings ${x.inn}: ${x.label} — ${x.a} against ${x.b}.`));
      res.summary = `${D.innings.length} innings, ${D.allBalls.length.toLocaleString('en-GB')} deliveries. ${D.headline}.`;
    }
    return res;
  }

  /* ---------- Providers ---------- */
  /** Contract every provider fulfils. Status: idle | loading | ready | error. */
  class Provider {
    constructor(id, label, about) { Object.assign(this, { id, label, about, status: 'idle', error: null, updated: null }); }
    async fetchText() { throw new Error('Not implemented'); }
    async load(options) {
      this.status = 'loading'; this.error = null;
      try {
        const res = parse(await this.fetchText(options));
        if (res.problems.length) { const e = new Error('The data did not pass validation.'); e.problems = res.problems; throw e; }
        this.status = 'ready'; this.updated = Date.now();
        return res;
      } catch (e) { this.status = 'error'; this.error = { message: e.message, problems: e.problems || [] }; throw e; }
    }
  }
  class FileProvider extends Provider {
    constructor() { super('file', 'File import', 'UltraCricket JSON, Cricsheet JSON, ball-by-ball CSV or scorecard CSV.'); }
    async fetchText({ file, text }) { if (text !== undefined) return text; if (file.size > 25e6) throw new Error('The file is larger than 25 MB.'); return file.text(); }
  }
  class HttpProvider extends Provider {
    constructor() { super('http', 'Licensed data feed', 'An HTTPS endpoint you are licensed to use, returning one of the supported formats.'); }
    async fetchText({ url, header, key, timeout = 12000 }) {
      let u; try { u = new URL(url); } catch { throw new Error('Enter a complete web address, starting with https://'); }
      if (u.protocol !== 'https:' && !['localhost', '127.0.0.1'].includes(u.hostname)) throw new Error('The feed address must use https://');
      const stop = new AbortController(), timer = setTimeout(() => stop.abort(), timeout);
      try {
        const res = await fetch(u.href, { signal: stop.signal, headers: header && key ? { [header]: key } : {}, cache: 'no-store' });
        if (!res.ok) throw new Error({ 401: 'The provider refused the key (401).', 403: 'The provider refused access (403).', 404: 'Nothing was found at that address (404).', 429: 'The provider’s request limit was reached (429).' }[res.status] || `The provider answered with status ${res.status}.`);
        return await res.text();
      } catch (e) {
        if (e.name === 'AbortError') throw new Error(`No answer within ${timeout / 1000} seconds.`);
        if (e instanceof TypeError) throw new Error(globalThis.claude?.use ? 'This viewer blocks requests to other sites. To use a feed, open the UltraCricket file directly in a browser.' : 'The feed could not be reached. Check the address, your connection, and that the provider allows browser access (CORS).');
        throw e;
      } finally { clearTimeout(timer); }
    }
  }
  return { parse, parseCsv, toCsv, toJson, ballsCsv, scorecardCsv, fromCricsheet, Provider, FileProvider, HttpProvider, SCHEMA };
})();
