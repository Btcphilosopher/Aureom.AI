# GENII AUTOMATER

Office automation that plans, executes, checks its own work and keeps a record. You describe a task, read the plan,
and approve it. Nothing is sent, submitted or changed elsewhere without an approval of exactly what will happen.

```
$ genii automate "extract every invoice from this folder and produce an Excel summary" -f ./invoices
```

- **Works on real files and applications**: PDF, Word, Excel, PowerPoint and scans, websites, email, databases, REST
  services and Linux desktop applications.
- **Shows its sources**: each value placed in a form names where it came from and how certain it is. What is missing
  is asked, never made up.
- **Stays under your control**: four permission levels, an approval queue, undo where a step can be undone, and an audit
  trail that shows tampering.
- **Runs without a language model**: rules plan the common kinds of work. With Claude or Gemini connected it understands
  freer instructions, and the same permission checks apply.

## Start

Python 3.12 or newer is needed, and Node.js 20 or newer to build the control centre.

```bash
python3 scripts/install.py
source .venv/bin/activate
genii-automater demo all --approve
```

The demonstrations run against a small supplier portal, CRM and mail server on your own computer. Leave out `--approve`
to answer the approval requests yourself. Each one checks its results afterwards, outside the engine.

| | Demonstration | What it shows |
|---|---|---|
| A | Supplier registration forms | A PDF form and a multi-page web form completed from a company spreadsheet; submitted after approval |
| B | Invoice processing | Eight invoices in different layouts, one scanned; duplicates and wrong totals reported |
| C | Executive sales report | Three workbooks with different columns become one workbook, Word report and PDF |
| D | Customer onboarding | A new file starts the workflow: check, CRM, agreement, approval, welcome email, audit report |
| E | Email replies | Messages sorted, deadlines found, replies drafted and not sent |

Then start the control centre at http://127.0.0.1:8420, where you create the first account:

```bash
genii-automater serve
```

`genii-automater doctor` shows what works on your computer and what an optional part would add. LibreOffice converts
between formats, Tesseract reads scans, and Xvfb with xdotool runs desktop applications.

## Using it

Give an instruction and the files it is about. The plan names the applications, sources, steps, outputs, permission
level and expected time. You can approve it, change it in words, or stop.

```bash
genii automate "complete these supplier registration forms using the company spreadsheet" -f ./forms
```

```bash
genii automate "create a recurring monthly management report" -f ./sales --timezone Europe/London
```

Without a language model, the built-in rules understand requests such as these, and say in the plan what they leave out:

| Say | What happens |
|---|---|
| "Complete these 40 application forms using the information in this spreadsheet" | One copy of the form for each row. The plan names the fields the spreadsheet does not cover |
| "Extract the information from these invoices and enter it into our accounting system" | Invoices that pass every check are entered after one approval, never twice. Needs a [connected accounting system](examples/invoice_processing) |
| "Take the figures from this workbook and create a monthly financial report" | A consolidated workbook with a Word and PDF report |
| "Find all emails relating to Project Atlas, summarise them and prepare responses" | A summary workbook and saved drafts. Nothing is sent |
| "Open the customer database, identify incomplete records and populate the missing fields from the approved source documents" | Blank fields only, each with its source, after one approval. What no source settles stays open. Needs a [connected database](examples/customer_records) |
| "Every Friday, prepare the weekly operational report and send it to me for approval" | The report on a schedule, waiting for your review |

[`examples`](examples) has a guide for each kind of work, most with sample files and an importable workflow. The control centre does
the same with a visual workflow builder, the approval queue, run history with screenshots, documents, integrations,
memory and settings. Every operation is also in the REST API; its reference is at `/api/docs` of a running server.

| Command | |
|---|---|
| `automations`, `run`, `runs`, `show` | Saved automations and their runs |
| `approvals list`, `approvals answer` | Requests waiting for a person |
| `pause`, `resume`, `cancel`, `undo` | Control a run; `resume` continues a failed one from the failed step |
| `import`, `export` | Workflows as files |
| `connector`, `secret`, `browser`, `user` | Connections, credentials, browser profiles, accounts |
| `audit` | Read and verify the audit trail |

Together with other GENII systems: see [GENII.md](GENII.md).

## How permission works

