"""Accuracy of the rule-based NLP engine on labelled instructions.

    python benchmarks/nlp_eval.py [--errors]

`brief` holds the example instructions quoted in the product brief. `dev` and `dev2` were each written
and labelled before the engine had been run on them, then used to improve the rules, so today's scores
on them are regression checks. What the engine achieved on first contact, before any tuning:

    group   intent         languages      misses that asked for clarification
    dev     47/59 (80%)    59/59 (100%)   7 of 12
    dev2    16/30 (53%)    -              11 of 14   (deliberately informal phrasing)

Expect roughly that on wording the rules have not met. When a model is configured, low-confidence
instructions go to it instead.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

from genii_code.nlp.parser import parse


def evaluate(path: Path = Path(__file__).with_name("nlp_eval.jsonl")) -> tuple[dict, list]:
    totals: dict = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    errors = []
    for line in path.read_text().splitlines():
        row = json.loads(line)
        parsed = parse(row["text"], has_project=row["project"])
        got = {"intent": parsed.intent.value, "languages": sorted(parsed.languages), "type": parsed.application_type,
               "locales": sorted(parsed.locales), "databases": sorted(parsed.databases)}  # fmt: skip
        for key in ("intent", "languages", "type", "locales", "databases"):
            if key in row:
                want = sorted(row[key]) if isinstance(row[key], list) else row[key]
                cell = totals[row["split"]][key]
                cell[1] += 1
                if got[key] == want:
                    cell[0] += 1
                else:
                    errors.append((row["split"], key, row["text"], want, got[key]))
    return totals, errors


if __name__ == "__main__":
    totals, errors = evaluate()
    for split, fields in totals.items():
        print(split.ljust(8), "  ".join(f"{k} {ok}/{n} ({ok / n:.0%})" for k, (ok, n) in fields.items()))
    if "--errors" in sys.argv:
        for split, key, text, want, got in errors:
            print(f"  [{split}] {key}: wanted {want}, got {got}: {text}")
