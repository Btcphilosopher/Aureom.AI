/* ============================================================
   CALC — every statistical formula in the product, once.
   Overs are ALWAYS held as whole legal balls. "12.4" is a label
   for 76 balls and is never used as a decimal.
   ============================================================ */
const BALLS_PER_OVER = 6;

const Calc = {
  /** 76 → "12.4" */
  overs(balls) { return `${Math.floor(balls / BALLS_PER_OVER)}.${balls % BALLS_PER_OVER}`; },
  /** 72 → "12", 76 → "12.4" */
  oversShort(balls) { return balls % BALLS_PER_OVER ? Calc.overs(balls) : String(balls / BALLS_PER_OVER); },
  /** "12.4" → 76. Returns NaN for impossible notation such as "12.7". */
  oversToBalls(text) {
    const m = /^\s*(\d+)(?:\.(\d))?\s*$/.exec(String(text));
    if (!m) return NaN;
    const part = m[2] ? Number(m[2]) : 0;
    return part >= BALLS_PER_OVER ? NaN : Number(m[1]) * BALLS_PER_OVER + part;
  },

  ratio: (a, b, k = 1) => b > 0 ? (a / b) * k : null,
  strikeRate: (runs, ballsFaced) => Calc.ratio(runs, ballsFaced, 100),
  battingAverage: (runs, dismissals) => Calc.ratio(runs, dismissals),
  bowlingAverage: (runs, wickets) => Calc.ratio(runs, wickets),
  economy: (runs, legalBalls) => Calc.ratio(runs, legalBalls, BALLS_PER_OVER),
  bowlingStrikeRate: (legalBalls, wickets) => Calc.ratio(legalBalls, wickets),
  runRate: (runs, legalBalls) => Calc.ratio(runs, legalBalls, BALLS_PER_OVER),
  requiredRate: (runsRequired, ballsLeft) => runsRequired <= 0 ? 0 : Calc.ratio(runsRequired, ballsLeft, BALLS_PER_OVER),
  percentage: (part, whole) => Calc.ratio(part, whole, 100),

  /** How one delivery divides between batter, bowler and extras. */
  tally(ev) {
    const bat = ev.r || 0, wd = ev.wd || 0, nb = Number(ev.nb) || 0, b = ev.b || 0, lb = ev.lb || 0;
    return {
      bat, wd, nb, b, lb,
      extras: wd + nb + b + lb,
      total: bat + wd + nb + b + lb,
      legal: !wd && !nb,             // counts towards the over
      faced: !wd,                    // counts as a ball faced by the striker
      charged: bat + wd + nb,        // runs against the bowler
      crossed: bat + b + lb + (wd ? wd - 1 : 0) + (nb ? nb - 1 : 0), // runs actually run; odd → strike changes
    };
  },
  inningsTotal: (batRuns, extras) => batRuns + extras.b + extras.lb + extras.wd + extras.nb + extras.pen,

  /** Runs by `team` minus runs by everyone else over the innings list. */
  lead(innings, team) { return sum(innings, i => i.bat === team ? i.runs : -i.runs); },

  followOnThreshold(days) { return days >= 5 ? 200 : days >= 3 ? 150 : days === 2 ? 100 : 75; },

  partnership(p) {
    return { rate: Calc.runRate(p.runs, p.balls), shareA: Calc.percentage(p.aRuns, p.runs), shareB: Calc.percentage(p.bRuns, p.runs) };
  },

  /**
   * DLS Standard Edition arithmetic. Resource percentages are inputs — this
   * application never supplies them. Returns null until all are present.
   */
  dls({ s, r1, r2, g }) {
    if (![s, r1, r2].every(Number.isFinite) || r1 <= 0 || r2 < 0 || r1 > 100 || r2 > 100) return null;
    let par;
    if (r2 < r1) par = s * r2 / r1;
    else if (r2 === r1) par = s;
    else { if (!Number.isFinite(g)) return null; par = s + g * (r2 - r1) / 100; }
    return { par: Math.floor(par + 1e-9), target: Math.floor(par + 1e-9) + 1, exact: par };
  },
};

