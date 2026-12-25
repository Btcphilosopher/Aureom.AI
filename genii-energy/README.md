# GENII Energy

Energy systems modelling, engineering and operations analysis. You describe a system or a question in words; numerical
engines calculate the answer; the map, the single-line diagram and the charts show what was calculated.

- **The physics is the product.** Every number on a page comes from a stored study with its inputs, model version, solver,
  checks and assumptions. The language layer proposes changes and studies. It never supplies a result.
- **One model behind every view.** Conversation, diagram, map and forms send the same operations, and each accepted change
  makes a new version.
- **Read-only towards the real world.** There is no connection to grid control and no way to place a trade.

![Control Centre of the synthetic demonstration region](docs/images/control-centre.png)

## Start

You need Python 3.12 or 3.13 and Node 22 or newer (Node only to build the pages).

```bash
git clone https://github.com/Btcphilosopher/Aureom.AI.git
```

```bash
cd Aureom.AI/genii-energy && python3 -m venv .venv && .venv/bin/pip install -e ".[all]"
```

```bash
cd frontend && npm ci && npm run build && cd ..
```

```bash
.venv/bin/genii-energy serve
```

Open http://127.0.0.1:8440 and create the first administrator. The database, the encryption key and the reports go into the
folder `.genii-energy`. Then choose **Reports → Demonstration → Run** for a complete system with results in about a minute, or
open **GENII NLP** and write *Model a 100 MW solar farm*.

With Docker, including PostgreSQL and Redis, see [docs/operations.md](docs/operations.md).

## Without a server

```bash
.venv/bin/genii-energy ask "Model a 100 MW solar farm" "Add a 40 MW battery" "Assume four hours of storage" "Connect it to a 132 kV substation"
```

```bash
.venv/bin/genii-energy study grid.power_flow --model british_region
```

```bash
.venv/bin/genii-energy demo demonstration
```

The last one runs the fourteen steps and writes the report as HTML and PDF. A finished one is in
[examples/demonstration](examples/demonstration).

## What it calculates

77 studies in 16 modules. [docs/reference/studies.md](docs/reference/studies.md) lists each with its inputs, and
[docs/engineering-basis.md](docs/engineering-basis.md) says by which method and within which limits.

| Module | Studies include |
|---|---|
| Grid | AC and DC power flow, IEC 60909 faults, N-1, voltage and rotor-angle stability, harmonics, protection grading |
| Transmission | Line parameters, corridor losses, HVDC, transfer capability, connection impact |
| Distribution | Unbalanced three-phase flow, a day of a feeder, reinforcement, feeder design |
| Generation, renewables | Unit commitment within network limits, unit performance, wind and solar yield, profiles |
| Storage, hydrogen | Battery dispatch and wear, pumped storage, electrolysers, pipelines, compression, caverns, networks |
| Balance, demand | Reserve, frequency response, operating scenarios, forecasts with a backtest |
| Markets, trading | Clearing, price formation, contracts, hedges, exposure (analysis only) |
| Microgrid, industrial | Least-cost design, islanding, black start, steam, heat recovery, CHP, electrification |
| Planning, economics, carbon | Expansion, reinforcement, hosting capacity, levelised cost, cash flow, inventories, pathways |

## How far to trust it

The engines meet 55 of 55 published or hand-calculated values, listed in [docs/benchmarks.md](docs/benchmarks.md). That shows
the engines are set up correctly. It does not validate a model you build, and:

- The reference systems, their prices and their weather are **synthetic** and marked so on every page and in every report.
- Equipment defaults are planning values. Each has its source, and some say plainly that they are illustrative.
- A study that passes its checks makes a version *simulated*, never more. Validation, review and approval need named people.
- Results support screening and planning. Protection settings, connection offers and operating limits need detailed models and
  a qualified engineer.
- The connectors to outside data were tested against recorded answers in the format each service documents, **not against
  the live services**. A source shows as connected only after a test from your installation has succeeded.

## Documentation

| | |
|---|---|
| [User guide](docs/user-guide.md) | Pages, conversation, editing, reports, reviews |
| [API guide](docs/api.md) | Sign-in, models, runs, live changes, with examples |
| [Operations](docs/operations.md) | Production, Docker, migrations, workers, backup, security |
| [Engineering basis](docs/engineering-basis.md) | Methods, standards, limits |
| [Benchmarks](docs/benchmarks.md) | Values against their references, and timings |
| [Reference](docs/reference) | Studies, components, settings, endpoints, data sources, written from the code |
| [Design](docs/design) | Ten documents about architecture and solver choices |
| [Examples](examples) | Instructions, repeatable scenarios, a demonstration report |

## Development

```bash
.venv/bin/pip install -e ".[all,dev]"
```

```bash
.venv/bin/python -m pytest -n 4 --dist loadgroup
```

```bash
cd frontend && npm run check && npm test
```

Tests run on SQLite, and on PostgreSQL too when `GENII_ENERGY_TEST_POSTGRES_URL` names a server on which they may create
databases. After a change of studies, settings or endpoints run `genii-energy reference`; a test compares the pages with
the code.
