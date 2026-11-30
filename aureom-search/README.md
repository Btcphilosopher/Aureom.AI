# AUREOM SEARCH

*Find clearly. Think further.*

An independent search workspace that runs entirely in your browser from a single file. It uses a real inverted index with documented BM25F ranking, and it searches 176 bundled illustrative documents plus anything you import. Results come with highlighted snippets and a "Why this result?" explanation. It needs no installation, build step, account or API key.

## Quick start

**Open the file directly.** Double-click `index.html` (or drag it into a browser). Everything essential is embedded: styles, scripts and the dataset. Nothing is downloaded at runtime.

**Or serve the folder** (this enables the optional extras):

```bash
python -m http.server 8000
```

Then open <http://localhost:8000/>.

## What's in this folder

| File | Needed? | Purpose |
|---|---|---|
| `index.html` | **Yes — the app** | Complete application: HTML, CSS, JavaScript and the embedded illustrative dataset. |
| `manifest.webmanifest`, `icon.svg` | Optional, served mode only | Web app manifest. Linked only when the page is served over http(s). |
| `sw.js` | Optional, served mode only | Offline cache. Registered only after you turn on **Settings → Offline cache**. |
| `samples/` | Optional | Example files for trying the importer: `.txt`, `.md`, `.json`, `.csv`, `.html`, and a `.pdf` that demonstrates the "unsupported" message. |
| `tests/e2e.js` | Optional | Playwright end-to-end check (needs Node.js and Playwright). |

## Using it

- **Search modes** (the selector under the search box):
  - **Local index** (default): searches the bundled catalogue and your imports. Nothing leaves the device.
  - **External provider**: queries a provider you have explicitly enabled. Off by default.
  - **Open elsewhere**: redirect links that open the query on DuckDuckGo, Brave, Startpage and others in a new tab. These are labelled as redirects, not results.
- **Query syntax** (a documented subset, *not* full Boolean):

  | Syntax | Meaning |
  |---|---|
  | `"machine learning"` | Exact phrase |
  | `rust -gaming` | Exclude a word |
  | `title:rail` | Word must be in the title |
  | `site:energy.example.com` | Restrict to one host |
  | `topic:"battery storage"`, `type:guide`, `lang:fr` | Filter by topic, type or language |

  Parse errors, such as an unclosed quote or an operator with no value, are shown instead of searching. See **Help** in the app for the full rules.
- **Results** show the mode, count, search time, sort order (relevance; newest or oldest only when dates exist), filters and pages. Each result has a highlighted title and snippet, source and address, type, date ("Date unknown" when missing), a **Save** button and **Why this result?**.
- **Import** (`#/library`) accepts `.txt`, `.md`, `.json` and `.csv` (documented schema), and `.html`, which is parsed inertly: no scripts run and no resources load. Before anything is added you get a preview with validation errors, duplicate detection and a skip-or-replace choice. Indexing shows progress and can be cancelled. Every imported document records where it came from, and you can remove one document, one batch or everything.
- **PDF is not supported**: no licensed PDF parser is bundled, and the app says so.
- **Saved items** can be exported and re-imported as validated JSON.
- **Settings** cover:
  - Appearance: theme, density, results per page
  - Search: default mode, search history (off by default), suggestions
  - External providers, ranking parameters, offline cache
  - Storage status, plus export, backup and restore, clear and reset
- **Diagnostics** (`#/diagnostics`) runs the built-in self-tests and the representative searches.

Keyboard: <kbd>/</kbd> focuses search, <kbd>↑</kbd>/<kbd>↓</kbd> move through suggestions, and <kbd>Esc</kbd> closes them. Going back from a document restores the query, filters, page and scroll position.

## Ranking

BM25F over two fields, title and body. For each distinct query term:

```
idf      = ln(1 + (N − df + 0.5) / (df + 0.5))
n_field  = 1 − b + b · fieldLength / averageFieldLength
tf~      = wTitle · tfTitle / n_title + wBody · tfBody / n_body
score   += idf · tf~ · (k1 + 1) / (k1 + tf~)
```

The defaults are `k1 = 1.2`, `b = 0.75`, title weight `2.5` and body weight `1.0`. All four, plus "any" or "all" term matching, can be changed under **Settings → Ranking (advanced)**. Scores are relative values for one query; they are not probabilities.

Tokenising is Unicode-aware and folds case and accents, so `zurich` matches "Zürich". It does not stem words, and it keeps `C++` and `C#` as tokens.

## What needs HTTP(S)

