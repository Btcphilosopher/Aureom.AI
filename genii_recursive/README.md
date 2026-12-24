# GENII-RECURSIVE INTELLIGENCE

A research platform that lets a language model work on a problem in cycles: propose, criticise, correct, check. What a
cycle is worth is decided by checks that do not come from the model that wrote the answer, such as a solver, a unit
check, tests in a sandbox or a second model. The platform measures whether the extra cycles help, and
stops when they do not.

```
$ genii-recursive solve examples/mathematics_tickets.json
```

- **Works with the model you have**: any server with an OpenAI-compatible endpoint, or a model inside the process.
- **Keeps generating and judging apart**: the model that wrote an answer never confirms it.
- **Keeps every version**: a revision replaces the one before only if it is better supported. You can see why each was
  kept or refused.
- **Does not take confidence for accuracy**: the chance to be right is fitted to measured results. Until then it is
  marked as not calibrated.
- **Runs model-written programs only in a sandbox**, without network and without your files. Without a sandbox they are not run.

## Does recursion help?

A little, at a high price, and not beyond doubt. This was measured with two small models on 24 problems, the same for every system,
with a limit of 14,000 tokens for each. Qwen3-1.7B wrote the answers and Llama-3.2-3B criticised and verified them.

| System | Solved | 95% interval | Reasoning (18) | Programs (6) | Tokens each |
|---|---|---|---|---|---|
| A single pass | 12 of 24 | 31% to 69% | 10 | 2 | 386 |
| B self-revision | 13 of 24 | 35% to 72% | 11 | 2 | 1,825 |
| V majority vote | 16 of 24 | 47% to 82% | 14 | 2 (no vote possible) | 1,713 |
| C recursive | 15 of 24 | 43% to 79% | 13 | 2 | 3,850 |
| D parallel | 13 of 24 | 35% to 72% | 10 | 3 | 1,830 |
| E full | 17 of 24 | 51% to 85% | 12 | 5 | 7,555 |

![What the accuracy costs](results/qwen3-1.7b/figures/cost.png)

- **No difference is proven.** The full system solved seven problems that the single pass missed, and missed two that it solved. With
  so few problems this can be chance (p = 0.18, and 0.90 after correction for testing several systems). About 80 problems would
  be needed to confirm a difference of this size.
- **A majority vote does nearly as well for less than a quarter of the tokens.** On reasoning problems it was ahead. The full system
  was ahead on programs, which can be tested but not put to a vote.
- **The first cycle is the useful one.** For C it raised the solved problems from 12 to 15, the second to 16, and the third
  lost one. For E the cycles changed nothing in the end: it had 17 before the first cycle and 17 after the last. So its lead does
  not come from recursion. D tries several approaches too and reached 13. E also has memory and strategies learned in
  training, but between the two the first answers differ on only eight problems, six in favour of E, and that can be chance.
- **It takes time.** On four processor cores without a graphics card, one problem took 24 seconds with A, 72 with V, and 5.6
  minutes with E (mean of four problems, one from each domain, solved one at a time).
- **Revision without a check from outside hardly helps.** B rewrote its answer 54 times and repaired one.
- **Refusing bad revisions matters more than writing them.** In C and E, 8 of 50 rewrites repaired a wrong answer, and 12 of 56
  broke a right one. Of those 12, 11 were refused.
- **Accepted does not mean right.** Of 34 accepted results 6 were wrong, 5 of them programs that passed every example they were
  given. Of the seven problems that E failed, it had found the right answer to three and then chosen another.
- **Fitted confidence is closer to the truth than stated confidence.** Where the model stated one, it claimed 67% and
  reached 48%; the full system claimed 73% and reached 71%. But within E, confidence hardly separates right from wrong answers (59%, where 50% is
  guessing); in C and D it does (81% and 93%).

