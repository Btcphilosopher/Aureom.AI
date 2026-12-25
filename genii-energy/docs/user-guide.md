# User guide

GENII Energy has one model at a time in front of you, and several ways to look at it and change it. Whichever way you use, the
same operation is made, a new version is stored, and every page shows it.

## The first ten minutes

1. **Get a complete example.** *Reports → Demonstration → Run* builds a synthetic British region, studies it in fourteen steps
   and writes a report. It takes about a minute.
2. **Look at it.** The *Energy Control Centre* shows the system at a moment, the *Digital Twin* the map and the single-line
   diagram. Click any line or station to see its values.
3. **Ask.** Open *GENII NLP* and write *What happens if we lose the Northmoor to Midvale line?*
4. **Change something.** *Add a 40 MW battery at Midvale*, then *Assume four hours of storage*. The reply lists what was
   assumed. The model now has two more versions; *Undo* goes back.

![The single-line diagram with calculated voltages and flows](images/diagram.png)

## Talking to it

Write what you want in ordinary words. Several things in one sentence are fine.

| To | Write, for example |
|---|---|
| Build | *Model a 100 MW solar farm* · *Design a 20 MW industrial microgrid with 15 MW solar, 5 MW battery storage and a grid connection* |
| Change | *Double the battery* · *Set the length of the Northmoor to Midvale line to 60 km* · *Remove the second transformer* · *Undo* |
| Study | *Run an N-1 security analysis* · *Show the voltage profile* · *Compare the economics of nuclear, offshore wind and gas* |
| Go on from the last study | *Now at 80 % demand* · *What about a 10 MW battery?* |
| Ask about the model | *Which generators are in the model?* · *How much capacity is installed?* · *What did you assume?* |
| Find out what is possible | *What can you do?* · *Which studies are there?* |

More, ready to run, is in [examples/instructions](../examples/instructions).

What to expect:

- **Assumptions are said.** If you leave out a size, the usual one is taken, named in the reply, and asked about.
- **What fits several things is asked, not guessed.** *There are 2 that fit 'battery'. Which one?*
- **What is not understood changes nothing.**
- **Numbers come from studies.** Each reply links to the runs behind it. If a study failed, the reply says so.
- **Measured and simulated are kept apart.** *What is the grid frequency now?* is answered from a connected source or not at
  all.
- **It does not trade and does not switch anything.**

The panel on the right shows the twelve stages of an instruction, from the words to the explanation: which commands were read,
which checks were made, which studies ran.

## Pages

**Energy Control Centre.** The system at a moment, in one of three modes, always written at the top. *Simulation* is a dispatch
of the open model. *Replay* plays back stored measurements. *Live* shows measurements of connected sources, and stays empty
without one.

**Digital Twin.** Site view, map and single-line diagram, driven by the same results and the same moment. In the diagram you
can add, connect, move and delete components. The key says what the colours stand for.

![Site view of the digital twin](images/digital-twin.png)

**The sections from Grid to Carbon.** Each lists its studies on the left; the form of the chosen one and earlier results are on
the right. A field shows its unit and a default, and *More settings* holds the rarer ones. *Or say* shows how to ask for the
same in words. A result has key figures, charts with a table behind each, checks, assumptions and limits, and can be saved as
JSON or CSV. Tabs show the assets of the section, its diagram or map, and the history.

**Data and Integrations.** Sources with their real state, imports of your own files, every stored series with its source,
licence and quality, emission factors, and documents.

**Reports.** Engineering reports as HTML and PDF from the runs you choose, the demonstration, scenarios, and the list of all
runs with a comparison side by side.

**Administration.** People and roles, second factor, the audit record, and the state of the installation.

## Models and versions

- The name of the model in the top bar opens the list: open, create, import (GENII JSON, MATPOWER), archive.
- *Reports → Model versions* lists every change with its author. Versions can be compared, exported, reviewed and made current again.
- If somebody else saves while you edit, your change is refused with a message. Load the newer version and repeat it.
- Exports are GENII JSON, MATPOWER, pandapower, CSV and GeoJSON.

## From a sketch to an approved model

Every version has a level, shown next to its name: *conceptual*, *preliminary*, *simulated*, *validated*, *independently
reviewed*, *operationally approved*, *certified*. The programme sets the first three. The others are decisions of named people
with the right role, one step at a time, with a reason. The reviewer must not be the author of the version. Any change starts
again below *validated*.

## Scenarios

A scenario is a set of changes and a study under a name. Running it applies the changes to the current version for that study
only; the model stays as it is. Use scenarios for questions you ask again after each change: *winter peak with one line out*.

Scenario files do the same from the command line, with the values they gave when they were recorded:

```bash
.venv/bin/genii-energy scenario examples/scenarios/*.json
```

## Reading a result

1. **Status.** *Not converged* and *infeasible* are answers: the network cannot carry this, or no plan satisfies the limits.
2. **Checks.** A red check of the network (*a limit is broken*) is a finding. A red check of the calculation (*the balance does
   not close*, *the second solver disagrees*) means the numbers must not be used.
3. **Assumptions and limits.** They are part of the result and are printed in every report.

What each method can and cannot do is in the [engineering basis](engineering-basis.md).
