# What works, and what does not

This page follows the sections of the product brief. *Works* means it is implemented and was run; the
last column says how it was checked. Nothing here is a mock-up: a part that does not exist is listed as
missing, not shown in the interface.

## By section

| Brief | State | What exists | Checked by |
|---|---|---|---|
| 2 Natural language | Works, with limits | Rules find intent, languages and their roles, features, constraints and exclusions. Unclear instructions lead to a question. | `benchmarks/nlp_eval.py`; first-contact accuracy is stated there |
| 3 Agents | Works; real model not tried | 16 roles with their own files. Without a model they label which part of the engine produced something. With a model each works in a private copy and can write only its own files. | `tests/test_agents.py` with a scripted model |
| 4 Languages | 16 integrated | See the table below. | `genii-code languages --verify` |
| 5 Project builder | Works | Three prepared applications, a tested skeleton for anything else, or code written by a model. | Built and tested end to end |
| 6 Editor | Works | Monaco, tabs, search, problems, differences, terminal, tests, diagrams. Definitions, references, completion and renaming where a language server is installed. | Used in Chromium |
| 7 Autonomous work | Works | Eight modes, approvals, checkpoints, limits on time, turns, tokens and repair rounds. | `tests/test_engine.py` |
| 8 Debugger | Works | Reads real compiler and test output, finds the smallest set of edits that causes a failure by experiment, and says "fixed" only after a green run. No step-by-step debugger with breakpoints. | `tests/test_engine.py`, `tests/test_reading.py` |
| 9 Builds | Works | One dependency-ordered build over all languages, with a page of results. | Demonstration |
| 10 Terminal | Works | A real shell in the sandbox. | `tests/test_api.py` |
| 11 Tests | Works | Results come from the test runners' own reports. Skipped and unexecuted tests are listed as such. | `tests/test_reading.py` |
| 12 Optimisation | Works for prepared cases | Measures before and after, and undoes a change that is not at least 5 % faster or breaks a test. Prepared: the FFT of the frequency monitor. Others need a model. | Demonstration |
| 13 Databases | Works | Schema, constraints, migrations, queries and REST service, tested on SQLite and on a temporary PostgreSQL server. | Blueprint's own tests |
| 14 AI and ML | Partly | A neural network in C, checked against known gradients. No training on GPUs, no notebooks, no model registry. | Blueprint's own tests |
| 15 Systems programming | Partly | C, C++ and Rust projects can be created, built and tested. No assembly, kernel or operating system images. | Language check |
| 16 Hardware | Partly | SystemVerilog is compiled and simulated with Icarus Verilog. No synthesis, no FPGA place and route, no VHDL. | Language check |
| 17 Web and mobile | Partly | A Compose desktop dashboard in the frequency monitor. JavaScript, TypeScript and PHP start from a skeleton without pages. No Android or iOS builds. | Demonstration, language check |
| 18 Diagrams | Works | Components, files and database tables, read from the source each time, also as Mermaid in the repository. | `tests/test_reading.py` |
| 19 Version control | Works locally | Status, differences, commits, branches, checkpoints. No push, merge or pull request. | `tests/test_git.py` |
| 20 Security | Partly | Built-in rules, plus dependency audits where `pip-audit`, `cargo-audit` or `npm` is installed. Finds known patterns, not every vulnerability. | `tests/test_reading.py` |
| 21 DevOps | Missing | No container images, Kubernetes, Terraform or deployment. | |
| 22 Memory | Works | Specification, decisions, open points and history are kept in the repository under `.genii/`. | `tests/test_engine.py` |
| 23 Export | Works for source | ZIP with checksums, bill of materials and build instructions; then unpacked elsewhere, built and tested. Also a git bundle. No installers, APKs or containers. | Demonstration |
| 24 Architecture | Partly | FastAPI, Pydantic, SQLAlchemy, SQLite or PostgreSQL, React, Monaco, React Flow, xterm.js. Bubblewrap instead of Docker. No Redis, OpenTelemetry or Prometheus. | |

## Languages

*Integrated* means GENII CODE can create, compile, test and read the results of a project in that
language. `genii-code languages` shows which of the tools are installed on your machine, and `--verify`
builds and tests a small project in each of them there and then.

| Integrated | Only highlighted in the editor |
|---|---|
| Python, Rust, C, C++, Kotlin, Java, JavaScript, TypeScript, Go, R, SystemVerilog, SQL, Bash, Lua, Ruby, PHP | C#, Julia, Swift, Dart, Scala, Haskell, Zig, VHDL, CUDA |

A request that names only languages from the right column is refused with that explanation.

## The demonstration

The five instructions of section 26, given on the command line to an empty installation, on a machine with four
virtual processors, and a check of the result. The result is in [`examples/`](../examples/electricity-network-frequency-monitor).

| Instruction | Result | Time |
|---|---|---|
| Build an application for monitoring electricity network frequency … | 57 files in Rust, Python and Kotlin; 106 tests passed; 8 of 8 requirements tested; 5 of 5 checks against known answers | 1 min 56 s |
| Add a real-time data ingestion interface. | 105 tests passed, the unchanged Rust part was not run again; 9 of 9 requirements | 52 s |
| Improve the FFT performance. | Spectrum of one day of readings: 168 ms before, 4.93 ms after, 34 times as fast; 119 tests passed; 10 of 10 requirements | 54 s |
| Add an R statistical analysis module. | 10 files changed, 71 left alone; 117 tests passed; 11 of 11 requirements | 49 s |
| Export the complete source repository. | 84 files with checksums, bill of materials and build instructions | 1 s |
| Export the complete source repository and verify that it builds from scratch. | The archive was unpacked, built and tested in an empty environment: 131 tests passed | 1 min 54 s |

The speed-up comes from three changes together: a planned FFT, two segments per transform, and several processors.
The first version was written plainly, so the factor says little about well-tuned code.

## Known limits

- **No real model has been used yet.** The connection to Claude was tested against a local server that
  speaks the same protocol, the one to Gemini with a stand-in client. How good the code is that a model
  writes here is unknown.
- **Without a model** only what the prepared blueprints cover is implemented. Everything else is recorded
  as an open requirement and shown as not implemented.
- **Tests prove what they test.** "Tested" means the linked tests ran and passed on exactly these files.
  It is not a proof of correctness, and the prepared applications are not certified for operating a power grid.
- **Linux only.** Isolation relies on bubblewrap and Linux namespaces.
- **One user.** The server listens on this computer only, and has one access token.
- **Measurements** in this documentation come from one machine with four virtual processors. Yours will differ.
