# API guide

The pages use the same API as your scripts, so everything the workstation does can be done from a programme. This page shows
the way through it. The full list is in [reference/api.md](reference/api.md); a running server shows every field under
`/api/docs` (that page loads its viewer from the internet) and as OpenAPI under `/api/openapi.json`.

A complete, working client is [examples/api/client.py](../examples/api/client.py):

```bash
GENII_EMAIL=you@example.org GENII_PASSWORD='your password' .venv/bin/python examples/api/client.py
```

## Sign in

```http
POST /api/auth/login
{"email": "you@example.org", "password": "...", "token": true}
```

```json
{"ok": true, "next": null, "token": "..."}
```

Send the token as `Authorization: Bearer ...`. Without `"token": true` the session is a cookie, as in the browser.

- `next` is `null` when the sign-in is complete and `mfa` when a code is still needed (`POST /api/auth/mfa`). An account
  that still has the first password somebody else chose gets `403` with the code `change_password` everywhere else.
- A token lasts as long as a sign-in: 12 hours, unless `GENII_ENERGY_SESSION_HOURS` says otherwise. `POST /api/auth/logout`
  ends it at once.
- Give a script its own account with the lowest role that is enough. A viewer reads, an engineer also changes models and runs
  studies, a reviewer also decides about the maturity of versions, an administrator also manages people and sources.

## Models

| To | Call |
|---|---|
| Create | `POST /api/models` with `{"name": "...", "template": "british_region"}`, with `system` for a whole model of your own, or with neither for an empty one. Reference systems: `british_region`, `great_britain`, `scotland`, `network_132kv` |
| Import | `POST /api/models/import`, a form with the `file`: GENII JSON or a MATPOWER case |
| Open | `GET /api/models/{id}`, or `?version=3` for an older version |
| Change | `POST /api/models/{id}/operations` |
| Export | `GET /api/models/{id}/export` as GENII JSON, MATPOWER, pandapower, CSV or GeoJSON |

A change is a list of operations. All are made or none, and the result must be a valid model:

```json
{
  "base_version": 1,
  "summary": "Second battery at Midvale",
  "operations": [
    {"op": "add", "kind": "storage", "id": "battery-2",
     "values": {"name": "Midvale battery 2", "bus": "midvale-132",
                "p_discharge_mw": 40, "p_charge_mw": 40, "e_mwh": 160}},
    {"op": "update", "id": "battery-2", "values": {"e_mwh": 200}},
    {"op": "remove", "id": "battery-2", "cascade": false}
  ]
}
```

- `base_version` is the version you looked at. If somebody has saved a newer one, the answer is `409` and nothing changes.
- Kinds, fields and units are in [reference/components.md](reference/components.md).
- `POST /api/models/{id}/draft` completes a component from the few values you have and gives a reason for each other value.
  Nothing is stored until you send the result as an operation.
- Every accepted change is a new version. `compare`, `undo` and `restore` work on versions, and nothing is ever overwritten.

## Studies

`GET /api/studies` lists each study with the schema of its inputs. In a schema, `unit` is the unit in which the number is
expected and returned. [reference/studies.md](reference/studies.md) has the same as a page.

```http
POST /api/runs
{"study": "grid.contingency", "model_id": "...", "inputs": {"load_percent": 100}}
```

The answer is `202` with the run and its `id`. Bad inputs are refused at once with `422`. Ask `GET /api/runs/{id}` until
`state` is `done`, `failed` or `cancelled`. A run that is done has a `result`:

| Field | Meaning |
|---|---|
| `status` | `ok`, `infeasible`, `not_converged` or `failed`: whether the calculation reached an answer |
| `summary` | The answer in a sentence or two, written by the engine from its numbers |
| `kpis`, `tables`, `charts` | Values with labels and units |
| `checks` | Each with `status` `pass`, `warning`, `fail` or `info`: balance, limits, a second solver, plausible values |
| `assumptions`, `limitations`, `warnings` | What was taken as given and what the method leaves out |
| `engine` | Solver, method and version |
| `model_digest` | Fingerprint of the exact model that was used |

`verdict` of the run is the worst of the checks. A network that breaks its limits gives `fail` although the calculation is
sound, so read `status` first and `checks` second.

`GET /api/runs/{id}/export?format=json` or `csv` downloads a result, and `GET /api/runs/compare` sets runs side by side.

## In words

```http
POST /api/conversations
{"model_id": "..."}

POST /api/conversations/{id}/messages
{"text": "Add a 40 MW battery at Midvale"}
```

The reply arrives under the identifier of the message in `GET /api/conversations/{id}/messages`. It holds the text, the
operations made on the model, the assumptions, open questions, the twelve stages and the runs. One instruction is worked on
at a time in each conversation; a second one meanwhile gets `409`.

## Reports and scenarios

`POST /api/reports` with a title and `run_ids` writes a report; download it from `/api/reports/{id}/html` or `/pdf` when its
state is `done`. `POST /api/scenarios` stores changes and a study under a name, and `POST /api/scenarios/{id}/run` applies
them to the current version of the model without changing it. `POST /api/demonstrations` runs the fourteen steps.

## Changes as they happen

`GET /api/ws` is a WebSocket that announces what has changed. It carries no results, only what to read again:

```json
{"topic": "run", "id": "...", "state": "done", "study": "economics.compare", "verdict": "pass"}
```

A script passes its token as the cookie: `Cookie: genii_energy_session=<token>`. `hello` comes first and `alive` every 20
seconds. After a lost connection, read what you need again: announcements in between are not repeated.

## Data

`POST /api/series/import` takes a CSV file with a time column. `GET /api/series` and `/api/series/{id}/values` read measured,
historical and imported series, each with its source, licence, unit and quality. `GET /api/control-centre/measured` never
mixes in simulated values, and `GET /api/control-centre/simulation` never claims to be measured.

## Errors

```json
{"detail": {"code": "model", "message": "B2: charge power is missing", "problems": ["B2: charge power is missing"]}}
```

| Status | Meaning |
|---|---|
| 401 | Not signed in, or the sign-in has ended |
| 403 | The role does not allow it, or a browser request comes from another site |
| 404 | Nothing with this identifier in your organisation |
| 409 | Somebody was faster, or the thing is not in the state that this needs |
| 413 | More than 32 MB |
| 422 | The values are not acceptable. `problems` names each |
| 429 | Too many attempts to sign in. Wait |
| 502 | An outside data source did not answer or refused |

`message` is written for people and may change. Decide by the status and `code`.
