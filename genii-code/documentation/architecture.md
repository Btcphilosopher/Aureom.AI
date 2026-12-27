# Architecture

```mermaid
flowchart LR
  user([You]) --> web[Web interface] & cli[Command line]
  web --> api[HTTP and WebSocket server]
  api --> engine[Engine: jobs, approvals, events]
  cli --> engine
  engine --> nlp[Language analysis]
  engine --> gen[Blueprints] & agents[Agents with a model]
  gen & agents --> change[Change set]
  change --> project[(Project repository)]
  project --> box[Sandbox: compilers, tests, benchmarks]
  box --> evidence[(Evidence)]
  evidence --> engine
```

## One path for every change

An instruction becomes a **job**. Whoever writes the code, a blueprint, an agent or you, the change takes
the same way:

1. **Analyse.** `nlp/` finds the intent, languages, roles, features and constraints.
2. **Specify.** A list of numbered requirements, each with the tests that decide its status.
3. **Plan.** The smallest set of files that has to change.
4. **Ask.** The change is shown with its differences. Nothing has been written yet.
5. **Apply.** A checkpoint is taken, then the files are written.
6. **Build and test.** Components are built in dependency order inside the sandbox.
7. **Correct.** A failure is diagnosed from the tools' output, at most three rounds.
8. **Record.** Requirements get their status from the tests that ran.

| Package | Task |
|---|---|
| `nlp/` | Rules and vocabulary for instructions |
| `generation/` | Blueprints, rendering, merging with your edits |
| `agents/`, `llm/` | Roles, tools and messages for models; Claude and Gemini |
| `orchestration/` | Jobs, steps, approvals, events, time limits |
| `execution/` | Sandbox, toolchains, builds, terminal |
| `testing/`, `debugging/`, `performance/` | Results, evidence, diagnosis, benchmarks |
| `project/`, `version_control/`, `export/` | Files, database, git, archives |
| `architecture/`, `editor/`, `security/` | Diagrams, symbols and language servers, scans |
| `api/`, `cli.py`, `apps/web/` | Server, command line, web interface |

## Changing only what must change

The generator's last output is kept in git under `refs/genii/generated`. For a follow-up the old and the
new specification are both rendered, and only files that differ are touched. If you edited such a file,
the three versions are merged. Where the same lines were changed, you are asked. Until you agree, your
version stays.

Checkpoints live under `refs/genii/checkpoints/`. They cover all files, including ones you have not
committed, and leave your index, branches and history alone.

## Five levels of evidence

Each component has five separate claims. Each is tied to a fingerprint of the exact source files.

| Level | Is proven when |
|---|---|
| Generated | the files were written by a job |
| Compiled | the compiler or build tool finished without error |
| Tested | tests ran, and none failed |
| Benchmarked | a benchmark produced measurements |
| Verified | results were compared with answers from a different source, such as another library or a closed formula |

Change a file and the claims that depended on it become *stale*. They do not stay green.

## A repository is described by `genii.json`

It lists the components with their commands, dependencies between them, where results are found, and the
tool versions last used. The commands are ordinary ones, so an exported repository builds without GENII
CODE. You can edit the file.

## Blueprints

A blueprint is source code written in advance, with parameters: a specification, templates, and the
changes it understands. The interface names the blueprint whenever one was used. To add one, create a
package under `generation/blueprints/` with a subclass of `Blueprint` (`score`, `specify`, `amend`,
`render`, `manifest`) and list it in `generation/blueprints/__init__.py`.
