# 10. Testing and validation strategy

| Layer | What is tested |
|---|---|
| Units | Conversions, refusals (MW is not MWh), offsets for temperature |
| Analytical | Each engine against a closed-form or hand calculation |
| Benchmark | Published networks and textbook examples, listed below |
| Every study | Each of the 77 with its defaults and its first example, and each that needs a model on all reference systems: complete record, finite values, closed balance |
| Integration | API, organisations, roles, versioning, queue, migrations up and down; SQLite and PostgreSQL |
| Language | The instructions in the brief, with expected operations and studies |
| Architecture | Engines do not import the API or NLP layer |
| Examples | Every scenario file repeats its values, every instruction file runs, the reference pages match the code |
| Interface | Helpers with vitest. The main journeys were walked in Chromium by hand-written scripts, which are not part of the suite |

## Published benchmarks

| Case | Quantity | Reference |
|---|---|---|
| IEEE 14-bus | Voltages, slack power, losses 13.393 MW | MATPOWER `case14` |
| WSCC 9-bus | Slack power, losses | MATPOWER `case9` |
| IEEE 13-node | Phase voltages | IEEE test feeder report |
| WSCC 9-bus, fault at bus 7 | Critical clearing time 0.162 s | Anderson and Fouad |
| Three-unit economic dispatch | 393.2, 334.6, 122.2 MW at 850 MW | Wood and Wollenberg, example 3A |

`genii-energy benchmark --out docs/benchmarks.md` runs them, together with hand calculations of faults, of the largest load of
a two-bus system and of the equal-area criterion, and writes the page with the difference from each reference. The economic
dispatch is part of the test suite. A reference value is never adjusted to fit.

## Performance

The same page records how long the main studies take. A demonstration calculates its independent steps side by side, up to
three at once, and takes about a minute on four cores. A compiled or GPU component is worth adding when
one of them is too slow for its use and profiling shows the time is in our code.
