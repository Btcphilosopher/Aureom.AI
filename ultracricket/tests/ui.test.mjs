/* Drives the built index.html in Chromium. Run: node build.mjs && node --test tests/ui.test.mjs */
import test, { before, after } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import { ROOT } from './../tools/lib.mjs';
let chromium; try { ({ chromium } = await import('playwright')); } catch { ({ chromium } = createRequire(import.meta.url)('playwright')); }
const URL_ = pathToFileURL(path.join(ROOT, 'index.html')).href;
const VIEWS = ['match-centre', 'live-scoreboard', 'full-scorecard', 'commentary', 'ball-by-ball', 'partnerships', 'player-statistics', 'bowling-analysis', 'wagon-wheels', 'pitch-maps', 'session-analysis', 'match-graphs', 'team-comparison', 'series-statistics', 'historical-records', 'test-match-desk', 'limited-overs-desk', 'score-entry', 'data-integration'];
let browser; before(async () => { browser = await chromium.launch(); }); after(() => browser.close());

async function open(hash = '', viewport = { width: 1366, height: 900 }) {
  const ctx = await browser.newContext({ viewport }), page = await ctx.newPage(), errors = [];
  page.on('pageerror', e => errors.push(e.message)); page.on('console', m => { if (m.type() === 'error' && !/Failed to load resource/.test(m.text())) errors.push(m.text()); });
  await page.goto(URL_ + hash); await page.waitForSelector('#view > *');
  const settle = () => page.evaluate(() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r))));
  const u = {
    ctx, page, errors, settle,
    go: async v => { await page.evaluate(x => { location.hash = x; }, v); await page.waitForFunction(x => UI.view === x, v); await settle(); },
    act: async (name, arg) => { await page.locator(`#view [data-act="${name}"]${arg === undefined ? '' : `[data-arg="${arg}"]`}`).first().click(); await settle(); },
    run: async (...n) => { for (const x of n) await u.act('run', x); },
    ok: async name => { await page.locator(`#dlg [data-act="${name}"]`).last().click(); await settle(); },
    state: () => page.evaluate(() => { const { cur: c, S, pos, headline, innings } = Store.D; return { runs: c?.runs, wkts: c?.wkts, balls: c?.balls, inn: c?.no, closed: c?.closed, s: S.ends.s, n: S.ends.n, bowler: S.bowler, over: S.over?.legal ?? null, headline, lead: pos.lead, required: pos.required, target: c?.target, extras: c && { ...c.extras }, events: Store.match.events.length, bad: innings.length ? Engine.audit(Store.D).filter(x => !x.ok).length : 0, warn: Store.D.warnings.length }; }),
    text: sel => page.locator(sel).first().innerText(),
    close: async () => { assert.deepEqual(errors, []); await ctx.close(); },
  };
  return u;
}
async function newMatch(u, { overs = 2, format = 'T20', first = 'Oakfield', second = 'Riverside' } = {}) {
  await u.go('score-entry'); await u.act('new-match'); const p = u.page;
  await p.selectOption('#nm-format', format); if (format !== 'TEST') await p.fill('#nm-overs', String(overs));
  await p.fill('#nm-comp', 'Club Shield'); await p.fill('#nm-t1', first); await p.fill('#nm-t2', second); await p.click('#dlg [data-act="nm-fill"][data-arg="numbers"]'); await u.ok('nm-create');
  await u.act('start-innings');
}

test('opens in a populated, labelled Match Centre', async () => {
  const u = await open();
  assert.match(await u.text('.hero'), /South Africa[\s\S]*England/); assert.match(await u.text('.hero h1'), /England need 66 runs with 5 wickets remaining/);
  assert.match(await u.text('#source'), /Not live data[\s\S]*Demonstration/i); assert.equal(await u.page.evaluate(() => location.hash || UI.view), 'match-centre');
  await u.close();
});

