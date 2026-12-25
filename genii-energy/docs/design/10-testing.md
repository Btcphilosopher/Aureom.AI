# 10. Testing and validation strategy

| Layer | What is tested |
|---|---|
| Units | Conversions, refusals (MW is not MWh), offsets for temperature |
| Analytical | Each engine against a closed-form or hand calculation |
| Benchmark | Published networks and textbook examples, listed below |
| Property | Energy balances, bounds and monotonic behaviour over random inputs |
| Integration | API, organisations, roles, versioning, queue, migrations up and down; SQLite and PostgreSQL |
| Language | The instructions in the brief, with expected operations and studies |
| Architecture | Engines do not import the API or NLP layer |
| Interface | Main journeys in Chromium |

## Published benchmarks

| Case | Quantity | Reference |
|---|---|---|
| IEEE 14-bus | Voltages, slack power, losses 13.393 MW | MATPOWER `case14` |
| WSCC 9-bus | Slack power, losses | MATPOWER `case9` |
| IEEE 13-node | Phase voltages | IEEE test feeder report |
| WSCC 9-bus, fault at bus 7 | Critical clearing time 0.162 s | Anderson and Fouad |
| Three-unit economic dispatch | 393.2, 334.6, 122.2 MW at 850 MW | Wood and Wollenberg, example 3A |

`genii-energy benchmark` runs them and writes `docs/benchmarks.md`, with the difference from the reference. A reference
value is never adjusted to fit.

## Performance

`genii-energy benchmark --timing` records how long the main studies take. A compiled or GPU component is worth adding when
one of them is too slow for its use and profiling shows the time is in our code.
