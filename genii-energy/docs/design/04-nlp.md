# 4. NLP architecture

| # | Stage | Made by |
|---|---|---|
| 1 | Interpretation: clauses, references to the active model and to "it" | rules, or LLM |
| 2 | Intent: create, add, change, remove, connect, study, question | rules, or LLM |
| 3 | Entities: components, technologies, places, networks | lexicon, or LLM |
| 4 | Parameters and units | quantity grammar and Pint; an LLM's quantities pass through the same parser |
| 5 | Engineering context: active version, catalogue entries, similar components | model and catalogue |
| 6 | Structured specification: model operations and study requests | typed objects |
| 7 | Constraints and dimensions | validation code |
| 8 | Solver selection | study registry |
| 9 | Execution | engines |
| 10 | Numerical validation | validation agent |
| 11 | Visualisation | result blocks chosen by the study |
| 12 | Explanation | text from the record; an LLM's text is checked against it |

Each stage writes what it did to a trace that is stored with the message and shown to the user.

**Two interpreters, one contract.** The rule interpreter works without a network. When Claude is configured it interprets
first, returning the same typed plan through a schema; the rules take over if the call fails. Neither can do anything the
API could not: unknown components, fields, studies and units are refused at stage 7.

**Grounded explanations.** Every number in an LLM's explanation must match a number in the study record within rounding.
Otherwise its text is discarded and the text made from the record is used.

**Conversation.** The active model, the component last changed and the last study are kept, so "assume four hours of storage"
changes the energy of the battery just added. Power and energy stay separate: hours of storage multiply MW into MWh, and a
battery with only one of the two is reported as underspecified, with the assumption that was made.

**What is assumed is said.** A component lists the fields the user did not give, the value taken and its catalogue source.
