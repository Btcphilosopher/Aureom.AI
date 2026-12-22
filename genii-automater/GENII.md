# GENII AUTOMATER and the GENII architecture

GENII AUTOMATER works on its own and uses other GENII systems when they are connected. Each has one narrow job here: it can
improve a choice or a description, but it cannot start a step, approve one or raise a permission level.
`genii-automater doctor` and Settings show what is connected.

## What each system does here

| System | Built in | When another GENII system is connected |
|---|---|---|
| Neural Mesh | none; similar wording is compared instead | Finds earlier automations that resemble a new instruction, shown with the plan |
| Memory | Scoped by person, project and organisation, with inspection, correction and deletion | Also receives one line about each automation that completes |
| Reasoning Engine | Weighs evidence for a suggestion | Ranks the suggestions of Process Intelligence |
| Neural Intelligence Layer | Matches unfamiliar form labels; hashed features, or a small PyTorch model trained on this computer | Not used from elsewhere |
| Model Router | Chooses Claude, Gemini or built-in rules | Not used from elsewhere |
| Creative Engine, Curiosity Engine, Association Engine, Agent OS, Data Foundry | none | Shown in Settings; automations do not use them yet |

Only instructions, names and descriptions go to a connected system. Document contents, form values and credentials do not.
If a connected system fails, the run continues without it.

## Connecting

**GENII Neural Mesh, same computer.** Install the package from its folder into this environment. It is found by itself.

```bash
pip install -e /path/to/genii-neural-mesh
```

**GENII Terminal.** Its local service offers the subsystems it hosts. `genii serve` prints a token for the run:

```ini
GENII_PLATFORM_URL=http://127.0.0.1:8421
GENII_PLATFORM_TOKEN=...
```

**One subsystem at a time.** Each can be a web address or a program:

```ini
GENII_SUBSYSTEMS={"neural_mesh": {"kind": "http", "url": "https://mesh.example.com/invoke", "token_env": "MESH_TOKEN"}, "reasoning": {"kind": "process", "command": ["julia", "reasoning.jl"]}}
```

The contract is the one GENII Terminal defines. A web address receives `POST {"operation": ..., "payload": {...}}` and answers
with JSON. A program reads that as one line and prints `{"ok": true, "result": ...}` as its last line. A program sees none of
this platform's credentials. Tokens are sent only over HTTPS or to this computer.

| Subsystem | Operation | Payload | Result |
|---|---|---|---|
| `neural_mesh` | `score` | `{"query": text, "texts": [text]}` | One number for each text |
| `memory` | `store` | `{"text": text, "kind": "automation"}` | Ignored |
| `reasoning` | `assess` | `{"items": [{"value", "feasibility", "risk", "successes", "trials"}]}` | `[{"score", "confidence"}]`, one for each item |

## The `genii` command

GENII Terminal also installs a command called `genii`. In one environment, install this package last: its `genii` carries out
`genii automate ...` and hands every other command to GENII Terminal. `genii-automater` always means this package.

## The label encoder

Form labels are matched by a vocabulary first. Only labels it does not know go to an encoder, and what an encoder suggests
is always marked for review.

```bash
pip install -e ".[neural]"
```

```bash
genii-automater train-matcher
```

This trains on the vocabulary in this package, in seconds and without a GPU, and prints how it compares with hashed features on
names it has not seen. The model is used only if it does better. `GENII_SENTENCE_MODEL` uses a Sentence Transformers model instead (`.[semantic]`).
