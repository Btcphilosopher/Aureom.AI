# GENII CODE

Describe software in your own words and get a repository that was really compiled and tested.

```text
$ genii-code "Build an application for monitoring electricity network frequency. Use Python for the
  computational engine, Rust for high-performance data processing and Kotlin for the desktop dashboard. ..."
```

GENII CODE writes the files, builds them with the real compilers in a sandbox, runs the tests and shows
what each result is based on. You can read and edit every file, and nothing is written before you agree.

**It says what it knows.** Each part of a project carries five separate marks: generated, compiled,
tested, benchmarked, verified. Each mark belongs to exact file contents and expires when they change.

## What to expect

There are two ways code gets written, and the interface always says which one was used:

- **Prepared blueprints**, which need no account: a monitor for electricity network frequency (Python, Rust, Kotlin,
  optionally R), a database service (SQL and Python) and a neural network in C. They are source code
  written in advance and adapted to your request.
- **A language model** for everything else, Claude or Gemini, with your own account. This part has been tested
  against stand-ins only, not yet with a real model.

Without a model, a request that no blueprint covers gives you a small tested skeleton in the languages you
named, and your requirements are listed as *not implemented*.

[What works and what does not](documentation/status.md) goes through the product brief point by point.

## Start

You need Linux, Python 3.12, Node.js 22 to build the web interface, git, and bubblewrap for the sandbox.
On Ubuntu:

```bash
sudo apt install bubblewrap git build-essential cmake ninja-build python3.12-venv
```

```bash
python3 -m venv .venv && .venv/bin/pip install -e ".[claude]"
```

```bash
(cd apps/web && npm ci && npm run build)
```

```bash
.venv/bin/genii-code serve
```

The last command prints an address with your access key and opens it. Compilers for other languages are used if they are
installed. `genii-code languages --verify` builds and tests a small project in each one it finds.

### With a model

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

GENII CODE then uses Claude Opus 5.6, which requires 30-day data retention for your organisation. Choose
another model with `GENII_MODEL`. If Claude's safety checks decline a request, the API retries it on another
Claude model. For Gemini, install `.[gemini]`, set `GEMINI_API_KEY`, `GENII_PROVIDER=gemini` and `GENII_MODEL`.

## Use

In the web interface, write in the box at the bottom left. On the command line:

```bash
genii-code ask "Create a neural network in C from scratch."
```

```bash
genii-code ask "Add a real-time data ingestion interface." -p electricity-network-frequency-monitor
```

You can ask it to add, change, speed up, rename, test, debug, explain, review or export.

| Mode | |
|---|---|
| `assisted` | Shows each change and asks. The default. |
| `autonomous` | Creates and changes files without asking. Deletions, commits and replacing your edits still ask. |
| `plan` | Shows what would change |
| `review`, `security`, `test`, `debug`, `refactor` | Only that kind of work |

[The example](examples/electricity-network-frequency-monitor) is the result of the demonstration in the product brief, as exported.

## Settings

| Variable | Meaning | Default |
|---|---|---|
| `GENII_HOME` | Projects, database, access key | `~/.genii-code` |
| `GENII_PROVIDER` | `auto`, `none`, `claude`, `gemini` | `auto`: a provider you have credentials for |
| `GENII_MODEL`, `GENII_EFFORT` | Model and its effort | Claude Opus 5.6, `medium` |
| `GENII_DATABASE_URL` | For PostgreSQL, install `.[postgres]` and use `postgresql+psycopg://…` | SQLite in `GENII_HOME` |
| `GENII_MAX_JOB_SECONDS`, `GENII_MAX_REPAIR_ROUNDS`, `GENII_MAX_AGENT_TURNS`, `GENII_MAX_AGENT_OUTPUT_TOKENS` | Limits of one job | 3600, 3, 40, 400000 |
| `GENII_MAVEN_MIRROR` | Mirror of Maven Central for Kotlin and Java | none |
| `GENII_TOOLCHAIN_ROOTS` | Further directories with compilers, separated by `:` | none |

## Development

```bash
.venv/bin/pip install -e ".[claude,gemini,postgres,dev]" && .venv/bin/pytest
```

```bash
(cd apps/web && npx vitest run)
```

Tests that need a compiler you do not have are skipped and say so. Set `GENII_TEST_POSTGRES_URL` to an empty
database to test PostgreSQL as well.

- [Architecture](documentation/architecture.md)
- [Security: the sandbox, approvals and models](documentation/security.md)
- [What works and what does not](documentation/status.md)
