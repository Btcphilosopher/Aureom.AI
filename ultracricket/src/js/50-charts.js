/* ============================================================
   CHARTS — SVG drawn from derived match state.
   A chart definition is a pure function (D, options, width) that
   returns geometry, tooltips and an equivalent data table. One
   shared layer handles hover, touch and keyboard for all of them.
   ============================================================ */
const COLOR = { blue: '#2E6CA4', gold: '#C08A2B', red: '#B0413E', green: '#2F7D5C', steel: '#426783', grey: '#B7C3CE', ink: '#14202E', mute: '#4C5F72' };

/** Colour follows the team, not its order in a filter. */
function teamColor(D, id) {
  if (id === 'ENG') return COLOR.blue; if (id === 'RSA') return COLOR.gold;
  const [a, b] = D.match.meta.teams, other = id === a ? b : a;
  return other === 'ENG' ? COLOR.gold : other === 'RSA' ? COLOR.blue : id === a ? COLOR.blue : COLOR.gold;
}
const isSecond = (D, inn) => D.innings.some(i => i.bat === inn.bat && i.no < inn.no);
const inningsLabel = (D, inn, long) => `${long ? D.team(inn.bat).name : D.team(inn.bat).code}${D.S.fmt.innings > 2 ? (isSecond(D, inn) ? ' 2nd' : ' 1st') + (long ? ' innings' : '') : long ? ' innings' : ''}`;