/** Match results from innings totals. Shared by live matches and the archive. */
const Results = {
  /**
   * innings: [{bat, runs, wkts, closed}] in the order played.
   * Returns null while the match is undecided.
   */
  resolve({ format, innings, teams, target = null, ballsLeft = null }) {
    const n = innings.length;
    if (n < 2) return null;
    const last = innings[n - 1], other = teams.find(t => t !== last.bat);
    const win = (winner, by, margin, extra = {}) => ({ winner, by, margin, ...extra });
    if (format !== 'TEST') {
      const tgt = target ?? innings[0].runs + 1;
      if (last.runs >= tgt) return win(last.bat, 'wickets', 10 - last.wkts, { ballsLeft });
      if (!last.closed) return null;
      return last.runs === tgt - 1 ? { tie: true } : win(other, 'runs', tgt - 1 - last.runs);
    }
    if (n < 3) return null;
    const lead = Calc.lead(innings, last.bat);
    if (n === 3) return last.closed && lead < 0 ? win(other, 'innings', -lead) : null;
    if (lead > 0) return win(last.bat, 'wickets', 10 - last.wkts);
    if (!last.closed) return null;
    return lead === 0 ? { tie: true } : win(other, 'runs', -lead);
  },
  text(result, nameOf) {
    if (!result) return '';
    if (result.tie) return 'Match tied';
    if (result.draw) return 'Match drawn';
    if (result.none) return 'No result';
    const who = nameOf(result.winner);
    if (result.by === 'innings') return `${who} won by an innings and ${Fmt.plural(result.margin, 'run')}`;
    if (result.by === 'runs') return `${who} won by ${Fmt.plural(result.margin, 'run')}`;
    return `${who} won by ${Fmt.plural(result.margin, 'wicket')}`;
  },
};

/** Field geometry and pitch bands shared by charts, commentary and tables. */
const Geometry = {
  /* Ground angle: degrees clockwise from straight back past the bowler,
     seen from the batter. For a right-hander 90° is point, 270° square leg. */
  SECTORS: ['Long off', 'Cover', 'Point', 'Third', 'Fine leg', 'Square leg', 'Midwicket', 'Long on'],
  relative: (ang, hand) => hand === 'L' ? (360 - ang) % 360 : ((ang % 360) + 360) % 360,
  sector(ang, hand) { return Math.floor(Geometry.relative(ang, hand) / 45) % 8; },
  position(ang, hand, dist = 0) {
    const a = Geometry.relative(ang, hand), deep = dist > 45;
    const table = [[18, 'straight'], [40, deep ? 'long off' : 'mid-off'], [64, 'extra cover'], [84, deep ? 'deep cover' : 'cover'],
      [104, deep ? 'deep point' : 'point'], [130, 'backward point'], [168, deep ? 'deep third' : 'gully'], [192, 'fine behind the keeper'],
      [225, 'fine leg'], [254, 'backward square leg'], [280, deep ? 'deep square leg' : 'square leg'], [318, deep ? 'deep midwicket' : 'midwicket'],
      [344, deep ? 'long on' : 'mid-on'], [361, 'straight']];
    return table.find(([lim]) => a < lim)[1];
  },
  /* Length is metres from the batter's stumps to where the ball pitched. */
  LENGTHS: {
    pace: [['Yorker', 0, 2], ['Full', 2, 6], ['Good', 6, 8.5], ['Back of a length', 8.5, 11], ['Short', 11, 21]],
    spin: [['Yorker', 0, 2], ['Full', 2, 4], ['Good', 4, 6], ['Back of a length', 6, 8], ['Short', 8, 21]],
  },
  length(le, kind) { return (Geometry.LENGTHS[kind].find(([, a, b]) => le >= a && le < b) || Geometry.LENGTHS[kind][4])[0]; },
  /* Line is centimetres from middle stump, positive to the batter's right. */
  LINES: ['Wide of off', 'Outside off', 'On the stumps', 'Down leg'],
  line(ln, hand) {
    const x = hand === 'L' ? -ln : ln;
    return x > 45 ? 'Wide of off' : x > 12 ? 'Outside off' : x >= -12 ? 'On the stumps' : 'Down leg';
  },
};
