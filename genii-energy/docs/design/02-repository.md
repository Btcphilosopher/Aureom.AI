# 2. Repository and file structure

```
genii-energy/
  pyproject.toml  .env.example  Dockerfile  docker-compose.yml
  docs/design/            these ten documents
  docs/                   user guide, API guide, operations, engineering basis, benchmark results
  docs/reference/         studies, components, settings, endpoints, data sources, written from the code
  examples/               instructions, scenarios, an API client, a demonstration report
  src/genii_energy/
    units.py              controlled conversions, internal unit system
    catalogue.py          equipment and technology defaults, each with its source
    templates.py          the four synthetic reference systems
    model/                components, system, operations, validation, interchange
    studies/              registry, result types, validation of results
    engines/<module>/     one package per GENII module
    benchmarks/           published cases with their reference values
    nlp/                  quantities, lexicon, rules, compiler, pipeline, Claude adapter, explanation
    agents/               remits, coordination, review of models
    connectors/           external data sources
    db/                   tables, repository, migrations (inside the package, so that an installation can migrate itself)
    security/             passwords, TOTP, encryption, roles
    jobs/                 queue, worker
    reports/              engineering report (HTML, PDF)
    api/                  routes, live announcements, the built pages
    demo.py               the fourteen steps
    scenarios.py          stored scenarios that can be repeated
    reference.py          the pages in docs/reference
    config.py  cli.py
    web/                  the built frontend, not in the repository
  frontend/               React workstation
  tests/                  engines, language, platform, examples, architecture
```

A module's engine package contains plain functions first and its studies second. The functions take numbers and arrays and
can be used from a notebook with nothing else running.
