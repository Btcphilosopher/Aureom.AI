/* ============================================================
   CODEC — compact text form of a match's events.
   One over per line:  >bowler@minute ball ball ball …
   Ball:  outcome:length,line,speed,angle,distance,shot:wicket:review:drop
   Anything that is not an over is written as a JSON line.
   ============================================================ */
const Codec = (() => {
  const KINDS = { b: 'bowled', c: 'caught', l: 'lbw', s: 'stumped', r: 'run out', h: 'hit wicket', o: 'obstructing the field', t: 'hit the ball twice', m: 'timed out' };
  const SHOTS = { l: 'left', b: 'beaten', a: 'appeal' };
  const RES = { u: 'upheld', o: 'overturned', c: "umpire's call" };
  const code = (map, v) => Object.keys(map).find(k => map[k] === v) || '';

  function encodeBall(e) {
    const run = e.wd ? e.wd + 'w' : e.b ? e.b + 'b' + (e.nb ? 'n' : '') : e.lb ? e.lb + 'l' + (e.nb ? 'n' : '') : (e.r || 0) + (e.bd ? 'x' : '') + (e.nb ? 'n' : '');
    const track = e.le === undefined ? '' : [Math.round(e.le * 10), e.ln, e.sp, e.an ?? '', e.di ?? '', code(SHOTS, e.sh)].join(',').replace(/,+$/, '');
    const w = e.w ? [code(KINDS, e.w.k), e.w.out, e.w.f || '', e.w.f2 || '', e.w.end || ''].join('/').replace(/\/+$/, '') : '';
    const rv = e.rv ? [e.rv.by, e.rv.orig === 'Out' ? 'O' : 'N', code(RES, e.rv.res)].join('/') : '';
    return [run, track, w, rv, e.drop || ''].join(':').replace(/:+$/, '');
  }
  function decodeBall(tok) {
    const [run, track, w, rv, drop] = tok.split(':'), e = { t: 'ball', r: 0 }, n = parseInt(run, 10);
    if (run.includes('w')) e.wd = n; else if (run.includes('b')) e.b = n; else if (run.includes('l')) e.lb = n; else e.r = n;
    if (run.includes('x')) e.bd = n; if (run.includes('n')) e.nb = 1;
    if (track) { const [le, ln, sp, an, di, sh] = track.split(','); e.le = le / 10; e.ln = +ln; e.sp = +sp; if (an) e.an = +an; if (di) e.di = +di; if (sh) e.sh = SHOTS[sh]; }
    if (w) { const [k, out, f, f2, end] = w.split('/'); e.w = { k: KINDS[k], out }; if (f) e.w.f = f; if (f2) e.w.f2 = f2; if (end) e.w.end = end; }
    if (rv) { const [by, o, r] = rv.split('/'); e.rv = { by, type: 'lbw', orig: o === 'O' ? 'Out' : 'Not out', res: RES[r] }; }
    if (drop) e.drop = drop;
    return e;
  }
  function encode(events) {
    const lines = []; let line = null;
    for (const e of events) {
      if (e.t === 'bowler') { line = [`>${e.p}${e.m !== undefined ? '@' + Math.round(e.m) : ''}`]; lines.push(line); }
      else if (e.t === 'ball' && line) line.push(encodeBall(e));
      else if (e.t === 'bat' && line) line.push('+' + e.p);
      else { lines.push([JSON.stringify(e)]); line = null; }
    }
    return lines.map(l => l.join(' ')).join('\n');
  }
  function decode(text) {
    const out = [];
    for (const l of text.trim().split('\n')) {
      if (l[0] === '{') { out.push(JSON.parse(l)); continue; }
      const [head, ...rest] = l.split(' '), [p, m] = head.slice(1).split('@');
      out.push(m === undefined ? { t: 'bowler', p } : { t: 'bowler', p, m: +m });
      for (const tok of rest) out.push(tok[0] === '+' ? { t: 'bat', p: tok.slice(1) } : decodeBall(tok));
    }
    return out;
  }
  return { encode, decode };
})();
