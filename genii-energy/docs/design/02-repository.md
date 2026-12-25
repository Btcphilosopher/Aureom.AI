# 2. Repository and file structure

```
genii-energy/
  pyproject.toml  .env.example  alembic.ini  Dockerfile  docker-compose.yml
  docs/design/            these ten documents
  docs/                   user guide, API guide, engineering basis, benchmark results
  examples/               instructions, scenarios, sample reports
  migrations/             Alembic
  src/genii_energy/
    units.py              controlled conversions, internal unit system
    catalogue.py          equipment and technology defaults, each with its source
    model/                components, system, operations, validation, interchange, synthetic system
    studies/              registry, result types, runner, validation agent
    engines/<module>/     one package per GENII module
    nlp/                  quantities, lexicon, interpreter, pipeline, LLM adapter, explanation
    agents/               remits, coordination, message record
    connectors/           external data sources
    db/                   tables, repository
    security/             passwords, TOTP, encryption, roles
    jobs/                 queue, worker
    reports/              engineering report (HTML, PDF)
    api/                  routes
    cli.py
  frontend/               React workstation
  tests/                  unit, integration, benchmarks
```

A module's engine package contains plain functions first and its studies second. The functions take numbers and arrays and
can be used from a notebook with nothing else running.