Larger models or other kinds of problems may behave differently, so measure your own with [`bench`](#benchmark). Every run, all tables and the
statistics are in [`results/qwen3-1.7b`](results/qwen3-1.7b/analysis.md).

## Start

Python 3.11 or newer is needed. Bubblewrap (Linux) or Docker provides the sandbox.

```bash
pip install -e .
```

Start two small models. The second one criticises and verifies, so it should come from another family than the first:
models that share their weights share their mistakes. With [llama.cpp](https://github.com/ggml-org/llama.cpp):

```bash
llama-server -m Qwen3-1.7B-Q4_K_M.gguf --alias qwen3-1.7b --port 8080 --parallel 4 --ctx-size 16384 --jinja
```

```bash
llama-server -m Llama-3.2-3B-Instruct-Q4_K_M.gguf --alias llama3.2-3b --port 8082 --parallel 4 --ctx-size 16384 --jinja
```

[`config.yaml`](config.yaml) names both, and explains every other setting. For Ollama, vLLM or a hosted service change
`base_url` and `model`. See what works on your computer, then solve a problem:

```bash
genii-recursive doctor
```

```bash
genii-recursive solve "How many integers from 1 to 500 are divisible by 4 or by 6, but not by 5?"
```

[`examples`](examples) holds two problems each from mathematics, programming, science and analytical reasoning.

| Command | |
|---|---|
| `solve TEXT` or `solve FILE.json` | One problem, with every cycle as it happens. `--profile single`, `recursive`, `parallel` or `full`; `--json` prints the whole record |
| `serve` | The API for the dashboard, at http://127.0.0.1:8430 |
| `bench NAME` | Compares the systems below on the same problems |
| `report FOLDER` | Figures and the statistical analysis of a benchmark |
| `learn FOLDER` | Uses what a benchmark measured: calibrated confidence, successful strategies, the value of a cycle |
| `worker` | Carries out jobs of the Rust broker on this or another computer |
| `doctor` | Checks models, sandbox, memory and scheduler |

## How it works

| Layer | What it does | Where |
|---|---|---|
| 1 Cognitive representation | Turns the text into a problem state: goal, variables, constraints, known, unknown, methods. Statements the text does not support are left out | `core/problem_representation.py` |
| 2 Recursive decomposition | Takes a problem apart where that helps, as a tree with dependencies. Independent parts run side by side | `decomposition/` |
| 3 Hypotheses | Several approaches, each with assumptions, evidence it needs, expected outcome, weaknesses and a way to verify it | `hypotheses/` |
| 4 GENII-CRITIC | Looks for specific faults. Each has a severity, evidence and a correction. Findings that a calculation or test confirms weigh more than a model's opinion | `critic/` |
| 5 GENII-OPTIMISER | Asks for a revision that keeps what is confirmed and corrects what is not | `optimisation/` |
| 6 GENII-VERIFIER | Accepts, rejects or leaves open, by the checks below | `verification/` |
| 7 GENII-SYNTHESIS | The answer with an audit trail: verified, uncertain, assumed | `core/synthesis.py` |

GENII-META decides around them which strategies to use, whether to take the problem apart, how many branches to pay for
and whether another cycle is worth it (`meta/`). It starts from fixed rules and changes to measured success once there
are enough results.

One cycle computes S(t+1) = Optimise(S(t), Critique(S(t)), Evidence) for every active branch. Quality is
Q(S) = w₁A + w₂C + w₃V + w₄R + w₅K: chance to be right, consistency, verification, completeness and use of what is known.
The weights are set per domain. A run ends when a verified answer reaches the quality threshold, when cycles stop
improving, when the same error comes back, when another cycle is not expected to pay, or at a limit for cycles, tokens,
calls, tool runs or time.

### What is checked

| Kind | Checks |
|---|---|
| Mathematics | Every calculation in the text, substitution into equations read from the problem, bounds, units |
| Programming | The examples in the problem, properties and edge cases, type and static checks, whether results depend on earlier calls |
| Science | Physical laws and dimensions, statistics recomputed from the data, reproducibility |
| Logic | A formal model of the puzzle, searched completely: does the answer follow, is it the only one, do the clues contradict each other |

A model translates a problem into equations or constraints, and that translation can be wrong. So a check is either
*conclusive*, such as a failed test or a wrong sum, or it rests on a *reading* by a model. One reading alone never rejects
an answer; two have to agree against it. The value a reading expects is not told to the generator, which would
otherwise copy it. Agreement of several answers from the same model counts little, because its errors are not independent.

Formulas from a model are parsed into a small set of allowed operations. They are never evaluated as Python.

### Memory

Verified results and hypotheses are kept in separate tables, in SQLite or in PostgreSQL with pgvector. A result becomes
verified knowledge only if the verifier accepted it, and carries how: by a decisive check, or by independent agreement.
When two verified results contradict each other, the decisive one stays; without one, the entry is withdrawn. Failed
approaches are remembered with their reason. A run is never shown the earlier answer to its own problem, so solving it
again is an independent confirmation.

```yaml
memory:
  url: postgresql://user@host/genii
```

## Dashboard

A desktop application in Kotlin (Compose). It needs Java 21.

```bash
genii-recursive serve
```

```bash
cd dashboard && ./gradlew run
```

![The dashboard with a finished run: four approaches, their versions, the critic's findings and the checks](docs/dashboard.png)

A real run of [`examples/science_braking.json`](examples/science_braking.json) with the two small models. The answer, 360 m, is right.
It is still marked as *inconclusive*, because the verifier model reached another result and nothing decided between them.

The graph is drawn from the record of the run and from nothing else. A node is marked as working only while a model call
for it has started and not ended. Click a node for its answer, checks, critique and the reason it was kept or refused; compare
any two versions; follow quality, tokens, memory and events. `GENII_RECURSIVE_URL` points it to another address.

The API listens on your own computer only. For any other address it requires a token in `GENII_RECURSIVE_TOKEN`.

## Benchmark

`bench` compares six systems on the same problems with the same token limit:

| | System | |
|---|---|---|
| A | `single` | One answer |
| B | `multi_pass` | The model reads its own solution again and rewrites it, twice or more |
| V | `vote` | Five answers, the most frequent one counts. A control: does recursion beat spending the tokens on repetition? Programs cannot be counted like this, so there it equals A |
| C | `recursive` | One approach with critic, verifier and optimiser |
| D | `parallel` | Several approaches, verified and ranked, not improved |
| E | `full` | Everything, with strategies and confidence learned on training problems |

Problems are generated from a seed, or are programming tasks with hidden tests. Training and test problems do not
overlap, and half of the test problems belong to kinds that do not occur in training. A to D share their first attempts, so differences between them
come from what they do next and not from luck. E writes its own, because examples from memory change what the model is asked. An interrupted benchmark continues where it stopped, and a larger `--test` adds
problems to a finished one.

```bash
genii-recursive bench my-model --train 7 --test 10
```

This writes tables, `summary.json`, and with R installed the analysis in `r/`: paired tests, intervals, gain per cycle and
Bayesian calibration. It needs base R only.

```bash
genii-recursive report results/my-model
```

## More than one computer

`scheduler.backend` in the settings chooses where jobs run:

- `asyncio`: in this process. The default.
- `ray`: on a Ray cluster. Install with `pip install -e ".[ray]"`.
- `broker`: on workers of `genii-broker`, a small Rust program with priorities, dependencies between jobs, limited memory
  and leases. The job of a worker that disappears is given to another one.

```bash
cargo build --release --manifest-path rust/Cargo.toml
```

```bash
GENII_BROKER_TOKEN=choose-one ./rust/target/release/genii-broker --listen 0.0.0.0:7461
```

The connection to the broker is not encrypted, so keep it inside a network you trust or a tunnel.

## Development

```bash
pip install -e ".[test]" && pytest
```

```bash
cargo test --manifest-path rust/Cargo.toml
```

```bash
cd dashboard && ./gradlew test
```

The tests use a scripted model that makes a chosen mistake at a chosen time. The sandbox, solver, checks, database and
scheduler are the real ones. PostgreSQL is tested when `GENII_TEST_POSTGRES` holds an address, and the Docker sandbox when
Docker runs and has the image `python:3.12-slim`.

## Limits

- The checks are strongest where an answer can be computed or tested. For open questions the verdict usually stays
  *inconclusive*, and the confidence low.
- An accepted answer can be wrong: both models may misread a problem in the same way, and a program can pass
  every given example and fail elsewhere.
- The default text similarity in memory compares words, not meaning. A neural embedding model can be set in `config.yaml`.
