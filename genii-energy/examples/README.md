# Examples

| Folder | What it holds | Try it |
|---|---|---|
| [instructions](instructions) | Conversations in plain words, one instruction on each line | `genii-energy ask --file examples/instructions/01-solar-farm-and-battery.txt` |
| [scenarios](scenarios) | Ten studies with the changes to the model, the inputs and the values they gave | `genii-energy scenario examples/scenarios/*.json` |
| [api](api) | A script that signs in, builds and changes a model, runs a study and asks a question | `python examples/api/client.py` with a running server |
| [demonstration](demonstration) | The report of the fourteen steps as HTML and PDF, with the model it describes | `genii-energy demo demonstration` makes it again |

The first two need neither a server nor a database. Everything here is synthetic: no name, value or place stands for a real
network, plant or company.

## Scenario files

```json
{
  "title": "Coastal line out of service",
  "model": "british_region",
  "operations": [{"op": "update", "id": "l2", "values": {"in_service": false}}],
  "study": "grid.power_flow",
  "inputs": {"load_percent": 100},
  "expected": {"losses_mw": 5.1},
  "tolerance": 0.001,
  "verdict": "pass"
}
```

`model` is a reference system or a model file next to the scenario. `expected` holds key figures of the result, and `verdict`
what its checks said. `genii-energy scenario --record my-scenario.json` runs a new file and writes both into it; afterwards
the same command without `--record` ends with an error if a value moves by more than `tolerance`. The test suite does this for
every file in the folder.
