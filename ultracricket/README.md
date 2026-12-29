# UltraCricket

Cricket scoring, match centre and analysis in one HTML file. Open `index.html` in a browser; it needs no server, account or connection.

## Using it

- It opens on a **demonstration** Test between England and South Africa. The players, grounds, officials and every ball are invented, and the page says so throughout.
- **Score Entry** records deliveries, wickets, breaks and innings. Every page is worked out from that record, so all of them change at once. Undo removes the last delivery.
- **Data and Integration** imports and exports matches, and can read a licensed data feed.
- Matches are saved in the browser's local storage. Export anything you want to keep.

## Data formats

| Format | Import | Export |
|---|---|---|
| UltraCricket JSON (every event) | yes | yes |
| Ball-by-ball CSV | yes | yes |
| Scorecard CSV | yes | yes |
| Cricsheet JSON | yes | no |

An imported match is replayed through the scoring engine and refused if its totals do not add up.

A feed must be an `https` address that you are licensed to use, returns one of these formats and allows requests from the browser (CORS). The key is held in memory only and is never saved.

## Limits to know about

- **DLS:** no resource table is included and none is estimated. A target is calculated only from resource figures you enter.
- **Historical Records:** real results and records compiled by hand, with head-to-head results to 20 December 2026 and all-time marks to the end of 2025. Check them against an official source before publishing.

## Development

`index.html` is built from `src/`. Edit the source, not the built file.

```bash
node build.mjs
```

```bash
node --test tests/engine.test.mjs
```

The browser tests need Playwright with Chromium, and run against the built file.

```bash
node --test tests/ui.test.mjs
```

| Path | Contents |
|---|---|
| `src/js/10-calc.js` | Cricket arithmetic. Overs are always counted in legal balls |
| `src/js/20-engine.js` | Turns a list of events into the full match state |
| `src/js/30-simulate.js` | Probability model for the demonstration and the Simulate buttons |
| `src/js/40-adapters.js` | Import, export and feed providers |
| `src/js/45-store.js` | Matches, undo, audit log and saving |
| `src/js/50-charts.js` | Charts, drawn from the match state |
| `src/js/6*-views-*.js` | Pages |
| `src/js/90-app.js` | Navigation, dialogs and actions |
| `src/data/` | Demonstration matches and historical records |
| `tools/generate-demo.mjs` | Rebuilds the demonstration matches |

The Inter typeface is embedded under the SIL Open Font License; see `assets/Inter-LICENSE.txt`.