| Feature | `file://` | Served (`http(s)://`) |
|---|---|---|
| Search, import, reader, saved items, settings, diagnostics | ✅ | ✅ |
| Persistent storage | ✅ when the browser allows it; the status badge shows what was detected | ✅ |
| Web app manifest | — | ✅ |
| Offline cache (service worker) | — | ✅ opt-in |
| External providers | ✅ if the provider allows `Origin: null` (Wikipedia's API does) | ✅ |

Opening the file directly gives you a working app, but not an installed or offline web app.

The footer shows one of three storage states:

- **Persistent**: IndexedDB, or localStorage as a fallback, passed a write and read-back probe.
- **Session only**: only sessionStorage works.
- **Storage unavailable**: data is kept in memory and lost on reload.

## External providers

All providers implement one adapter, `class SearchProvider { async search(query, options, signal) }`. It returns normalised, attributed results or a typed error. It handles:

- Cancellation and timeouts
- Rate limits (with `Retry-After` and local pacing)
- Pagination
- Missing configuration or credentials
- Failed browser (CORS) access, HTTP errors and invalid responses

Two providers are included:

- **Wikipedia**: uses the public MediaWiki API with `origin=*`, which is documented for anonymous browser access. No key is needed.
- **Your own proxy**: for any provider that needs a secret key. The key stays in your backend, never in this page.
  - Request: `GET endpoint?q=&offset=&limit=`
  - Response: `{"results":[{"title","url","snippet","source","published_at"}],"total","next_offset"}`

The app never bypasses CORS, never scrapes websites, and never substitutes local or sample results when an external request fails.

## The dataset

The 176 bundled documents cover software engineering, science, history, literature, manufacturing, energy, transport and business. They are **original illustrative texts written for this app, not real publications**, and are not attributed to any real publisher. Their addresses use the reserved `example.com`, `example.org` and `example.net` domains.

The set deliberately includes short and long documents, duplicate titles, punctuation-heavy text, accented and non-English text (French, German, Spanish and Portuguese), missing dates, missing addresses and one empty document.

## Verification

All of the following ran on 30 Nov 2026 in headless Chromium (Playwright) on Linux.

| Check | `file://` | `http://localhost:8000` |
|---|---|---|
| Built-in self-tests (Diagnostics): 93 checks covering tokenisation, query parsing, phrase matching, exclusions, ranking on controlled fixtures, title boosting, Unicode, snippets, spelling, import validation, duplicate handling, safe rendering, URL validation, storage fallback and the provider adapter | **93 / 93 passed** | **93 / 93 passed** |
| End-to-end flow (`tests/e2e.js`): open, search, ranked results, import text, search imported content, save, export, plus reload persistence, scroll and filter restore, errors and modes | **42 / 42 passed** | **42 / 42 passed** |
| Network requests to other hosts, and console errors, during the E2E run | none | none |

Representative searches on the bundled index:

| Query | Results | Top results | Check |
|---|---|---|---|
| `battery storage` | 17 | Battery Storage versus Pumped Hydro · Home Battery Storage with Rooftop Solar · Fire Safety for Battery Storage Sites | The top 5 all contain both words |
| `"machine learning"` | 11 | Forecasting Traffic with Machine Learning · Forecasting Demand with Machine Learning · Emulating Climate Models with Machine Learning | Every result has the exact phrase; documents with both words apart are excluded |
| `rust -gaming` | 10 | Rust Converters versus Abrasive Blasting · Preventing Rust on Stored Steel · Async Rust Without the Mystery | No result mentions "gaming"; "Rust in Game Development" is excluded. "Rust" is ambiguous by design: corrosion and the language both match |
| `title:rail` | 7 | Rail Freight and Modal Shift · Third Rail versus Overhead Lines · Rail Signalling Explained | Every title has the word "rail"; "Railway…" titles are correctly not matched |

Further checks:

- **Responsive layout:** no horizontal overflow on 13 routes at iPhone 13, 320 px and iPad sizes.
- **Accessibility:**
  - No duplicate ids, and every control is labelled, across 10 routes.
  - Keyboard-only use works: skip link, suggestions, filters (<kbd>Space</kbd>) and the Why panel.
  - The live region announces result counts.
  - Text contrast is at least 5.04:1 in both themes (WCAG AA).
- **Storage fallback in the real UI:**
  - With IndexedDB and localStorage blocked, the footer shows "Session only".
  - With everything blocked, it shows "Storage unavailable".
  - Search works in both cases.
- **Large import:**
  - 2,000 documents (4.6 MB of JSON) were read and previewed in about 0.2 s, then indexed and stored in about 0.9 s.
  - No main-thread task exceeded 50 ms.
  - Cancelling mid-index rolled back cleanly, and the documents survived a reload.
- **Safety:**
  - Imported HTML ran no scripts or handlers and loaded no resources.
  - Provider snippet HTML was reduced to text.
  - Unsafe URLs were rejected: `javascript:`, `data:`, `vbscript:`, `file:`, credentials in the URL, and relative or protocol-relative links.
- **Backup and saved items:** restoring a backup in a fresh profile restored 8 imported documents and 1 saved item. Re-importing an exported saved-items file was validated and its duplicates detected.
- **Served mode:**
  - The manifest is linked only when served.
  - The service worker registers only after opt-in, controls the page and serves a reload while offline.
  - Opting out unregisters it and clears its caches.

**Not verified:**

- **A live Wikipedia request.** The test environment's network policy blocked `en.wikipedia.org`. The adapter's request, parsing and every error path were tested with a simulated network, and the results UI with intercepted responses.
- **Other browsers.** Firefox, Safari and mobile browsers were not tested; touch devices were only emulated. `file://` storage rules differ between browsers, which is why storage is probed rather than assumed.
- **Assistive technology.** No real screen reader was used.
- **A real backend proxy.**

## Known limitations

- This is a small local index of hundreds to thousands of documents. It is not an internet-scale engine and cannot crawl the web.
- There is no stemming, no synonyms and no language-specific analysis. Chinese, Japanese and Thai text is not segmented into words.
- Indexing runs on the main thread in short time slices; there is no Web Worker.
- PDF, Word and other binary formats cannot be imported.