const Charts = (() => {
  const r1 = v => Math.round(v * 10) / 10;
  const scale = (d0, d1, a, b) => v => r1(a + (v - d0) / ((d1 - d0) || 1) * (b - a));
  function ticks(max, n = 5) {
    const raw = max / n, p = 10 ** Math.floor(Math.log10(raw || 1)), s = [1, 2, 2.5, 5, 10].map(x => x * p).find(x => x >= raw) || p;
    const out = []; for (let v = 0; v <= max + 1e-9; v += s) out.push(Math.round(v * 100) / 100); return out;
  }
  const overTicks = max => ticks(max, max > 60 ? 6 : 5).filter(Number.isInteger);
  const L = (x1, y1, x2, y2, c = 'g') => `<line class="${c}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
  const T = (x, y, s, a = 'start', c = '') => `<text x="${r1(x)}" y="${r1(y)}" text-anchor="${a}" class="${c}">${escapeHtml(s)}</text>`;
  const dot = (x, y, r, fill, extra = '') => `<circle cx="${x}" cy="${y}" r="${r}" fill="${fill}" stroke="#fff" stroke-width="2" ${extra}/>`;
  function column(x, y, w, base, fill, extra = '') { const h = base - y, r = Math.min(4, w / 2, h); return h <= 0 ? '' : `<path d="M${r1(x)} ${base}V${r1(y + r)}Q${r1(x)} ${r1(y)} ${r1(x + r)} ${r1(y)}H${r1(x + w - r)}Q${r1(x + w)} ${r1(y)} ${r1(x + w)} ${r1(y + r)}V${base}Z" fill="${fill}" ${extra}/>`; }
  /** Pushes end labels apart so none overlap. */
  function spread(labels, gap, lo, hi) {
    // Labels only give way to others that share their part of the width.
    labels.sort((a, b) => a.y - b.y); for (let i = 1; i < labels.length; i++) for (let k = 0; k < i; k++) if (Math.abs(labels[i].x - labels[k].x) < 64 && labels[i].y - labels[k].y < gap && labels[i].y - labels[k].y > -gap) labels[i].y = labels[k].y + gap;
    const over = labels.length ? labels[labels.length - 1].y - hi : 0; if (over > 0) for (let i = labels.length - 1, y = hi; i >= 0; i--, y -= gap) labels[i].y = Math.min(labels[i].y, y); return labels; }
  function axes(m, W, H, xs, ys, x, y, xName, yName) {
    return ys.map(v => L(m.l, y(v), W - m.r, y(v), v === 0 ? 'ax' : 'g') + T(m.l - 7, y(v) + 4, v, 'end')).join('') + xs.map(v => T(x(v), H - m.b + 17, v, 'middle')).join('') + T(W - m.r, H - 2, xName, 'end') + T(0, 11, yName);
  }
  const chosen = (D, o) => D.innings.filter(i => !i.summaryOnly && i.ballsList.length && (!o.inns || o.inns.includes(i.no)));
  /** Score after each completed over, plus the current position. */
  function progress(inn) {
    const pts = [{ x: 0, runs: 0, wkts: 0, balls: 0 }]; let balls = 0;
    for (const o of inn.overs) { balls += o.legal; const last = o.balls[o.balls.length - 1]; if (last) pts.push({ x: balls / BALLS_PER_OVER, runs: last.scoreAfter, wkts: last.wktsAfter, balls, o }); }
    return pts;
  }
  const at = (pts, x) => { let r = pts[0]; for (const p of pts) { if (p.x <= x + 1e-6) r = p; else break; } return r; };
  const inkOf = (D, inn) => ({ c: teamColor(D, inn.bat), op: D.S.fmt.innings > 2 && !isSecond(D, inn) ? 0.5 : 1 });
  const lineLegend = (D, list) => [...list.map(i => { const k = inkOf(D, i); return [k.c, inningsLabel(D, i, true), 'line', k.op]; }), [COLOR.red, 'Wicket', 'dt', 1]];

  const defs = {
    worm(D, o, W) {
      const list = chosen(D, o), H = o.h || 340, m = { l: 38, r: W < 560 ? 46 : 74, t: 22, b: 38 };
      const data = list.map(inn => ({ inn, pts: progress(inn), k: inkOf(D, inn) }));
      const maxX = Math.max(10, ...data.map(d => d.pts[d.pts.length - 1].x), D.S.oversLimit || 0), tgt = D.cur && D.cur.target !== null && list.includes(D.cur) ? D.cur.target : null;
      const maxY = Math.max(50, ...data.map(d => d.inn.runs), tgt || 0) * 1.05, x = scale(0, maxX, m.l, W - m.r), y = scale(0, maxY, H - m.b, m.t);
      let s = axes(m, W, H, overTicks(maxX), ticks(maxY), x, y, 'Overs', 'Runs');
      if (tgt) s += `<line x1="${m.l}" x2="${W - m.r}" y1="${y(tgt)}" y2="${y(tgt)}" stroke="${COLOR.mute}" stroke-width="1.5" stroke-dasharray="6 4"/>` + T(m.l + 6, y(tgt) - 6, `Target ${tgt}`, 'start', 'strong');
      const near = [];
      for (const d of data) s += `<path d="M${d.pts.map(p => `${x(p.x)} ${y(p.runs)}`).join('L')}" fill="none" stroke="${d.k.c}" stroke-opacity="${d.k.op}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>`;
      for (const d of data) for (const f of d.inn.fow) s += dot(x(f.balls / 6), y(f.runs), 4.5, COLOR.red);
      s += spread(data.map(d => ({ y: y(d.inn.runs) + 4, t: `${inningsLabel(D, d.inn)}`, x: x(d.pts[d.pts.length - 1].x) + 9 })), 15, m.t, H - m.b).map(l => T(Math.min(l.x, W - m.r + 7), l.y, W < 560 ? l.t.replace(' ', '\u2009') : l.t, 'start', 'strong')).join('');
      const points = []; for (let v = 1; v <= Math.ceil(maxX); v++) { const rows = data.filter(d => d.pts[d.pts.length - 1].x > v - 1).map(d => { const p = at(d.pts, v); return [d.k.c, `${p.runs}/${p.wkts}`, inningsLabel(D, d.inn, true)]; }); if (rows.length) points.push({ x: x(v), t: `After ${v} overs`, rows }); }
      return { H, svg: s, snap: { points, y0: m.t, y1: H - m.b }, near, legend: lineLegend(D, list), label: `Worm graph of ${list.length} innings`,
        table: { head: ['Over', ...list.map(i => inningsLabel(D, i, true))], rows: points.map((p, i) => [i + 1, ...data.map(d => d.pts[d.pts.length - 1].x > i ? (q => `${q.runs}/${q.wkts}`)(at(d.pts, i + 1)) : '')]) } };
    },

    manhattan(D, o, W) {
      const list = chosen(D, o), ph = list.length > 2 ? 112 : 160, top = 26, gap = 20, m = { l: 30, r: 6 }, H = list.length * (ph + top + gap) + 14;
      const maxX = Math.max(10, D.S.oversLimit || 0, ...list.map(i => i.overs.length)), maxY = Math.max(6, ...list.flatMap(i => i.overs.map(v => v.runs))) + 2, slot = (W - m.l - m.r) / maxX, w = Math.min(24, Math.max(1.5, slot - 2));
      let s = ''; const tips = [], rows = [];
      list.forEach((inn, n) => {
        const base = n * (ph + top + gap) + top + ph, y = scale(0, maxY, base, base - ph), c = teamColor(D, inn.bat);
        s += T(0, base - ph - 10, inningsLabel(D, inn, true), 'start', 'strong') + T(W - m.r, base - ph - 10, `${Fmt.score(inn.runs, inn.wkts)} · ${Fmt.num(Calc.runRate(inn.runs, inn.balls), 2)} an over`, 'end');
        s += ticks(maxY, 3).map(v => L(m.l, y(v), W - m.r, y(v), v ? 'g' : 'ax') + T(m.l - 6, y(v) + 4, v, 'end')).join('');
        inn.overs.forEach((v, i) => {
          const bx = m.l + i * slot + (slot - w) / 2; tips.push({ t: `${inningsLabel(D, inn, true)}, over ${i + 1}`, rows: [[c, Fmt.plural(v.runs, 'run'), D.player(v.bowler).short], ...(v.wkts ? [[COLOR.red, Fmt.plural(v.wkts, 'wicket'), '']] : []), [null, `${v.score ?? v.balls[v.balls.length - 1].scoreAfter}/${v.wktsAfter ?? inn.wkts}`, 'after the over']] });
          s += column(bx, y(v.runs), w, base, c); for (let k = 0; k < v.wkts; k++) s += dot(r1(bx + w / 2), y(v.runs) - 7 - k * 9, Math.min(4.5, Math.max(3, slot / 2)), COLOR.red, 'style="stroke-width:1.2"');
          s += `<rect x="${r1(m.l + i * slot)}" y="${base - ph}" width="${r1(slot)}" height="${ph}" fill="transparent" data-tip="${tips.length - 1}"/>`; rows.push([inningsLabel(D, inn, true), i + 1, D.player(v.bowler).name, v.runs, v.wkts, v.maiden ? 'Yes' : '']);
        });
        s += overTicks(maxX).filter(v => v).map(v => T(m.l + (v - 0.5) * slot, base + 15, v, 'middle')).join('');
      });
      return { H, svg: s, tips, legend: [...[...new Set(list.map(i => i.bat))].map(t => [teamColor(D, t), D.team(t).name, 'sq']), [COLOR.red, 'Wicket', 'dt']], label: 'Manhattan graph: runs in each over', table: { head: ['Innings', 'Over', 'Bowler', 'Runs', 'Wickets', 'Maiden'], rows, left: 1 } };
    },

    runrate(D, o, W) {
      const list = chosen(D, o), H = o.h || 300, m = { l: 34, r: W < 560 ? 46 : 74, t: 22, b: 38 };
      const data = list.map(inn => ({ inn, k: inkOf(D, inn), pts: progress(inn).slice(2).map(p => ({ x: p.x, v: Calc.runRate(p.runs, p.balls) })) })).filter(d => d.pts.length > 1);
      const chase = list.find(i => i.target !== null && i.oversLimit), req = chase ? progress(chase).map(p => ({ x: p.x, v: Calc.requiredRate(chase.target - p.runs, chase.oversLimit * 6 - p.balls) })).filter(p => p.v !== null && p.x < chase.oversLimit) : [];
      const maxX = Math.max(10, D.S.oversLimit || 0, ...data.map(d => d.pts[d.pts.length - 1].x)), maxY = Math.max(4, ...data.flatMap(d => d.pts.map(p => p.v)), ...req.map(p => Math.min(p.v, 20))) * 1.08;
      const x = scale(0, maxX, m.l, W - m.r), y = scale(0, maxY, H - m.b, m.t), path = pts => 'M' + pts.map(p => `${x(p.x)} ${y(Math.min(p.v, maxY))}`).join('L');
      let s = axes(m, W, H, overTicks(maxX), ticks(maxY, 4), x, y, 'Overs', 'Runs per over');
      if (req.length > 1) s += `<path d="${path(req)}" fill="none" stroke="${COLOR.mute}" stroke-width="1.5" stroke-dasharray="6 4"/>`;
      for (const d of data) s += `<path d="${path(d.pts)}" fill="none" stroke="${d.k.c}" stroke-opacity="${d.k.op}" stroke-width="2" stroke-linejoin="round"/>`;
      const ends = data.map(d => { const p = d.pts[d.pts.length - 1]; return { y: y(p.v) + 4, x: x(p.x) + 8, t: inningsLabel(D, d.inn) }; }); if (req.length > 1) { const p = req[req.length - 1]; ends.push({ y: y(Math.min(p.v, maxY)) + 4, x: x(p.x) + 8, t: 'Required' }); }
      s += spread(ends, 15, m.t, H - m.b).map(l => T(Math.min(l.x, W - m.r + 6), l.y, l.t, 'start', 'strong')).join('');
      const val = (pts, v) => { let r = null; for (const p of pts) if (p.x <= v + 1e-6) r = p; return r && pts[pts.length - 1].x > v - 1 ? r.v : null; };
      const points = []; for (let v = 2; v <= Math.ceil(maxX); v++) { const rows = data.map(d => [d.k.c, val(d.pts, v), inningsLabel(D, d.inn, true)]); if (req.length > 1) rows.push([COLOR.mute, val(req, v), 'Required rate']); const some = rows.filter(r => r[1] !== null).map(r => [r[0], Fmt.num(r[1], 2), r[2]]); if (some.length) points.push({ x: x(v), t: `After ${v} overs`, rows: some, v }); }
      return { H, svg: s, snap: { points, y0: m.t, y1: H - m.b }, legend: [...lineLegend(D, data.map(d => d.inn)).slice(0, -1), ...(req.length > 1 ? [[COLOR.mute, 'Required rate', 'dash']] : [])], label: 'Run rate through each innings',
        table: { head: ['Over', ...data.map(d => inningsLabel(D, d.inn, true)), ...(req.length > 1 ? ['Required'] : [])], rows: points.map(p => [p.v, ...data.map(d => Fmt.num(val(d.pts, p.v), 2)), ...(req.length > 1 ? [Fmt.num(val(req, p.v), 2)] : [])]) } };
    },

    /** Lead held by the side batting first, over the whole match. */
    lead(D, o, W) {
      const list = chosen(D, {}), H = o.h || 250, m = { l: 40, r: 12, t: 24, b: 38 }, A = D.innings[0].bat, B = D.innings[0].bowl, ca = teamColor(D, A), cb = teamColor(D, B);
      const pts = [{ x: 0, v: 0 }], marks = []; let overs = 0, base = 0;
      for (const inn of list) { marks.push({ x: overs, inn }); const sg = inn.bat === A ? 1 : -1; let balls = 0; for (const v of inn.overs) { balls += v.legal; const e = v.balls[v.balls.length - 1]; pts.push({ x: overs + balls / 6, v: base + sg * e.scoreAfter, inn, v2: v, runs: e.scoreAfter, wkts: e.wktsAfter }); } overs += inn.balls / 6; base += sg * inn.runs; }
      const hi = Math.max(20, ...pts.map(p => p.v)), lo = Math.min(-20, ...pts.map(p => p.v)), x = scale(0, overs || 1, m.l, W - m.r), y = scale(lo * 1.08, hi * 1.08, H - m.b, m.t), zero = y(0), id = 'c' + Math.random().toString(36).slice(2, 7);
      const line = pts.map(p => `${x(p.x)} ${y(p.v)}`).join('L'), area = `M${x(0)} ${zero}L${line}L${x(overs)} ${zero}Z`, step = ticks(Math.max(hi, -lo), 3)[1];
      let s = `<defs><clipPath id="${id}a"><rect x="0" y="0" width="${W}" height="${zero}"/></clipPath><clipPath id="${id}b"><rect x="0" y="${zero}" width="${W}" height="${H}"/></clipPath></defs>`;
      for (let v = Math.ceil(lo * 1.08 / step) * step; v <= hi * 1.08; v += step) s += L(m.l, y(v), W - m.r, y(v), v === 0 ? 'ax' : 'g') + T(m.l - 7, y(v) + 4, Math.abs(v), 'end');
      for (const [k, c] of [['a', ca], ['b', cb]]) s += `<g clip-path="url(#${id}${k})"><path d="${area}" fill="${c}" fill-opacity=".13"/><path d="M${line}" fill="none" stroke="${c}" stroke-width="2" stroke-linejoin="round"/></g>`;
      const room = i => (i + 1 < marks.length ? x(marks[i + 1].x) : W - m.r) - x(marks[i].x), long = marks.every((k, i) => i === marks.length - 1 ? W - x(k.x) > 150 : room(i) > 150);
      marks.forEach((k, i) => { if (i) s += L(x(k.x), m.t - 8, x(k.x), H - m.b, 'g'); if (room(i) > 58) s += T(x(k.x) + (i ? 5 : 0), m.t - 11, inningsLabel(D, k.inn, long)); });
      s += overTicks(overs).map(v => T(x(v), H - m.b + 17, v, 'middle')).join('') + T(W - m.r, H - 2, 'Match overs', 'end');
      const last = pts[pts.length - 1]; s += dot(x(last.x), y(last.v), 5, last.v >= 0 ? ca : cb);
      const say = v => v === 0 ? 'Level' : `${D.team(v > 0 ? A : B).name} by ${Math.abs(v)}`;
      return { H, svg: s, snap: { points: pts.slice(1).map(p => ({ x: x(p.x), t: `Match over ${Math.ceil(p.x)}`, rows: [[p.v >= 0 ? ca : cb, say(p.v), ''], [null, `${p.runs}/${p.wkts}`, inningsLabel(D, p.inn, true)]] })), y0: m.t, y1: H - m.b }, legend: [[ca, `${D.team(A).name} ahead`, 'sq'], [cb, `${D.team(B).name} ahead`, 'sq']], label: 'Match lead over by over',
        table: { head: ['Match over', 'Innings', 'Score', 'Lead'], rows: pts.slice(1).map(p => [Math.ceil(p.x), inningsLabel(D, p.inn, true), `${p.runs}/${p.wkts}`, say(p.v)]) } };
    },

    partnerships(D, o, W) {
      const inn = D.innings.find(i => i.no === o.inn), parts = inn.parts.filter(p => p.balls || p.runs), rh = 52, H = parts.length * rh + 6, max = Math.max(30, ...parts.map(p => p.runs)), c = teamColor(D, inn.bat), tips = [], rows = [];
      const s = parts.map((p, i) => {
        const y = i * rh, w = v => v / max * (W - 4), a = D.player(p.a), b = D.player(p.b), mins = Math.round(p.end - p.start); let x = 0, out = '';
        out += T(0, y + 15, `${Fmt.ordinal(p.wicket)}  ${a.short} ${p.aRuns} (${p.aBalls}), ${b.short} ${p.bRuns} (${p.bBalls})`, 'start', '') + T(W, y + 15, `${p.runs}${p.unbroken && !inn.closed ? '*' : ''}`, 'end', 'strong');
        for (const [v, op, col] of [[p.aRuns, 1, c], [p.bRuns, 0.5, c], [p.extras, 1, COLOR.grey]]) if (v) { out += `<rect x="${r1(x)}" y="${y + 23}" width="${Math.max(1, r1(w(v) - 2))}" height="14" rx="2" fill="${col}" fill-opacity="${op}"/>`; x += w(v); }
        tips.push({ t: `${Fmt.ordinal(p.wicket)} wicket${p.ended && p.ended !== 'wicket' ? ` (${p.ended})` : ''}`, rows: [[c, p.aRuns, a.name], [c, p.bRuns, b.name], [COLOR.grey, p.extras, 'extras'], [null, `${p.runs} off ${p.balls}`, `${Fmt.num(Calc.partnership(p).rate, 2)} an over`], [null, `${mins} min`, 'together']] });
        rows.push([Fmt.ordinal(p.wicket), `${a.name} & ${b.name}`, p.runs, p.balls, mins, Fmt.num(Calc.partnership(p).rate, 2)]);
        return out + `<rect x="0" y="${y}" width="${W}" height="${rh - 6}" fill="transparent" data-tip="${i}"/>`;
      }).join('');
      return { H, svg: s, tips, legend: [[c, 'First-named batter', 'sq', 1], [c, 'Second-named batter', 'sq', 0.5], [COLOR.grey, 'Extras', 'sq']], label: `Partnerships, ${inningsLabel(D, inn, true)}`, table: { head: ['Wicket', 'Pair', 'Runs', 'Balls', 'Minutes', 'Run rate'], rows, left: 2 } };
    },

    wagon(D, o, W) {
      const balls = Pick.balls(D, o).filter(b => b.ev.an !== undefined && (b.bat > 0 || (o.dots && b.w))), size = Math.min(W, 620), cx = W / 2, cy = size / 2, R = size / 2 - (W < 480 ? 56 : 66), hands = new Set(balls.map(b => b.hand)), mirror = hands.size > 1, left = !mirror && hands.has('L');
      const ang = b => (mirror ? Geometry.relative(b.ev.an, b.hand) : b.ev.an) * Math.PI / 180, pos = (a, d) => [r1(cx + Math.sin(a) * d), r1(cy - Math.cos(a) * d)];
      let s = `<circle cx="${cx}" cy="${cy}" r="${R}" fill="#E8F0EA" stroke="#8FB39D" stroke-width="2"/><circle cx="${cx}" cy="${cy}" r="${r1(R * 0.42)}" fill="#F0F5F1" stroke="#C6D8CC" stroke-width="1"/><rect x="${cx - 5}" y="${r1(cy - R * 0.29)}" width="10" height="${r1(R * 0.29)}" fill="#DCCFA8"/>`;
      const zones = Geometry.SECTORS.map(() => ({ runs: 0, n: 0, four: 0, six: 0 })), total = sum(balls, b => b.bat);
      for (const b of balls) { const z = zones[Geometry.sector(b.ev.an, b.hand)]; z.runs += b.bat; z.n++; if (b.four) z.four++; if (b.six) z.six++; }
      for (let i = 0; i < 8; i++) { const [x, y] = pos(i * Math.PI / 4, R); s += `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="#D3E0D7"/>`; }
      const near = [], order = b => b.six ? 2 : b.four ? 1 : 0;
      for (const b of [...balls].sort((a, c) => order(a) - order(c))) {
        const d = b.six ? Math.min(b.ev.di, 84) / 70 * R : b.four ? R : Math.min(b.ev.di, 64) / 70 * R, [x, y] = pos(ang(b), d), col = b.w ? COLOR.red : b.six ? COLOR.gold : b.four ? COLOR.blue : '#7F98AC';
        s += `<line x1="${cx}" y1="${cy}" x2="${x}" y2="${y}" stroke="${col}" stroke-width="${b.four || b.six ? 1.8 : 1.1}" stroke-opacity="${b.four || b.six ? 0.9 : 0.6}"/>`; if (b.four || b.six) s += dot(x, y, 4.5, col, 'style="stroke-width:1.2"');
        near.push({ x, y, ball: b.id, tip: ballTip(D, b) });
      }
      zones.forEach((z, i) => { const k = left ? 7 - i : i, a = (k + 0.5) * Math.PI / 4, [x, y] = pos(a, R + 40), anchor = Math.abs(Math.sin(a)) < 0.5 ? 'middle' : Math.sin(a) > 0 ? 'start' : 'end', nx = Math.sin(a) > 0 ? Math.min(x, W - 66) : Math.max(x, 66); s += T(W < 480 ? nx : x, y, Geometry.SECTORS[i], anchor) + T(W < 480 ? nx : x, y + 14, `${z.runs} (${Fmt.pct(Calc.percentage(z.runs, total))})`, anchor, 'strong'); });
      s += `<circle cx="${cx}" cy="${cy}" r="4" fill="${COLOR.ink}"/>`;
      return { H: size + 14, svg: s, near, legend: [['#7F98AC', 'One, two or three', 'line'], [COLOR.blue, 'Four', 'dt'], [COLOR.gold, 'Six', 'dt']], label: `Wagon wheel of ${balls.length} scoring shots worth ${total} runs`, none: !balls.length && 'No scoring shots with a recorded direction match these filters.', foot: mirror ? 'Left-handers are mirrored, so every shot reads as for a right-hander.' : left ? 'Shown for a left-hander: the off side is on the left.' : 'The bowler runs in from the top. The off side is on the right.',
        table: { head: ['Area', 'Runs', 'Share', 'Shots', 'Fours', 'Sixes'], rows: zones.map((z, i) => [Geometry.SECTORS[i], z.runs, Fmt.pct(Calc.percentage(z.runs, total)), z.n, z.four, z.six]) } };
    },

    pitch(D, o, W) {
      const balls = Pick.balls(D, o).filter(b => b.ev.le !== undefined), H = 520, pw = Math.min(W - 140, 320), cx = W / 2 + (W < 400 ? 14 : 28), top = 34, maxL = 14, kinds = new Set(balls.map(b => b.kind)), kind = kinds.size === 1 ? [...kinds][0] : 'pace', hands = new Set(balls.map(b => b.hand)), mirror = hands.size > 1;
      const y = v => r1(top + Math.min(v, maxL) / maxL * (H - top - 30)), sx = pw / 230, x = b => r1(cx - clamp(mirror && b.hand === 'L' ? -b.ev.ln : b.ev.ln, -112, 112) * sx), left = !mirror && hands.has('L');
      let s = `<rect x="${r1(cx - pw / 2)}" y="${top - 14}" width="${r1(pw)}" height="${H - top - 8}" fill="#F3ECD8" rx="2"/>`;
      Geometry.LENGTHS[kind].forEach(([n, a, b], i) => { if (i % 2 === 0) s += `<rect x="${r1(cx - pw / 2)}" y="${y(a)}" width="${r1(pw)}" height="${r1(y(b) - y(a))}" fill="#EADFC2"/>`; s += T(cx - pw / 2 - 8, (y(a) + y(Math.min(b, maxL))) / 2 + 4, n.replace('Back of a length', W < 400 ? 'Back of' : 'Back of length'), 'end'); });
      s += `<line x1="${r1(cx - pw / 2)}" x2="${r1(cx + pw / 2)}" y1="${y(1.22)}" y2="${y(1.22)}" stroke="#fff" stroke-width="2.5"/><rect x="${r1(cx - 11.4 * sx)}" y="${top}" width="${r1(22.8 * sx)}" height="${H - top - 30}" fill="#fff" fill-opacity=".38"/>` + [-11, 0, 11].map(v => `<rect x="${r1(cx + v * sx - 2)}" y="${top - 12}" width="4" height="14" rx="1" fill="${COLOR.ink}"/>`).join('');
      const near = []; const rank = b => b.w ? 2 : b.four || b.six ? 1 : 0;
      for (const b of [...balls].sort((a, c) => rank(a) - rank(c))) { const px = x(b), py = y(b.ev.le); near.push({ x: px, y: py, ball: b.id, tip: ballTip(D, b) });
        s += b.w ? `<rect x="${px - 5.5}" y="${py - 5.5}" width="11" height="11" transform="rotate(45 ${px} ${py})" fill="${COLOR.red}" stroke="#fff" stroke-width="1.6"/>` : b.four || b.six ? dot(px, py, 5, COLOR.gold, 'style="stroke-width:1.4"') : `<circle cx="${px}" cy="${py}" r="3.6" fill="${b.bat ? COLOR.blue : '#8A9BAB'}" fill-opacity="${balls.length > 200 ? 0.55 : 0.8}"/>`; }
      s += T(cx - pw / 2, 12, left ? 'Leg side' : 'Off side') + T(cx + pw / 2, 12, left ? 'Off side' : 'Leg side', 'end') + T(cx, H - 2, 'Bowler’s end, 14 m from the stumps', 'middle');
      const group = Geometry.LENGTHS[kind].map(([n]) => { const g = balls.filter(b => Geometry.length(b.ev.le, b.kind) === n), leg = g.filter(b => b.legal); return [n, g.length, Fmt.pct(Calc.percentage(g.length, balls.length)), sum(g, b => b.charged), g.filter(b => b.w && BOWLER_WICKETS.includes(b.w.k)).length, Fmt.num(Calc.economy(sum(g, b => b.charged), leg.length), 2), Fmt.pct(Calc.percentage(leg.filter(b => !b.charged).length, leg.length))]; });
      return { H, svg: s, near, legend: [['#8A9BAB', 'No run off the bat', 'dt'], [COLOR.blue, 'One to three', 'dt'], [COLOR.gold, 'Boundary', 'dt'], [COLOR.red, 'Wicket', 'dia']], label: `Pitch map of ${balls.length} deliveries`, none: !balls.length && 'No deliveries with a recorded pitching point match these filters.', foot: `${mirror ? 'Left-handers are mirrored to read as right-handers. ' : ''}Width is exaggerated. Length bands are for ${kinds.size > 1 ? 'pace bowling; spin is judged on its own bands in the tables' : kind + ' bowling'}.`,
        table: { head: ['Length', 'Balls', 'Share', 'Runs', 'Wickets', 'Economy', 'Dot balls'], rows: group } };
    },

    speeds(D, o, W) {
      const balls = Pick.balls(D, o).filter(b => b.ev.sp), H = o.h || 240, m = { l: 34, r: 12, t: 38, b: 38 }, v = balls.map(b => b.ev.sp), step = v.length && Math.max(...v) - Math.min(...v) <= 24 ? 2 : 4, lo = Math.floor(Math.min(...v) / step) * step, hi = Math.ceil((Math.max(...v) + 1) / step) * step;
      if (!balls.length) return { H: 40, svg: '', none: 'No deliveries with a recorded speed match these filters.', table: { head: [], rows: [] }, label: 'Bowling speeds' };
      const bins = []; for (let a = lo; a < hi; a += step) bins.push({ a, n: v.filter(k => k >= a && k < a + step).length });
      const maxY = Math.max(...bins.map(b => b.n)) * 1.05, x = scale(lo, hi, m.l, W - m.r), y = scale(0, maxY, H - m.b, m.t), avg = sum(v) / v.length, max = Math.max(...v), w = Math.min(24, (W - m.l - m.r) / bins.length - 2), tips = [];
      let s = ticks(maxY, 3).filter(Number.isInteger).map(t => L(m.l, y(t), W - m.r, y(t), t ? 'g' : 'ax') + T(m.l - 6, y(t) + 4, t, 'end')).join('') + T(0, 11, 'Deliveries') + T(W - m.r, H - 2, 'km/h', 'end');
      bins.forEach((b, i) => { const mid = (x(b.a) + x(b.a + step)) / 2; tips.push({ t: `${b.a} to ${b.a + step - 1} km/h`, rows: [[COLOR.steel, Fmt.plural(b.n, 'delivery', 'deliveries'), Fmt.pct(Calc.percentage(b.n, v.length))], [null, `${Math.round(b.a * 0.6214)}–${Math.round((b.a + step) * 0.6214)}`, 'mph']] }); s += column(mid - w / 2, y(b.n), w, H - m.b, COLOR.steel) + `<rect x="${x(b.a)}" y="${m.t}" width="${r1(x(b.a + step) - x(b.a))}" height="${H - m.t - m.b}" fill="transparent" data-tip="${i}"/>`; if (i % Math.ceil(bins.length / (W < 480 ? 5 : 9)) === 0) s += T(x(b.a), H - m.b + 17, b.a, 'middle'); });
      const near = x(max) - x(avg) < 96; s += `<line x1="${x(avg)}" x2="${x(avg)}" y1="${m.t - 4}" y2="${H - m.b}" stroke="${COLOR.mute}" stroke-width="1.5" stroke-dasharray="6 4"/>` + T(x(avg) + (near ? -5 : 0), m.t - 10, `Average ${Fmt.num(avg, 1)}`, near ? 'end' : 'middle', 'strong') + T(W - m.r, m.t - 10, `Fastest ${max}`, 'end', 'strong');
      return { H, svg: s, tips, legend: [], label: `Speeds of ${v.length} deliveries, average ${Fmt.num(avg, 1)} km/h`, table: { head: ['Speed (km/h)', 'Deliveries', 'Share'], rows: bins.map(b => [`${b.a}–${b.a + step - 1}`, b.n, Fmt.pct(Calc.percentage(b.n, v.length), 1)]) } };
    },

    sessions(D, o, W) {
      const list = D.sessions.filter(s => s.balls), H = 290, m = { l: 34, r: 8, t: 30, b: 46 }, maxY = Math.max(40, ...list.map(s => s.runs)) * (W < 480 ? 1.2 : 1.12), y = scale(0, maxY, H - m.b, m.t), slot = (W - m.l - m.r) / list.length, w = Math.min(24, slot * 0.5), tips = [];
      let s = ticks(maxY, 4).map(t => L(m.l, y(t), W - m.r, y(t), t ? 'g' : 'ax') + T(m.l - 6, y(t) + 4, t, 'end')).join('') + T(0, 11, 'Runs');
      list.forEach((q, i) => { const cx = m.l + slot * (i + 0.5); let acc = 0;
        q.per.forEach((p, k) => { const y0 = y(acc), y1 = y(acc + p.runs), last = k === q.per.length - 1; s += last ? column(cx - w / 2, y1, w, y0 - (k ? 2 : 0), teamColor(D, p.bat)) : `<rect x="${r1(cx - w / 2)}" y="${y1}" width="${w}" height="${Math.max(0, r1(y0 - y1))}" fill="${teamColor(D, p.bat)}"/>`; acc += p.runs; });
        const per = clamp(Math.floor(slot / 10), 2, 5); for (let k = 0; k < q.wkts; k++) s += dot(r1(cx + (k % per - (Math.min(q.wkts - Math.floor(k / per) * per, per) - 1) / 2) * 10), y(q.runs) - 9 - Math.floor(k / per) * 10, 4, COLOR.red, 'style="stroke-width:1.2"');
        s += T(cx, H - m.b + 16, W < 560 ? q.name.slice(0, 1) : q.name, 'middle'); if (!i || list[i - 1].day !== q.day) s += T(cx - (W < 560 ? 0 : slot / 2) + (W < 560 ? 0 : 6), H - 8, W < 560 ? `D${q.day}` : `Day ${q.day}`, W < 560 ? 'middle' : 'start', 'strong');
        tips.push({ t: `Day ${q.day}, ${q.name.toLowerCase()}`, rows: [...q.per.map(p => [teamColor(D, p.bat), `${p.runs}/${p.wkts}`, `${D.team(p.bat).name}, ${Calc.oversShort(p.balls)} overs`]), [null, Fmt.num(Calc.runRate(q.runs, q.balls), 2), 'an over']] });
        s += `<rect x="${r1(cx - slot / 2)}" y="${m.t}" width="${r1(slot)}" height="${H - m.t - m.b}" fill="transparent" data-tip="${i}"/>`; });
      return { H, svg: s, tips, legend: [...D.match.meta.teams.map(t => [teamColor(D, t), D.team(t).name, 'sq']), [COLOR.red, 'Wicket', 'dt']], label: 'Runs and wickets by session', table: { head: ['Session', 'Runs', 'Wickets', 'Overs', 'Run rate'], rows: list.map(q => [`Day ${q.day} ${q.name.toLowerCase()}`, q.runs, q.wkts, Calc.overs(q.balls), Fmt.num(Calc.runRate(q.runs, q.balls), 2)]) } };
    },

    form(D, o, W) {
      const c = Careers.of(D, o.pid, o.format), bowl = o.kind === 'bowl', list = (bowl ? c.bowl : c.bat).slice(-14), H = 190, m = { l: 4, r: 4, t: 24, b: 24 }, val = e => bowl ? e.wkts : e.runs, max = Math.max(bowl ? 4 : 40, ...list.map(val)), slot = (W - 8) / Math.max(list.length, 1), w = Math.min(24, slot - 4), y = scale(0, max, H - m.b, m.t), tips = [];
      if (!list.length) return { H: 40, svg: '', none: 'No innings recorded.', table: { head: [], rows: [] }, label: 'Recent form' };
      const s = L(0, H - m.b, W, H - m.b, 'ax') + list.map((e, i) => { const cx = m.l + slot * (i + 0.5); tips.push({ t: `${e.opp}, ${e.year || ''}${e.live ? ' (loaded match)' : ''}`, rows: bowl ? [[COLOR.steel, `${e.wkts}/${e.runs}`, `${Calc.overs(e.balls)} overs`]] : [[COLOR.steel, `${e.runs}${e.out ? '' : '*'}`, `off ${e.balls} balls`]] }); return column(cx - w / 2, y(val(e)), w, H - m.b, e.live ? COLOR.blue : COLOR.steel, e.live ? '' : 'fill-opacity=".55"') + T(cx, y(val(e)) - 6, val(e) + (bowl || e.out ? '' : '*'), 'middle', 'strong') + T(cx, H - 7, oppCode(e.opp), 'middle') + `<rect x="${r1(cx - slot / 2)}" y="0" width="${r1(slot)}" height="${H}" fill="transparent" data-tip="${i}"/>`; }).join('');
      return { H, svg: s, tips, legend: list.some(e => e.live) && list.some(e => !e.live) ? [[COLOR.blue, 'Loaded matches', 'sq'], [COLOR.steel, 'Career log', 'sq', 0.55]] : [], label: `Last ${list.length} innings`, table: { head: ['Opponent', 'Year', bowl ? 'Figures' : 'Runs', bowl ? 'Overs' : 'Balls'], rows: list.map(e => bowl ? [e.opp, e.year || '', `${e.wkts}/${e.runs}`, Calc.overs(e.balls)] : [e.opp, e.year || '', e.runs + (e.out ? '' : '*'), e.balls]), left: 1 } };
    },

    bowlerOvers(D, o, W) {
      const inn = D.innings.find(i => i.no === o.inn), bw = inn && inn.bowling.get(o.pid); if (!bw || !bw.overs.length) return { H: 40, svg: '', none: 'No overs with ball-by-ball data.', table: { head: [], rows: [] }, label: 'Overs bowled' };
      const H = 176, m = { l: 28, r: 4, t: 18, b: 34 }, list = bw.overs, own = v => v.balls.filter(b => b.bowler === o.pid), max = Math.max(8, ...list.map(v => sum(own(v), b => b.charged))) + 1, slot = (W - m.l - m.r) / list.length, w = Math.min(24, slot - 2), y = scale(0, max, H - m.b, m.t), tips = [], c = teamColor(D, inn.bowl);
      let s = ticks(max, 3).filter(Number.isInteger).map(t => L(m.l, y(t), W - m.r, y(t), t ? 'g' : 'ax') + T(m.l - 6, y(t) + 4, t, 'end')).join('') + T(W - m.r, H - 2, 'Innings over', 'end');
      list.forEach((v, i) => { const r = sum(own(v), b => b.charged), k = own(v).filter(b => b.w && BOWLER_WICKETS.includes(b.w.k)).length, cx = m.l + slot * (i + 0.5); tips.push({ t: `Over ${v.no + 1}${v.maiden ? ', maiden' : ''}`, rows: [[c, Fmt.plural(r, 'run'), 'conceded'], ...(k ? [[COLOR.red, Fmt.plural(k, 'wicket'), '']] : [])] }); s += column(cx - w / 2, y(r), w, H - m.b, c); for (let n = 0; n < k; n++) s += dot(r1(cx), y(r) - 7 - n * 9, 4, COLOR.red, 'style="stroke-width:1.2"'); if (slot > 20 || i % Math.ceil(24 / slot) === 0) s += T(cx, H - m.b + 15, v.no + 1, 'middle'); s += `<rect x="${r1(cx - slot / 2)}" y="${m.t}" width="${r1(slot)}" height="${H - m.t - m.b}" fill="transparent" data-tip="${i}"/>`; });
      return { H, svg: s, tips, legend: [[c, 'Runs conceded', 'sq'], [COLOR.red, 'Wicket', 'dt']], label: 'Runs conceded in each over', table: { head: ['Over', 'Runs', 'Wickets', 'Maiden'], rows: list.map(v => [v.no + 1, sum(own(v), b => b.charged), own(v).filter(b => b.w && BOWLER_WICKETS.includes(b.w.k)).length, v.maiden ? 'Yes' : '']) } };
    },
  };

  const oppCode = n => ({ 'West Indies': 'WI', 'New Zealand': 'NZ', 'South Africa': 'SA', 'Sri Lanka': 'SL' })[n] || n.slice(0, 3).toUpperCase();
  const ballTip = (D, b) => ({ t: `${b.label}  ${D.player(b.bowler).short} to ${D.player(b.striker).short}`, rows: [[b.w ? COLOR.red : b.six ? COLOR.gold : b.four ? COLOR.blue : COLOR.grey, Commentary.outcome(b), b.ev.sp ? `${b.ev.sp} km/h` : ''], ...(b.ev.le !== undefined ? [[null, `${b.ev.le} m`, Commentary.delivery(b)]] : [])] });

  /* ---------- Shared component and interaction layer ---------- */
  const tables = new Set();
  const keyOf = (name, o) => name + JSON.stringify(o);
  function legendHtml(l) {
    return l && l.length ? html`<div class="legend">${l.map(([c, t, k, op = 1]) => html`<span>${safe(k === 'dash' ? `<svg width="18" height="4" aria-hidden="true"><line x1="0" y1="2" x2="18" y2="2" stroke="${c}" stroke-width="2" stroke-dasharray="6 4"/></svg>` : k === 'dia' ? `<svg width="12" height="12" aria-hidden="true"><rect x="2" y="2" width="8" height="8" fill="${c}" transform="rotate(45 6 6)"/></svg>` : `<i class="${k === 'line' ? '' : k}" style="background:${c};opacity:${op}"></i>`)}${t}</span>`)}</div>` : '';
  }
  /** Markup for a chart panel. The drawing is filled in by mount(). */
  function panel(name, opts, { title, sub = '', cls = '', tools = '' }) {
    const k = keyOf(name, opts), on = tables.has(k);
    return html`<section class="panel ${cls}"><header><h2>${title}</h2>${sub ? html`<p>${sub}</p>` : ''}<div class="end">${tools}<div class="seg small" role="group" aria-label="View as"><button data-act="chart-view" data-arg="${k}" data-val="0" aria-pressed="${on ? 'false' : 'true'}">Chart</button><button data-act="chart-view" data-arg="${k}" data-val="1" aria-pressed="${on ? 'true' : 'false'}">Table</button></div></div></header>
      <div class="body"><figure class="chart" data-chart="${name}" data-opts="${JSON.stringify(opts)}"></figure></div></section>`;
  }
  const drawn = new WeakMap();
  function draw(el) {
    const D = Store.D, name = el.dataset.chart, o = JSON.parse(el.dataset.opts), W = Math.floor(el.clientWidth); if (!W) return;
    const c = defs[name](D, o, W); drawn.set(el, { c, W }); el.classList.toggle('near', !!c.near?.length);
    if (c.none) { el.innerHTML = html`<div class="empty">${c.none}</div>`.s; return; }
    if (tables.has(keyOf(name, o))) { el.innerHTML = html`<div class="chart-table"><table class="t"><thead><tr>${c.table.head.map((h, i) => html`<th class="${i < (c.table.left || 1) ? 'l' : ''}">${h}</th>`)}</tr></thead><tbody>${c.table.rows.map(r => html`<tr>${r.map((v, i) => html`<td class="${i < (c.table.left || 1) ? 'l' : ''}">${v}</td>`)}</tr>`)}</tbody></table></div>`.s; return; }
    el.innerHTML = legendHtml(c.legend).toString() + `<svg class="plot" viewBox="0 0 ${W} ${c.H}" height="${c.H}" role="img" tabindex="0" aria-label="${escapeHtml(c.label)}. Use the arrow keys to read values.">${c.svg}<line class="cross" visibility="hidden"/><circle class="ring" r="9" fill="none" stroke="${COLOR.ink}" stroke-width="2" visibility="hidden"/></svg>` + (c.foot ? html`<p class="note">${c.foot}</p>`.s : '');
  }
  const sizer = new ResizeObserver(list => { for (const { target } of list) { const d = drawn.get(target); if (!d || Math.abs(d.W - target.clientWidth) > 1) draw(target); } });
  function mount(root) { sizer.disconnect(); root.querySelectorAll('.chart').forEach(el => { draw(el); sizer.observe(el); }); }

  const tipEl = () => document.getElementById('tip');
  function showTip(t, x, y) {
    const el = tipEl(); el.replaceChildren(); const p = document.createElement('p'); p.textContent = t.t; el.append(p);
    for (const [c, v, l] of t.rows) { const d = document.createElement('div'); if (c) { const i = document.createElement('i'); i.style.background = c; d.append(i); } const b = document.createElement('b'); b.textContent = v; const s = document.createElement('span'); s.textContent = l; d.append(b, s); el.append(d); }
    const r = el.getBoundingClientRect(); el.style.left = clamp(x + 14 + r.width > innerWidth ? x - r.width - 14 : x + 14, 6, innerWidth - r.width - 6) + 'px'; el.style.top = clamp(y - r.height - 12 < 6 ? y + 18 : y - r.height - 12, 6, innerHeight - r.height - 6) + 'px'; el.classList.add('on');
  }
  function hideTip(svg) { tipEl().classList.remove('on'); if (svg) { svg.querySelector('.cross')?.setAttribute('visibility', 'hidden'); svg.querySelector('.ring')?.setAttribute('visibility', 'hidden'); } }
  /** Moves the reading to point i of whichever model the chart uses. */
  function focusPoint(el, svg, i, client) {
    const { c, W } = drawn.get(el), box = svg.getBoundingClientRect(), k = box.width / W, list = c.snap?.points || c.near || c.tips; if (!list || !list.length) return;
    i = clamp(i, 0, list.length - 1); el._i = i; const p = list[i];
    if (c.snap) { const l = svg.querySelector('.cross'); l.setAttribute('x1', p.x); l.setAttribute('x2', p.x); l.setAttribute('y1', c.snap.y0); l.setAttribute('y2', c.snap.y1); l.setAttribute('visibility', 'visible'); showTip(p, client?.x ?? box.left + p.x * k, client?.y ?? box.top + 60); }
    else if (c.near) { const r = svg.querySelector('.ring'); r.setAttribute('cx', p.x); r.setAttribute('cy', p.y); r.setAttribute('visibility', 'visible'); showTip(p.tip, client?.x ?? box.left + p.x * k, client?.y ?? box.top + p.y * k); }
    else { const m = svg.querySelector(`[data-tip="${i}"]`)?.getBoundingClientRect(); showTip(p, client?.x ?? m.left + m.width / 2, client?.y ?? m.top + 20); }
  }
  function nearest(el, svg, e, reach) {
    const { c, W } = drawn.get(el), box = svg.getBoundingClientRect(), k = W / box.width, x = (e.clientX - box.left) * k, y = (e.clientY - box.top) * k;
    if (c.snap) { let b = 0; c.snap.points.forEach((p, i) => { if (Math.abs(p.x - x) < Math.abs(c.snap.points[b].x - x)) b = i; }); return b; }
    if (c.near) { let b = -1, d = reach * reach; c.near.forEach((p, i) => { const q = (p.x - x) ** 2 + (p.y - y) ** 2; if (q < d) { d = q; b = i; } }); return b; }
    const t = e.target.closest?.('[data-tip]'); return t ? +t.dataset.tip : -1;
  }
  function listen(onBall) {
    const find = e => { const svg = e.target.closest?.('.chart svg.plot'); return svg ? [svg.closest('.chart'), svg] : null; };
    let last = null;
    document.addEventListener('pointermove', e => { const hit = find(e); if (!hit) { if (last) { hideTip(last); last = null; } return; } const [el, svg] = hit; last = svg; const i = nearest(el, svg, e, 18); if (i < 0) { hideTip(svg); svg.style.cursor = ''; } else { focusPoint(el, svg, i, { x: e.clientX, y: e.clientY }); svg.style.cursor = drawn.get(el).c.near ? 'pointer' : ''; } });
    document.addEventListener('click', e => { const hit = find(e); if (!hit) return; const [el, svg] = hit, c = drawn.get(el).c, i = nearest(el, svg, e, 22); if (c.near && i >= 0) { hideTip(svg); onBall(c.near[i].ball); } });
    document.addEventListener('keydown', e => { if (!e.target.matches?.('.chart svg.plot')) return; const el = e.target.closest('.chart'), c = drawn.get(el).c; if (['ArrowRight', 'ArrowLeft', 'Home', 'End'].includes(e.key)) { e.preventDefault(); focusPoint(el, e.target, e.key === 'Home' ? 0 : e.key === 'End' ? 1e9 : (el._i ?? -1) + (e.key === 'ArrowRight' ? 1 : -1)); } else if (e.key === 'Enter' && c.near && el._i >= 0) onBall(c.near[el._i].ball); else if (e.key === 'Escape') hideTip(e.target); });
    document.addEventListener('focusout', e => { if (e.target.matches?.('.chart svg.plot')) hideTip(e.target); });
    addEventListener('scroll', () => { if (last) hideTip(last); }, { passive: true });
  }
  return { defs, panel, mount, listen, hideTip: () => hideTip(), setTable: (k, on) => on ? tables.add(k) : tables.delete(k) };
})();

/* Shared selection of deliveries for wagon wheels, pitch maps and speeds. */
const Pick = {
  balls(D, o) {
    return D.allBalls.filter(b => (!o.inn || b.inn === +o.inn) && (!o.batter || b.striker === o.batter) && (!o.bowler || b.bowler === o.bowler) && (!o.kind || b.kind === o.kind)
      && (!o.hand || b.hand === o.hand) && (!o.result || (o.result === 'wicket' ? b.w : o.result === 'boundary' ? b.four || b.six : o.result === 'four' ? b.four : o.result === 'six' ? b.six : o.result === 'dot' ? !b.total : o.result === 'runs' ? b.bat > 0 && !b.four && !b.six : true)));
  },
};