| Level | | Approval |
|---|---|---|
| 1 Read | Read files, pages, records | Covered by the plan |
| 2 Prepare | Write new files, fill in forms, draft messages | Covered by the plan |
| 3 Modify | Change or move existing files, records and data | Each time, unless `GENII_APPROVE_LEVEL3=false` |
| 4 Commit | Send, submit, or otherwise bind you | Always, each time |

- An approval covers the exact values and files shown. If any of them changes, the approval no longer applies.
- A committed step is never repeated. If the connection breaks after sending, the run stops and asks a person what
  happened.
- Originals are kept. Outputs are new files, and changing an existing file makes a copy first so that it can be undone.
- Text inside documents, emails and websites is treated as data. Text that tries to give instructions is marked and
  ignored. A language model may only propose a plan; permissions are checked by the engine for every step.
- CAPTCHAs, second factors and sign-ins are left to you. The run pauses until you have signed in, with
  `genii-automater browser signin PROFILE URL`.
- `GENII_REQUIRE_SECOND_PERSON=true` stops people approving Level 4 steps in runs they started.

## Settings

Settings are environment variables or a `.env` file; [`.env.example`](.env.example) lists them.

**Language model.** For Claude, sign in or set a key. Claude Opus 5.6, the default, needs 30-day data retention; an
organisation with zero data retention sets `GENII_ANTHROPIC_MODEL=claude-opus-5-5`. If the model declines a request,
Anthropic's server-side fallback may answer it with another Claude model.

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

Document text is not sent to a language model unless you set `GENII_LLM_SEND_DOCUMENTS=true`.

**For a team.** Use PostgreSQL, a key of your own and separate workers, and put a server with TLS in front:

```bash
genii-automater keygen
```

```ini
GENII_ENV=production
GENII_MASTER_KEY=...
GENII_DATABASE_URL=postgresql+psycopg://genii:password@db/genii
GENII_QUEUE_BACKEND=celery
GENII_REDIS_URL=redis://queue:6379/0
```

```bash
genii-automater migrate
```

```bash
genii-automater worker
```

All servers and workers need the same `GENII_HOME`, on shared storage.

## How it is built

```
src/genii_automater/
  core/                  planner, orchestrator, executor, events, state
  workflows/             definition, validation, templates, and the blocks in nodes/
  approvals/  security/  permission levels, queue, identity, secrets, audit, workspaces
  forms/                 recognise, map, validate, fill
  documents/             read, extract, compare, provenance
  browser/  desktop/     isolated browser sessions; applications in a private display
  office/                Excel, Word, PowerPoint, PDF, email
  connectors/            the adapter interface and its adapters
  intelligence/          model router, memory, reasoning, GENII connections
  process_intelligence/  patterns in finished runs, suggestions
  api/  storage/         REST and WebSocket; database and migrations
  testenv/               the local portal, CRM and mail server
frontend/                control centre and workflow builder (React)
```

Saving state after every step lets a run continue after a crash or restart. A run counts as completed only when its
completion conditions hold; most steps also check their own result, for example by reading a filled form back.

A new application is a class that names its operations, their permission levels, parameters and rate limit, and carries
them out; see `connectors/base.py`. The planner, builder, approvals and audit then work with it.

## Tests

```bash
pip install -e ".[all,dev]"
```

```bash
pytest -n auto
```

The tests drive a real browser, LibreOffice, desktop applications and local servers, and skip those that are not
installed. Set `GENII_TEST_POSTGRES_URL` and `GENII_TEST_REDIS_URL` to include PostgreSQL and the queue.

## What has not been tested, and known limits

- **Microsoft 365 and Google Workspace** are checked against a simulated server, not a live account. The same goes for
  **Claude and Gemini**, which are called through their official SDKs. PostgreSQL, MariaDB, IMAP, SMTP, SFTP and REST are
  tested against real local servers. `genii-automater connector kinds` says this for each connector.
- **Desktop automation** needs Linux. Applications run in their own virtual display but as your user account, so use a
  container or virtual machine for ones you do not trust. There is no Windows or macOS version yet.
- **Encryption** covers stored credentials, sensitive memory and saved browser sessions. Other database content and
  files rely on the encryption of your disk or database.
- **The audit trail** shows changed or missing entries inside the chain. To notice that the newest ones were cut off, keep
  the hash printed by `genii-automater audit verify` somewhere else and compare.
- **Sign-in limits** are counted per server process. Limit attempts at the proxy as well when you run several.
- **Process Intelligence** learns from finished runs, from process logs you import, and from steps that people record
  themselves after agreeing to it. It does not watch what people do on their computers.
