"""The R analysis, on invented results whose right answers are known."""

from __future__ import annotations

import csv
import random
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("Rscript") is None, reason="R is not installed")


def write(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture(scope="module")
def analysis(tmp_path_factory) -> tuple[str, Path]:
    """60 problems. A solves the first 30, C these except one and 10 more. A is far too sure, C's confidence is what it says."""
    folder = tmp_path_factory.mktemp("invented")
    chance = random.Random(7)
    runs, cycles, changes = [], [], []
    for i in range(60):
        task = f"t{i}"
        first, last = i < 30, 0 < i < 40
        sure = chance.choice([0.75, 0.85, 0.95]) if last else chance.choice([0.05, 0.15, 0.25, 0.85])
        runs.append({"task": task, "system": "single", "right": int(first), "confidence": 0.9 + 0.05 * (i % 2), "tokens": 300})
        runs.append({"task": task, "system": "recursive", "right": int(last), "confidence": sure, "tokens": 2000})
        for index, right in enumerate([first, last]):
            cycles.append({"task": task, "system": "recursive", "index": index, "right": int(right), "tokens": 1000 * (index + 1)})
        changes.append({"task": task, "system": "recursive", "right_before": int(first), "right_after": int(last), "accepted": 1})
    write(folder / "runs.csv", runs)
    write(folder / "cycles.csv", cycles)
    write(folder / "changes.csv", changes)
    command = ["Rscript", str(ROOT / "r" / "analyse.R"), str(folder)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    return (folder / "analysis.md").read_text(), folder


def row(text: str, section: str, system: str) -> list[str]:
    part = text.split(f"## {section}")[1].split("\n## ")[0]
    line = next(x for x in part.splitlines() if x.startswith(f"| {system}"))
    return [c.strip() for c in line.strip("|").split("|")]


def test_paired_comparison(analysis):
    text, _ = analysis
    name, difference, _, better, worse, p, chance, needed = row(text, "Against the single pass", "C recursive")
    assert (difference, better, worse) == ("+15", "10", "1")
    # McNemar's exact test: 2 * (1 + 11) / 2^11.
    assert p == "0.012"
    assert chance == "100%"
    assert 30 < int(needed) < 90


def test_gain_of_a_cycle(analysis):
    text, _ = analysis
    _, cycle, before, after, gain, _, repaired, broken, extra = row(text, "What each further cycle adds", "C recursive")
    assert (cycle, before, after, gain, repaired, broken, extra) == ("1", "50%", "65%", "+15", "10", "1", "1,000")


def test_calibration_tells_a_good_confidence_from_a_bad_one(analysis):
    text, _ = analysis
    _, confidence, accuracy, gap, _, _, ranking, slope = row(text, "Calibration", "A single pass")
    assert int(gap) > 35
    assert ranking == "50%"
    _, _, _, gap, _, _, ranking, slope = row(text, "Calibration", "C recursive")
    assert abs(int(gap)) < 12
    assert int(ranking.strip("%")) > 80
    middle, low, high = (float(x) for x in re.findall(r"[\d.]+", slope))
    assert low < 1 < high


def test_figures_are_drawn(analysis):
    _, folder = analysis
    drawn = {p.stem for p in (folder / "figures").glob("*.png") if p.stat().st_size > 5000}
    assert drawn == {"accuracy", "cost", "cycles", "calibration"}
