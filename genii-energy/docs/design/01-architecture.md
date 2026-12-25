# 1. Technical architecture

```
 Browser workstation (React, MapLibre, React Flow)          CLI
            │  HTTPS / WebSocket                             │
 ┌──────────▼────────────────────────────────────────────────▼─────┐
 │ API (FastAPI): sign-in, roles, organisations, audit, versioning │
 ├──────────────────────┬──────────────────────────────────────────┤
 │ NLP pipeline         │  Agents: remit, routing, message record  │
 │ rules, optional LLM  │  Validation agent checks every result    │
 ├──────────────────────┴──────────────────────────────────────────┤
 │ Study registry: one typed input, one typed result, one record   │
 ├─────────────────────────────────────────────────────────────────┤
 │ Engines: grid · transmission · distribution · generation ·      │
 │ renewables · storage · hydrogen · balance · demand · markets ·  │
 │ trading · microgrid · industrial · planning · economics · carbon│
 ├─────────────────────────────────────────────────────────────────┤
 │ Energy-system model: typed components, operations, validation   │
 ├─────────────────────────────────────────────────────────────────┤
 │ pandapower · OpenDSS · PyPSA/HiGHS · SciPy · CoolProp · pvlib   │
 └─────────────────────────────────────────────────────────────────┘
   PostgreSQL or SQLite · Redis (optional) · workers              
```

## Rules the code must keep

1. **Engines import neither the API nor the NLP layer.** A test walks the import graph and fails if they do.
2. **A number shown to a person comes from a study record.** The record holds the inputs, the model version and its hash,
   the solver and its version, the checks and the time. The interface draws records; it does not calculate.
3. **The language layer proposes; engines calculate.** It may produce model operations and study requests. Both are
   validated by the same code that validates a request from the API. An explanation may only contain numbers that are in
   the record.
4. **The structured model is the source of truth.** Conversation, map, single-line diagram and forms all send the same
   operations, and each accepted set of operations makes a new immutable version.
5. **Every series states its mode**: `live`, `historical`, `replay` or `simulation`, and its source. The database refuses
   rows without them, and modes are never joined in one series.
6. **Read-only towards the real grid.** There is no control interface, no order entry and no endpoint that could become
   one without new code.

## Processes

| Process | Job | Needs |
|---|---|---|
| `genii-energy serve` | API, pages and live announcements. Starts workers beside it unless told not to | database |
| `genii-energy worker` | Claims queued studies, instructions, reports and imports | database; Redis only to wake it sooner |

With PostgreSQL a worker claims a run with `FOR UPDATE SKIP LOCKED`, so any number of workers can share the queue. A lost
worker's run is returned to the queue when its lease expires.

## Technology choices

| Area | Choice | Why |
|---|---|---|
| AC, DC power flow, IEC 60909 faults, N-1 | pandapower | Established, validated against commercial tools |
| Independent power-flow check | Own Newton-Raphson on SciPy sparse | A second implementation that shares no code with the first |
| Unbalanced three-phase, distribution | OpenDSS | The reference engine for distribution feeders |
| Dispatch, unit commitment, expansion | PyPSA with HiGHS | Mixed-integer, multi-period, network constrained |
| Battery and procurement schedules | SciPy `milp`/`linprog` (HiGHS) | Small problems, no modelling overhead |
| Fluid properties | CoolProp | Reference equations of state for hydrogen, water, CO2 |
| Solar position and PV | pvlib | Peer-reviewed models |
| Forecasting | scikit-learn | Gradient boosting, forests, neural network, quantiles |

Rust, C++, CUDA, Triton, MPI, JAX, PyTorch and R are in the brief as options "where justified". They are left out until a
measured workload needs them: see [10-testing.md](10-testing.md) for the timings this rests on.