test('every page renders for every kind of match, with working controls and no sideways scroll', { timeout: 120000 }, async () => {
  await Promise.all([360, 390, 768, 1024, 1440, 1920].map(async width => {
    const u = await open('', { width, height: 900 }), ids = width === 1440 ? ['demo-test', 'demo-t20', 'demo-odi', 'demo-test-1'] : ['demo-test', 'demo-t20'];
    for (const id of ids) { await u.page.evaluate(m => Store.select(m), id);
      for (const v of VIEWS) { await u.go(v); const r = await u.page.evaluate(() => ({ over: document.documentElement.scrollWidth - innerWidth, dead: [...document.querySelectorAll('[data-act]')].filter(x => !Actions[x.dataset.act]).length + [...document.querySelectorAll('[data-act-change]')].filter(x => !Changes[x.dataset.actChange]).length, junk: /NaN|undefined|\[object|Infinity/.test(document.getElementById('view').innerText), failed: /could not be shown/.test(document.getElementById('view').innerText) }));
        assert.ok(r.over <= 1, `${v} ${id} at ${width}: ${r.over}px too wide`); assert.equal(r.dead, 0, `${v}: control without an action`); assert.ok(!r.junk && !r.failed, `${v} ${id}`); } }
    await u.close();
  }));
});

test('navigation links and the phone menu work', async () => {
  const u = await open('', { width: 390, height: 844 });
  await u.page.click('.tabs-m button'); assert.equal(await u.page.evaluate(() => document.body.classList.contains('nav-open')), true);
  await u.page.click('#nav a[href="#pitch-maps"]'); await u.settle(); assert.match(await u.text('h1'), /Pitch maps/); assert.equal(await u.page.evaluate(() => document.body.classList.contains('nav-open')), false);
  await u.page.goBack(); await u.settle(); assert.equal(await u.page.evaluate(() => UI.view), 'match-centre');
  await u.close();
});

test('scoring: runs, strike, wides, no-balls, byes, wickets, overs and innings', async () => {
  const u = await open(); await newMatch(u); let a = await u.state(); assert.deepEqual([a.runs, a.wkts, a.balls], [0, 0, 0]);
  const [s, n] = [a.s, a.n];
  await u.run(1); a = await u.state(); assert.deepEqual([a.runs, a.balls, a.s, a.n], [1, 1, n, s], 'a single changes the strike');
  await u.act('mod', 'wd'); await u.run(0); a = await u.state(); assert.deepEqual([a.runs, a.balls, a.over, a.extras.wd], [2, 1, 1, 1], 'a wide adds a run but not a ball');
  await u.act('mod', 'nb'); await u.run(4); a = await u.state(); assert.deepEqual([a.runs, a.balls, a.extras.nb, a.s], [7, 1, 1, n], 'no-ball plus four off the bat');
  assert.match(await u.text('#view'), /Free hit/);
  await u.act('wicket'); assert.deepEqual(await u.page.locator('#wk-k option').allInnerTexts(), ['Run out', 'Obstructing the field', 'Hit the ball twice'], 'only free-hit dismissals are offered'); await u.ok('dlg-close');
  await u.act('mod', 'lb'); await u.run(1); a = await u.state(); assert.deepEqual([a.runs, a.balls, a.extras.lb, a.s], [8, 2, 1, s]);
  await u.act('wicket'); await u.page.selectOption('#wk-k', 'caught'); assert.equal(await u.page.locator('[data-act="wicket-ok"]').isDisabled(), true); await u.page.selectOption('#wk-f', { index: 3 }); await u.ok('wicket-ok');
  a = await u.state(); assert.deepEqual([a.runs, a.wkts, a.balls], [8, 1, 3]); assert.ok(a.s && a.s !== s && a.s !== n, 'the new batter is on strike');
  await u.page.keyboard.press('6'); await u.settle(); await u.page.keyboard.press('0'); await u.settle(); const before = await u.state(); await u.page.keyboard.press('2'); await u.settle();
  a = await u.state(); assert.deepEqual([a.runs, a.balls, a.over, a.bowler], [16, 6, null, null], 'six legal balls end the over'); assert.deepEqual([a.s, a.n], [before.n, before.s], 'strike changes at the end of the over');
  assert.match(await u.text('.prompt'), /End of over 1/); assert.equal(await u.page.locator('#sc-nextBowl option[disabled]').count(), 1, 'the last bowler cannot continue');
  assert.equal(a.bad, 0);
  for (const [v, re] of [['live-scoreboard', /16\s*\/1/], ['full-scorecard', /Extras[\s\S]*lb 1, w 1, nb 1[\s\S]*Total/], ['commentary', /End of over 1/], ['match-centre', /16\s*\/1/]]) { await u.go(v); assert.match(await u.text('#view'), re, v); }
  await u.go('score-entry'); await u.page.click('#start-over'); await u.settle(); await u.run(1, 1, 1, 1, 1, 1);
  a = await u.state(); assert.equal(a.closed, true); assert.equal(a.runs, 22); assert.match(await u.text('#view'), /Start the next innings/);
  await u.act('start-innings'); a = await u.state(); assert.deepEqual([a.inn, a.target, a.required], [2, 23, 23]);
  await u.run(6, 6, 6, 4); a = await u.state(); assert.equal(a.required, 1); assert.match(a.headline, /need 1 run from 8 balls with 10 wickets remaining/);
  await u.run(1); a = await u.state(); assert.match(a.headline, /won by 10 wickets/); assert.equal(a.bad + a.warn, 0);
  await u.close();
});

test('undo returns the whole match to its earlier state and is logged', async () => {
  const u = await open('#score-entry'); const snap = () => u.page.evaluate(() => JSON.stringify([Store.D.headline, Adapters.scorecardCsv(Store.D), Store.D.S.ends, Store.D.S.bowler, Store.D.feed.length])), a = await snap();
  await u.run(4); assert.notEqual(await snap(), a); await u.act('undo'); assert.equal(await snap(), a);
  await u.act('wicket'); await u.page.selectOption('#wk-k', 'bowled'); await u.ok('wicket-ok'); assert.equal((await u.state()).wkts, 6); await u.act('undo'); assert.equal(await snap(), a);
  assert.match(await u.text('.log'), /Undo delivery[\s\S]*Wicket[\s\S]*Undo delivery[\s\S]*Delivery/);
  await u.close();
});

test('graphs, statistics and tables follow the match state', async () => {
  const u = await open('#match-graphs'), draw = name => u.page.locator(`.chart[data-chart="${name}"] svg.plot`).first().innerHTML(), was = {};
  for (const n of ['worm', 'manhattan', 'runrate', 'lead']) was[n] = await draw(n);
  await u.page.evaluate(() => { Entry.record({ t: 'ball', r: 6, bd: 6, an: 300, di: 80, le: 5, ln: 10, sp: 88 }); }); await u.settle();
  for (const n of Object.keys(was)) assert.notEqual(await draw(n), was[n], `${n} redraws`);
  await u.go('wagon-wheels'); assert.match(await u.text('.kpis'), /Sixes\s*3/); await u.go('pitch-maps'); assert.match(await u.text('#view'), /280 deliveries/);
  await u.go('player-statistics'); await u.page.evaluate(() => Actions.player('E7')); await u.settle(); assert.match(await u.text('#view'), /Daniel Ormsby/);
  await u.go('match-graphs'); await u.page.locator('[data-act="chart-view"][data-val="1"]').first().click(); await u.settle(); assert.ok(await u.page.locator('.chart-table tbody tr').count() > 40, 'table view');
  const box = await u.page.locator('.chart[data-chart="manhattan"] svg.plot').boundingBox(); await u.page.mouse.move(box.x + 200, box.y + 80); assert.match(await u.text('#tip'), /over/i, 'hover reading');
  await u.close();
});

test('Test match: lead, target, follow-on and sessions', async () => {
  const u = await open(); await u.page.click('[data-act="seek"] >> text=Stumps, day 2'); await u.settle();
  let a = await u.state(); assert.equal(a.lead, 63); assert.match(await u.text('.hero h1'), /South Africa lead by 63 runs/); assert.match(await u.text('.hero'), /England led by 20 runs after the first innings/);
  await u.page.click('[data-act="seek"] >> text=Match complete'); await u.settle(); assert.match(await u.text('.hero h1'), /England won by 3 wickets/);
  await newMatch(u, { format: 'TEST' }); await u.run(4, 4, 4); await u.act('end-innings', 'declared'); await u.ok('dlg-ok'); assert.match((await u.state()).headline, /12|first innings|trail/i);
  await u.page.evaluate(() => { Store.undoAction(); for (let i = 0; i < 60; i++) { if (!Store.D.S.bowler) Store.commit([{ t: 'bowler', p: Entry.suggestedBowler(Store.D) }], 'x', ''); Store.commit([{ t: 'ball', r: 4, bd: 4 }], 'x', ''); } }); await u.settle();
  await u.act('end-innings', 'declared'); await u.ok('dlg-ok'); await u.act('start-innings'); await u.run(1); await u.go('test-match-desk'); assert.match(await u.text('#view'), /need 52 more to avoid it/);
  await u.go('score-entry'); await u.act('end-innings', 'all out'); await u.ok('dlg-ok'); assert.match(await u.text('.prompt'), /follow-on \(200 or more\) may be enforced/);
  const sides = await u.page.locator('#sc-bat option').allInnerTexts(); assert.ok(sides.some(x => /follow on/.test(x))); await u.page.selectOption('#sc-bat', { label: sides.find(x => /follow on/.test(x)) }); await u.settle(); await u.act('start-innings');
  a = await u.state(); assert.equal(a.inn, 3); assert.equal(await u.page.evaluate(() => Store.D.cur.followOn), true); assert.equal(a.lead, -251);
  await u.run(0, 0, 0, 0, 0, 0); await u.act('break', 'Lunch'); assert.match(await u.text('#view'), /Lunch, day 1/); await u.act('session'); assert.match(await u.text('#view'), /Day 1, afternoon session/);
  await u.close();
});

test('scoring details: retirements, penalties, tracking and simulation', async () => {
  const u = await open('#score-entry'), p = u.page;
  await p.locator('summary').first().click(); await p.locator('svg[data-track="pitch"]').click({ position: { x: 150, y: 130 } }); await u.settle(); await p.locator('svg[data-track="field"]').click({ position: { x: 60, y: 90 } }); await u.settle(); await p.fill('#sc-sp', '131'); await p.fill('#sc-txt', 'Whipped away off the toes.'); await u.run(2);
  const b = await p.evaluate(() => Store.D.allBalls.at(-1).ev); assert.ok(b.le > 0 && b.an !== undefined && b.di > 0 && +b.sp === 131); await u.go('commentary'); assert.match(await u.text('#view'), /Whipped away off the toes/);
  await u.page.fill('#com-q', 'Whipped away off the toes'); await u.settle(); assert.equal(await p.locator('#view .feed').first().locator('li').count(), 1); assert.equal(await p.evaluate(() => document.activeElement.id), 'com-q', 'typing keeps the cursor');
  await p.locator('.feed .ball').first().click(); assert.match(await u.text('#dlg'), /Classification/); await p.keyboard.press('Escape');
  await u.go('score-entry'); let a = await u.state(); await u.act('penalty'); await u.ok('penalty-ok'); assert.equal((await u.state()).bad, 0);
  await u.act('retire'); await u.ok('retire-ok'); assert.match(await u.text('.prompt'), /Select the incoming batter/); await u.act('send-batter'); a = await u.state(); assert.ok(a.s && a.n);
  await u.act('sim', 'over'); await u.act('sim', 'innings'); a = await u.state(); assert.equal(a.bad + a.warn, 0); assert.match(a.headline, /won|drawn|tied/i);
  await u.close();
});

test('export and import reproduce the match; bad files are refused', async () => {
  const u = await open('#data-integration'), p = u.page, head = (await u.state()).headline;
  const text = async k => { await u.act('export', k); const t = await p.inputValue('#export-text'); await u.ok('dlg-close'); return t; };
  const json = await text('json'), balls = await text('balls'), card = await text('card'), load = async t => { if (!await p.evaluate(() => document.getElementById('paste').closest('details').open)) await p.click('summary >> text=Paste data instead'); await p.locator('#paste').focus();
    const ms = await p.evaluate(text => { const dt = new DataTransfer(); dt.setData('text/plain', text); const t0 = performance.now(), el = document.getElementById('paste'); if (el.dispatchEvent(new ClipboardEvent('paste', { clipboardData: dt, bubbles: true, cancelable: true }))) el.value = text; el.getBoundingClientRect(); return performance.now() - t0; }, t); assert.ok(ms < 3000, `paste took ${ms} ms`);
    await u.act('paste'); await p.waitForFunction(() => App.providers.file.status !== 'loading'); await u.settle(); };
  for (const [t, kind] of [[json, /UltraCricket JSON accepted/], [balls, /CSV accepted/i], [card, /CSV accepted/i]]) { await load(t); assert.match(await u.text('#view'), kind); assert.equal((await u.state()).headline, head); assert.match(await u.text('#source'), /Imported file/i); }
  const n = await p.evaluate(() => Store.list().length); await load('{"info":1'); assert.match(await u.text('#view .problem'), /not valid JSON/); await load(card.replace(',63,', ',64,')); assert.match(await u.text('#view .problem'), /add up to 248, but the total is given as 247/); assert.equal(await p.evaluate(() => Store.list().length), n);
  await p.setInputFiles('#file-in', { name: 'match.json', mimeType: 'application/json', buffer: Buffer.from(json) }); await p.waitForFunction(k => Store.list().length > k, n);
  const [dl] = await Promise.all([p.waitForEvent('download'), (async () => { await u.act('export', 'json'); await u.ok('export-save'); })()]); assert.match(dl.suggestedFilename(), /^rsa-eng-3rd-test\.json$/);
  await u.close();
});

test('data feed: loads, refreshes, reports errors and never stores the key', async () => {
  const u = await open('#data-integration'), p = u.page; const full = await p.evaluate(() => Adapters.toJson(Store.match)); let mode = 'ok', key = null, body = full;
  await u.ctx.route('https://feed.example/**', r => { key = r.request().headers()['x-api-key'] ?? key; const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' }; return r.request().method() === 'OPTIONS' ? r.fulfill({ status: 204, headers: cors }) : mode === 'ok' ? r.fulfill({ status: 200, headers: cors, contentType: 'application/json', body }) : r.fulfill({ status: mode, headers: cors, body: '' }); });
  await p.fill('#feed-url', 'http://feed.example/m'); await u.act('feed-load'); await p.waitForSelector('.problem'); assert.match(await u.text('.problem'), /https/);
  await p.fill('#feed-url', 'https://feed.example/m'); await p.fill('#feed-header', 'X-Api-Key'); await p.fill('#feed-key', 'secret-123'); await u.act('feed-load'); await p.waitForFunction(() => Store.match.source === 'provider'); await u.settle();
  assert.equal(key, 'secret-123'); assert.match(await u.text('#source'), /Updated[\s\S]*Data feed/i);
  const j = JSON.parse(full); j.match.events.push({ t: 'ball', r: 4, bd: 4 }); body = JSON.stringify(j); const was = await u.state(); await u.act('feed-load'); await p.waitForFunction(r => Store.D.cur.runs === r + 4, was.runs); assert.equal(await p.evaluate(() => Store.list().filter(m => m.source === 'provider').length), 1);
  mode = 401; await u.act('feed-load'); await p.waitForSelector('.problem'); assert.match(await u.text('.problem'), /refused the key/); assert.equal((await u.state()).runs, was.runs + 4, 'the last good data stays');
  await p.waitForTimeout(400); assert.ok(!(await p.evaluate(() => JSON.stringify(localStorage))).includes('secret-123'));
  await u.act('feed-stop'); assert.equal(await p.evaluate(() => UI.get('data.key')), ''); await u.close();
});

test('DLS is calculated only from supplied figures', async () => {
  const u = await open(), p = u.page; await p.selectOption('#match-select', 'demo-odi'); await u.settle(); await u.go('limited-overs-desk');
  assert.match(await u.text('#view'), /No target calculated/); const S = +(await p.inputValue('#dls-s')); await p.fill('#dls-r1', '100'); await p.fill('#dls-r2', '80'); await u.settle();
  const par = Math.floor(S * 0.8); assert.match(await u.text('#view'), new RegExp(`Par ${par}\\. Target ${par + 1}\\.`)); assert.equal(await p.locator('[data-act="dls-apply"]').isDisabled(), true);
  await p.fill('#dls-src', 'Match referee'); await u.settle(); await u.act('dls-apply'); await u.ok('dlg-ok'); assert.equal((await u.state()).target, par + 1);
  await p.fill('#dls-csv', '10,50,40'); await u.act('dls-table'); assert.match(await u.text('#toast'), /needs 11 numbers/); await u.close();
});

test('work is kept after a reload, and can be restored or cleared', async () => {
  const u = await open('#score-entry'); await u.run(6); const a = await u.state(); await newMatch(u, { overs: 5 }); await u.run(2); await u.page.waitForTimeout(400); await u.page.reload(); await u.page.waitForSelector('#view > *');
  let b = await u.state(); assert.equal(b.runs, 2); await u.page.selectOption('#match-select', 'demo-test'); await u.settle(); b = await u.state(); assert.equal(b.runs, a.runs);
  await u.act('demo-reset'); await u.ok('dlg-ok'); assert.equal((await u.state()).runs, a.runs - 6);
  await u.go('data-integration'); await u.act('delete-match'); await u.ok('dlg-ok'); assert.equal(await u.page.evaluate(() => Store.list().length), 5);
  await u.close();
});

test('historical records filter together', async () => {
  const u = await open('#historical-records'), p = u.page, count = async () => +(await p.locator('text=/\\d+ in this selection/').first().innerText()).match(/\d+/)[0], all = await count();
  await p.selectOption('#rec-fmt', 'TEST'); await u.settle(); const tests = await count(); assert.ok(tests < all); await p.fill('#rec-player', 'Rabada'); await u.settle(); assert.ok(await count() < tests);
  await p.selectOption('#rec-year', '2025'); await u.settle(); assert.match(await u.text('#view'), /No matches in this selection/); await u.act('clear-ns', 'rec'); assert.equal(await count(), all); await p.check('#rec-sample'); await u.settle(); assert.equal(await count(), all + 2); await u.close();
});

test('run outs, stumpings and changed ends keep the right batters at the right ends', async () => {
  const u = await open(), p = u.page; await newMatch(u, { overs: 5 }); let a = await u.state(); const [s, n] = [a.s, a.n];
  await u.act('swap'); a = await u.state(); assert.deepEqual([a.s, a.n], [n, s]); await u.act('swap');
  await u.act('wicket'); await p.selectOption('#wk-k', 'run out'); await p.selectOption('#wk-out', n); await p.selectOption('#wk-f', { index: 2 }); await p.selectOption('#wk-runs', '1'); const next = await p.inputValue('#wk-next'); await u.ok('wicket-ok');
  a = await u.state(); assert.deepEqual([a.runs, a.wkts, a.balls], [1, 1, 1]); assert.deepEqual(new Set([a.s, a.n]), new Set([s, next])); assert.equal(await p.evaluate(x => Store.D.cur.batting.get(x).runs, s), 1, 'the completed run counts to the striker');
  assert.equal(await p.evaluate(() => [...Store.D.cur.bowling.values()][0].wkts), 0, 'a run out is not credited to the bowler');
  await u.act('mod', 'wd'); await u.act('wicket'); assert.deepEqual((await p.locator('#wk-k option').allInnerTexts()).sort(), ['Hit wicket', 'Obstructing the field', 'Run out', 'Stumped']); await p.selectOption('#wk-k', 'stumped'); await u.ok('wicket-ok');
  a = await u.state(); assert.deepEqual([a.runs, a.wkts, a.balls, a.extras.wd], [2, 2, 1, 1], 'stumped off a wide: a wicket and a run, but no ball');
  await u.go('full-scorecard'); assert.match(await u.text('#view'), /run out \(/); assert.match(await u.text('#view'), /st /); assert.equal(a.bad, 0); await u.close();
});

test('reviews, dropped catches, absent batters, notes, draws and no results', async () => {
  const u = await open('#score-entry'), p = u.page; await p.locator('summary').first().click();
  await p.selectOption('#sc-drop', { index: 2 }); await p.selectOption('#sc-rvBy', 'RSA'); await u.settle(); await p.selectOption('#sc-rvRes', { index: 1 }); await u.settle(); await u.run(0);
  const ev = await p.evaluate(() => Store.D.allBalls.at(-1).ev); assert.ok(ev.drop && ev.rv.by === 'RSA'); assert.equal(await p.evaluate(() => Store.D.warnings.length), 0);
  await u.go('commentary'); await p.locator('#view [data-act="set"][data-val="reviews"], #view button:has-text("Reviews")').first().click(); await u.settle(); assert.match(await u.text('#view .feed'), /review/i);
  await p.fill('#note-text', 'Field spread for the new batter <b>now</b>'); await u.act('note'); assert.match(await p.evaluate(() => Store.D.feed.at(-1).text), /<b>now/); await p.locator('#view').getByRole('button', { name: 'All commentary', exact: true }).first().click(); await u.settle(); assert.match(await u.text('#view .feed'), /<b>now<\/b>/, 'notes are shown as plain text, not markup');
  await u.go('score-entry'); const el = await p.evaluate(() => Store.D.api.eligible().length); await u.act('absent'); await u.ok('absent-ok'); assert.equal(await p.evaluate(() => Store.D.api.eligible().length), el - 1);
  await u.act('finish-match'); await u.ok('dlg-ok'); assert.match((await u.state()).headline, /drawn/i); await u.act('undo-action'); assert.match((await u.state()).headline, /England need/);
  await p.selectOption('#match-select', 'demo-t20'); await u.settle(); await u.act('finish-match'); await u.ok('dlg-ok'); assert.match((await u.state()).headline, /no result/i); await u.close();
});

test('new match: typed squads are checked, then used', async () => {
  const u = await open('#score-entry'), p = u.page; await u.act('new-match'); await p.fill('#nm-t1', 'Harbour CC'); await p.fill('#nm-t2', 'harbour cc'); await u.ok('nm-create'); assert.match(await u.text('#nm-error'), /need different names[\s\S]*between 2 and 16/);
  await p.fill('#nm-t2', 'Hill Top'); const names = q => Array.from({ length: 11 }, (_, i) => `${q} Player ${String.fromCharCode(65 + i)}, ${i % 2 ? 'LHB' : 'RHB'}, ${i > 6 ? 'Left-arm orthodox' : ''}${i === 0 ? ', captain' : i === 5 ? ', keeper' : ''}`).join('\n');
  await p.fill('#nm-p1', names('H')); await p.fill('#nm-p2', names('T')); await p.fill('#nm-overs', '0'); await u.ok('nm-create'); assert.match(await u.text('#nm-error'), /whole number from 1 to 20/); await p.fill('#nm-overs', '3'); await u.ok('nm-create');
  for (const v of VIEWS) { await u.go(v); assert.ok(!/NaN|undefined|could not be shown/.test(await u.text('#view')), `${v} before a ball is bowled`); }
  await u.go('score-entry'); await u.act('start-innings'); await u.run(0); for (const v of VIEWS) { await u.go(v); assert.ok(!/NaN|undefined|Infinity|could not be shown/.test(await u.text('#view')), `${v} after one ball`); }
  assert.equal(await p.evaluate(() => Store.D.team('T1').captain), 'T1P1'); await u.close();
});

test('demonstration replay plays, steps and seeks', async () => {
  const u = await open(), p = u.page, n = () => p.evaluate(() => Store.D.allBalls.length), a = await n(); await u.act('replay-step'); assert.equal(await n(), a + 1);
  await u.act('replay-play'); await p.waitForFunction(x => Store.D.allBalls.length > x, a + 1, { timeout: 5000 }); await u.act('replay-play'); const b = await n(); await p.waitForTimeout(1400); assert.equal(await n(), b, 'pause stops it');
  await p.locator('input[data-act-change="seek-range"]').evaluate(el => { el.value = 700; el.dispatchEvent(new Event('change', { bubbles: true })); }); await u.settle(); assert.ok(await n() < a); assert.equal((await u.state()).bad, 0); await u.close();
});

test('full screen, chart keys and keyboard-only use', async () => {
  const u = await open('#live-scoreboard'), p = u.page; await u.act('fullscreen'); await p.waitForFunction(() => document.fullscreenElement?.id === 'view'); await p.evaluate(() => document.exitFullscreen());
  await u.go('match-graphs'); const c = p.locator('.chart[data-chart="worm"] [tabindex="0"]').first(); await c.focus(); await p.keyboard.press('ArrowRight'); await p.keyboard.press('ArrowRight'); assert.match(await u.text('#tip'), /over/i);
  await p.goto(URL_); await p.waitForSelector('#view > *'); await p.keyboard.press('Tab'); assert.match(await p.evaluate(() => document.activeElement.textContent), /Skip/i);
  const bad = await p.evaluate(() => [...document.querySelectorAll('button, a[href], input, select, textarea')].filter(x => x.checkVisibility() && !(x.innerText?.trim() || x.getAttribute('aria-label') || x.labels?.length || x.title)).map(x => x.outerHTML.slice(0, 120))); assert.deepEqual(bad, [], 'every control has a name'); await u.close();
});

test('a feed refreshes by itself; clearing removes everything saved', async () => {
  const u = await open('#data-integration'), p = u.page; const j = JSON.parse(await p.evaluate(() => Adapters.toJson(Store.match))); let hits = 0;
  await u.ctx.route('https://feed.example/**', r => { hits++; j.match.events.push({ t: 'ball', r: 0 }); return r.fulfill({ status: 200, headers: { 'access-control-allow-origin': '*' }, contentType: 'application/json', body: JSON.stringify(j) }); });
  await p.fill('#feed-url', 'https://feed.example/m');
  const opts = await p.locator('#data-every option').evaluateAll(o => o.map(x => +x.value)); assert.ok(opts.some(x => x > 0)); await p.selectOption('#data-every', String(Math.min(...opts.filter(x => x > 0)))); await p.clock.install(); await u.act('feed-load'); await p.waitForFunction(() => Store.match.source === 'provider'); await p.clock.runFor(Math.min(...opts.filter(x => x > 0)) * 1000 + 500); await p.waitForTimeout(300); assert.ok(hits >= 2, `refreshed ${hits} times`);
  await u.act('wipe'); await u.ok('dlg-ok'); await p.clock.runFor(1000); assert.equal(await p.evaluate(() => Store.list().length), 5); assert.equal((await u.state()).runs, 184); await u.close();
});

test('exports use the host when the page runs in a viewer that manages downloads', async () => {
  for (const [mode, expect] of [['ok', /saved$/], ['declined', /^Not saved$/], ['none', null]]) {
    const u = await open(), p = u.page; await p.addInitScript(m => { window.saved = []; window.claude = { use: async () => m === 'none' ? null : { save: async r => { if (m === 'declined') throw { code: 'declined' }; window.saved.push(r); return { status: 'saved' }; } } }; }, mode);
    await p.goto(URL_ + '#data-integration'); await p.reload(); await p.waitForSelector('#view > *'); await u.act('export', 'json');
    if (!expect) { assert.equal(await p.locator('[data-act="export-save"]').count(), 0); assert.match(await u.text('#dlg'), /copy the text instead/); }
    else { await u.ok('export-save'); assert.match(await u.text('#toast'), expect); assert.equal(await p.evaluate(() => window.saved.length), mode === 'ok' ? 1 : 0); }
    await u.close();
  }
});
