"""Problems with known answers, generated from a seed.

The answers come from formulas and reference programs here and never reach the engine. Some families are used only for
testing: what a system learned on the others has to carry over to them.
"""

from __future__ import annotations

import itertools
import math
import random
from collections.abc import Callable
from typing import Any

import numpy as np
from pydantic import BaseModel, Field

from ..core.answers import AnswerKind, same_answer
from ..core.problem_representation import Dataset, Domain, Example, Problem
from ..infrastructure.sandbox import Sandbox
from ..verification.code_verifier import same_value
from ..verification.formal import FormalModel, Symbol, solve

NAMES = ["Ana", "Ben", "Cleo", "Dan", "Eva", "Finn", "Gita", "Hugo", "Iris", "Jon"]


class Task(BaseModel):
    id: str
    family: str
    domain: Domain
    problem: Problem
    truth: str
    # Calls with results that are not shown to the engine.
    hidden: list[Example] = Field(default_factory=list)

    async def is_right(self, answer: str | None, sandbox: Sandbox) -> bool:
        if answer is None:
            return False
        if self.hidden:
            report = await sandbox.call(answer, [h.call for h in self.hidden])
            if report.unavailable:
                raise RuntimeError(f"Programs cannot be scored: {report.problem}")
            if report.problem or len(report.results) != len(self.hidden):
                return False
            return all(same_value(r.value, h.expected) for r, h in zip(report.results, self.hidden, strict=True))
        kind = self.problem.answer_kind or AnswerKind.TEXT
        return same_answer(answer, self.truth, kind, self.problem.tolerance, self.problem.choices)


Family = Callable[[random.Random], tuple[Problem, str]]


def _number(text: str, domain: Domain, value: float, unit: str | None = None, tolerance: float = 1e-3, **more: Any) -> tuple[Problem, str]:
    problem = Problem(text=text, domain=domain, answer_kind=AnswerKind.NUMBER, unit=unit, tolerance=tolerance, **more)
    return problem, repr(round(value, 9)) if value != int(value) else str(int(value))


# Mathematics


def leftovers(r: random.Random) -> tuple[Problem, str]:
    k, name = r.choice([3, 4, 5]), r.choice(NAMES)
    start = k * r.randint(12, 30)
    bought = r.randint(5, 25)
    left = start - start // k + bought
    if left % 2:
        bought, left = bought + 1, left + 1
    word = {3: "a third", 4: "a quarter", 5: "a fifth"}[k]
    return _number(
        f"{name} has {start} stamps and gives {word} of them to a friend. Then {name} buys {bought} new stamps. After that, half of "
        f"all the stamps {name} has are lost in a move, and 7 of the remaining ones are damaged and thrown away. How many stamps are left?",
        Domain.MATHEMATICS, left // 2 - 7,
    )  # fmt: skip


def tickets(r: random.Random) -> tuple[Problem, str]:
    adult, child = r.randint(9, 16), r.randint(4, 8)
    a, c = r.randint(40, 160), r.randint(40, 160)
    return _number(
        f"A theatre sold {a + c} tickets for a play and took in {a * adult + c * child} dollars. An adult ticket costs {adult} dollars "
        f"and a child ticket costs {child} dollars. How many adult tickets were sold?", Domain.MATHEMATICS, a,
    )  # fmt: skip


def divisibility(r: random.Random) -> tuple[Problem, str]:
    n = r.randint(150, 600)
    a, b, c = r.choice([(3, 5, 7), (4, 6, 5), (6, 9, 4), (2, 7, 3), (5, 8, 3)])
    count = sum((i % a == 0 or i % b == 0) and i % c != 0 for i in range(1, n + 1))
    return _number(f"How many integers from 1 to {n} are divisible by {a} or by {b}, but not by {c}?", Domain.MATHEMATICS, count)


def price_chain(r: random.Random) -> tuple[Problem, str]:
    price, up, off, tax = r.randint(4, 30) * 20, r.choice([10, 15, 20, 25]), r.choice([10, 20, 30]), r.choice([5, 8, 12])
    value = price * (1 + up / 100) * (1 - off / 100) * (1 + tax / 100)
    return _number(
        f"A shop raises the price of a bicycle from {price} dollars by {up}%. In a sale it then takes {off}% off the raised price. "
        f"Finally {tax}% tax is added to the sale price. How many dollars does a customer pay? Round to two decimals.",
        Domain.MATHEMATICS, round(value, 2),
    )  # fmt: skip


def linear_equation(r: random.Random) -> tuple[Problem, str]:
    x = r.choice([-9, -7, -4, 3, 6, 8, 11, 13])
    a, c = r.sample(range(2, 10), 2)
    b = r.randint(-20, 20)
    d = a * x + b * 3 - c * x
    return _number(f"Solve {a}x + {3 * b} = {c}x + {d} for x.".replace("+ -", "- "), Domain.MATHEMATICS, x)


def committee(r: random.Random) -> tuple[Problem, str]:
    men, women, size = r.randint(4, 8), r.randint(4, 8), r.choice([4, 5])
    count = sum(math.comb(women, w) * math.comb(men, size - w) for w in range(2, size + 1))
    return _number(
        f"A committee of {size} people is chosen from {men} men and {women} women. In how many ways can this be done if the "
        f"committee must include at least 2 women?", Domain.MATHEMATICS, count,
    )  # fmt: skip


# Science


def journey(r: random.Random) -> tuple[Problem, str]:
    a, t1, t2, b = r.choice([2, 2.5, 3, 4]), r.randint(4, 9), r.randint(5, 20), r.choice([4, 5, 8])
    v = a * t1
    return _number(
        f"A car starts from rest and accelerates at {a} m/s^2 for {t1} s. It then keeps its speed for {t2} s and finally brakes at "
        f"{b} m/s^2 until it stops. What total distance does it cover?",
        Domain.SCIENCE, a * t1**2 / 2 + v * t2 + v**2 / (2 * b), "m", 1e-2,
    )  # fmt: skip


def circuit(r: random.Random) -> tuple[Problem, str]:
    r1, r2, r3, v = r.choice([4, 6, 10, 12]), r.choice([6, 12, 20, 30]), r.choice([3, 5, 8, 10]), r.choice([9, 12, 24])
    current = v / (r1 * r2 / (r1 + r2) + r3)
    return _number(
        f"A {r1} ohm resistor and a {r2} ohm resistor are connected in parallel. This pair is in series with a {r3} ohm resistor and a "
        f"{v} V battery. What is the power dissipated in the {r3} ohm resistor?", Domain.SCIENCE, current**2 * r3, "W", 1e-2,
    )  # fmt: skip


def dataset_statistic(r: random.Random) -> tuple[Problem, str]:
    n = r.randint(8, 12)
    x = [round(r.uniform(5, 40), 1) for _ in range(n)]
    slope = r.uniform(0.5, 3)
    y = [round(slope * v + r.uniform(-8, 8) + 10, 1) for v in x]
    what, value = r.choice([
        ("the slope of the least-squares regression of yield on dose", float(np.polyfit(x, y, 1)[0])),
        ("the sample standard deviation of yield", float(np.std(y, ddof=1))),
        ("the difference between the mean and the median of yield", float(np.mean(y) - np.median(y))),
        ("the Pearson correlation between dose and yield", float(np.corrcoef(x, y)[0, 1])),
    ])  # fmt: skip
    return _number(
        f"An experiment recorded a dose and the resulting yield for {n} plants. Calculate {what}.",
        Domain.SCIENCE, value, None, 1e-2, dataset=Dataset(columns={"dose": x, "yield": y}),
    )  # fmt: skip


def mixing(r: random.Random) -> tuple[Problem, str]:
    m1, t1, m2, t2, extra = r.randint(2, 9) * 100, r.randint(60, 95), r.randint(2, 9) * 100, r.randint(5, 25), r.randint(1, 4) * 100
    value = (m1 * t1 + (m2 + extra) * t2) / (m1 + m2 + extra)
    return _number(
        f"{m1} g of water at {t1} °C is poured into {m2} g of water at {t2} °C, and another {extra} g of water at {t2} °C is added. No heat "
        "is lost. What is the final temperature in degrees Celsius?", Domain.SCIENCE, value, None, 1e-2,
    )  # fmt: skip


def decay(r: random.Random) -> tuple[Problem, str]:
    mass, half, days = r.randint(4, 20) * 10, r.choice([5, 8, 12, 14]), r.randint(15, 45)
    return _number(
        f"A sample contains {mass} mg of a radioactive isotope with a half-life of {half} days. How many milligrams have decayed after "
        f"{days} days?", Domain.SCIENCE, mass * (1 - 0.5 ** (days / half)), "mg", 1e-2,
    )  # fmt: skip


def gas(r: random.Random) -> tuple[Problem, str]:
    n, t, p = r.choice([0.5, 1.5, 2, 2.5, 3]), r.randint(10, 80), r.choice([90, 120, 150, 200])
    return _number(
        f"{n} mol of an ideal gas is held at {t} °C and a pressure of {p} kPa. What is its volume in liters? Use R = 8.314 J/(mol K).",
        Domain.SCIENCE, n * 8.314 * (t + 273.15) / p, "L", 1e-2,
    )  # fmt: skip


# Analysis


def queue(r: random.Random) -> tuple[Problem, str]:
    people = r.sample(NAMES, 5)
    order = people[:]
    r.shuffle(order)
    place = {p: i + 1 for i, p in enumerate(order)}
    clues: list[tuple[str, str]] = []
    for a, b in itertools.permutations(people, 2):
        if place[a] + 1 == place[b]:
            clues.append((f"{a} stands directly in front of {b}.", f"{b} == {a} + 1"))
        elif place[a] < place[b]:
            clues.append((f"{a} stands somewhere in front of {b}.", f"{a} < {b}"))
    clues += [(f"{p} is not in place {k}.", f"{p} != {k}") for p in people for k in range(1, 6) if place[p] != k]
    r.shuffle(clues)
    symbols = [Symbol(name=p, values=[1, 2, 3, 4, 5]) for p in people]
    base = [f"all_different({', '.join(people)})"]
    asked = r.randint(2, 4)
    target = f"[{', '.join(f'{p} == {asked}' for p in people)}]"

    def decided(chosen: list[tuple[str, str]]) -> bool:
        model = FormalModel(symbols=symbols, statements=base + [c for _, c in chosen], target=target)
        return solve(model).status == "unique"

    chosen: list[tuple[str, str]] = []
    while not decided(chosen):
        chosen.append(clues.pop())
    for clue in chosen[:]:
        if decided([c for c in chosen if c != clue]):
            chosen.remove(clue)
    where = {2: "second", 3: "third", 4: "fourth"}[asked]
    text = f"{', '.join(people[:-1])} and {people[-1]} stand in a queue. {' '.join(t for t, _ in chosen)} Place 1 is the front. Who is {where}?"
    return Problem(text=text, domain=Domain.ANALYTICAL, answer_kind=AnswerKind.CHOICE, choices=people), order[asked - 1]


def islanders(r: random.Random) -> tuple[Problem, str]:
    while True:
        a, b, c = r.sample(NAMES, 3)
        kinds = [
            lambda x, y, z: (f"{y} is a liar.", lambda v: not v[y]),
            lambda x, y, z: (f"{y} and {z} are of the same type.", lambda v: v[y] == v[z]),
            lambda x, y, z: (f"At least one of {y} and {z} is a truth-teller.", lambda v: v[y] or v[z]),
            lambda x, y, z: (f"{y} and {z} are both liars.", lambda v: not v[y] and not v[z]),
        ]
        said = {}
        for x, y, z in ((a, b, c), (b, c, a), (c, a, b)):
            said[x] = r.choice(kinds)(x, y, z)
        worlds = [dict(zip((a, b, c), w, strict=True)) for w in itertools.product((True, False), repeat=3)]
        fitting = [w for w in worlds if all(w[p] == bool(test(w)) for p, (_, test) in said.items())]
        if len(fitting) == 1 and sum(fitting[0].values()) == 1:
            break
    speeches = " ".join(f'{p} says: "{text}"' for p, (text, _) in said.items())
    text = (
        "On an island everyone is either a truth-teller, who always tells the truth, or a liar, who always lies. "
        f"You meet {a}, {b} and {c}. {speeches} Exactly one of the three is a truth-teller. Who is it?"
    )
    truth = next(p for p, honest in fitting[0].items() if honest)
    return Problem(text=text, domain=Domain.ANALYTICAL, answer_kind=AnswerKind.CHOICE, choices=[a, b, c]), truth


def project(r: random.Random) -> tuple[Problem, str]:
    d = [r.randint(2, 9) for _ in range(6)]
    a, b, c, e, f, g = d
    end_c, end_e = a + c, max(a, b) + e
    total = max(max(end_c, end_e) + f, b + g)
    text = (
        f"A project has six tasks. Design takes {a} days and permits take {b} days; both can start at once. Foundations take {c} days and can "
        f"start when design is done. Ordering takes {e} days and can start when both design and permits are done. Construction takes {f} days "
        f"and can start when foundations and ordering are done. Publicity takes {g} days and can start when permits are done. Any number of tasks can "
        "run at the same time. What is the smallest number of days in which the whole project can be finished?"
    )
    return Problem(text=text, domain=Domain.ANALYTICAL, answer_kind=AnswerKind.NUMBER), str(total)


def assignment(r: random.Random) -> tuple[Problem, str]:
    people, pets = r.sample(NAMES, 4), ["cat", "dog", "fish", "parrot"]
    owner = pets[:]
    r.shuffle(owner)
    has = dict(zip(people, owner, strict=True))
    clues = [(f"{p} does not have the {q}.", lambda w, p=p, q=q: w[p] != q) for p in people for q in pets if has[p] != q]
    clues += [
        (f"Either {p} or {q} has the {has[p]}.", lambda w, p=p, q=q, x=has[p]: x in (w[p], w[q]))
        for p in people for q in people if p != q
    ]  # fmt: skip
    r.shuffle(clues)
    worlds = [dict(zip(people, w, strict=True)) for w in itertools.permutations(pets)]
    asked = r.choice(people)

    def answers(chosen: list[Any]) -> set[str]:
        return {w[asked] for w in worlds if all(test(w) for _, test in chosen)}

    chosen: list[Any] = []
    while len(answers(chosen)) > 1:
        chosen.append(clues.pop())
    for clue in chosen[:]:
        if len(answers([c for c in chosen if c is not clue])) == 1:
            chosen = [c for c in chosen if c is not clue]
    text = (
        f"{', '.join(people[:-1])} and {people[-1]} each have one pet: a cat, a dog, a fish or a parrot, all different. "
        f"{' '.join(t for t, _ in chosen)} Which pet does {asked} have?"
    )
    return Problem(text=text, domain=Domain.ANALYTICAL, answer_kind=AnswerKind.CHOICE, choices=pets), has[asked]


# Programming: a description, a reference program, inputs shown as examples and inputs kept back

_PROGRAMS: list[tuple[str, str, str, list[str], list[str]]] = [
    ("merge_intervals", "takes a list of intervals [start, end] and returns the merged list, sorted by start. Intervals that touch, such as [1, 2] and [2, 3], are merged",
     "def merge_intervals(x):\n    out = []\n    for s, e in sorted(map(list, x)):\n        if out and s <= out[-1][1]:\n            out[-1][1] = max(out[-1][1], e)\n        else:\n            out.append([s, e])\n    return out",
     ["[[1, 3], [2, 6], [8, 10]]", "[[1, 2], [2, 3]]"], ["[]", "[[5, 6]]", "[[1, 10], [2, 3], [4, 5]]", "[[8, 9], [1, 4], [3, 5]]", "[[1, 4], [1, 4]]", "[[0, 0], [0, 1]]"]),
    ("to_ranges", "takes a sorted list of distinct integers and returns a string in which runs of consecutive numbers are written as ranges, separated by commas. A run of only two numbers is written as two separate numbers",
     "def to_ranges(x):\n    out, i = [], 0\n    while i < len(x):\n        j = i\n        while j + 1 < len(x) and x[j + 1] == x[j] + 1:\n            j += 1\n        if j - i >= 2:\n            out.append(f'{x[i]}-{x[j]}')\n        else:\n            out += [str(v) for v in x[i:j + 1]]\n        i = j + 1\n    return ','.join(out)",
     ["[1, 2, 3, 5, 6, 9]", "[4, 5, 6, 7]"], ["[]", "[7]", "[1, 2]", "[1, 3, 5]", "[1, 2, 4, 5, 6, 8, 9]", "[10, 11, 12, 20]"]),
    ("from_roman", "converts a Roman numeral, given as an upper-case string, to an integer",
     "def from_roman(s):\n    v = dict(I=1, V=5, X=10, L=50, C=100, D=500, M=1000)\n    t = 0\n    for a, b in zip(s, s[1:] + ' '):\n        t += -v[a] if v.get(b, 0) > v[a] else v[a]\n    return t",
     ["'XIV'", "'MCMXC'"], ["'I'", "'IX'", "'LVIII'", "'CDXLIV'", "'MMXXIV'", "'XL'"]),
    ("parse_duration", "takes a string such as '1h30m', '45s' or '2h5s' and returns the total number of seconds. Units are h, m and s; each appears at most once",
     "import re\ndef parse_duration(s):\n    return sum(int(n) * dict(h=3600, m=60, s=1)[u] for n, u in re.findall(r'(\\d+)([hms])', s))",
     ["'1h30m'", "'45s'"], ["'2h5s'", "'1h1m1s'", "'90m'", "'0s'", "'10h'", "'100s'"]),
    ("longest_plateau", "returns the start index and the length, as a tuple, of the longest run of equal neighbouring values in a list. If several runs are equally long, the first one counts. For an empty list it returns (-1, 0)",
     "def longest_plateau(x):\n    best = (-1, 0)\n    i = 0\n    while i < len(x):\n        j = i\n        while j < len(x) and x[j] == x[i]:\n            j += 1\n        if j - i > best[1]:\n            best = (i, j - i)\n        i = j\n    return best",
     ["[1, 1, 2, 2, 2, 3]", "[5, 5, 7, 7]"], ["[]", "[4]", "[1, 2, 3]", "[3, 3, 3]", "[1, 2, 2]", "[0, 0, 1, 0, 0, 0]"]),
    ("spiral", "takes a rectangular matrix as a list of rows and returns its elements in clockwise spiral order, starting at the top left",
     "def spiral(m):\n    m = [list(r) for r in m]\n    out = []\n    while m:\n        out += m.pop(0)\n        m = [list(r) for r in zip(*m)][::-1]\n    return out",
     ["[[1, 2, 3], [4, 5, 6], [7, 8, 9]]", "[[1, 2], [3, 4]]"], ["[[1]]", "[[1, 2, 3]]", "[[1], [2], [3]]", "[[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]]", "[[1, 2], [3, 4], [5, 6]]", "[]"]),
    ("balanced", "returns True if the brackets (), [] and {} in a string are balanced and correctly nested, and False otherwise. Other characters are ignored",
     "def balanced(s):\n    st = []\n    for c in s:\n        if c in '([{':\n            st.append(c)\n        elif c in ')]}':\n            if not st or st.pop() + c not in ('()', '[]', '{}'):\n                return False\n    return not st",
     ["'a(b[c]d)'", "'(]'"], ["''", "'('", "')('", "'{[()()]}'", "'([)]'", "'no brackets'"]),
    ("snake_case", "converts a camelCase or PascalCase name to snake_case. A run of capitals counts as one word, so 'HTTPServer' becomes 'http_server'",
     "import re\ndef snake_case(s):\n    s = re.sub(r'([A-Z]+)([A-Z][a-z])', r'\\1_\\2', s)\n    return re.sub(r'([a-z0-9])([A-Z])', r'\\1_\\2', s).lower()",
     ["'camelCase'", "'HTTPServer'"], ["'name'", "'parseXMLFile'", "'A'", "'getID'", "'item2Count'", "'UserID'"]),
    ("moving_median", "takes a list of numbers and an odd window size k, and returns the list of medians of every window of k neighbouring values",
     "def moving_median(x, k):\n    return [sorted(x[i:i + k])[k // 2] for i in range(len(x) - k + 1)]",
     ["[1, 5, 2, 8, 3], 3", "[4, 1, 7], 1"], ["[1, 2], 3", "[9, 8, 7, 6, 5], 5", "[2, 2, 2, 2], 3", "[3, 1, 2], 3", "[], 1", "[5, 1, 4, 2, 3, 6], 3"]),
    ("group_anagrams", "takes a list of lower-case words and returns a list of groups of anagrams. Words keep their order within a group, and groups are ordered by their first word's position",
     "def group_anagrams(w):\n    d = {}\n    for x in w:\n        d.setdefault(''.join(sorted(x)), []).append(x)\n    return list(d.values())",
     ["['eat', 'tea', 'tan', 'ate', 'nat', 'bat']", "['abc']"], ["[]", "['a', 'b', 'a']", "['', '']", "['ab', 'ba', 'abc', 'cab']", "['x', 'yy', 'x']", "['stop', 'pots', 'tops', 'opts']"]),
    ("next_version", "takes a version string such as '1.4.9' and returns the next patch version, where each part after the first runs from 0 to 9 and carries over: after '1.4.9' comes '1.5.0'",
     "def next_version(v):\n    p = [int(x) for x in v.split('.')]\n    i = len(p) - 1\n    p[i] += 1\n    while i > 0 and p[i] > 9:\n        p[i] = 0\n        i -= 1\n        p[i] += 1\n    return '.'.join(map(str, p))",
     ["'1.4.9'", "'2.0.3'"], ["'0.9.9'", "'9.9.9'", "'10.9.9'", "'1.0'", "'7'", "'3.9'"]),
    ("rotate_words", "takes a sentence and an integer n and rotates the order of its words to the right by n places. Words are separated by single spaces, and n may be larger than the number of words",
     "def rotate_words(s, n):\n    w = s.split(' ')\n    n %= len(w)\n    return ' '.join(w[-n:] + w[:-n]) if n else s",
     ["'one two three', 1", "'a b c d', 2"], ["'a b c', 0", "'a b c', 3", "'a b c', 4", "'word', 5", "'', 2", "'x y', 7"]),
    ("change", "takes an amount and a list of coin values and returns the smallest number of coins that add up to the amount, or -1 if that is impossible. Every coin can be used any number of times",
     "def change(a, c):\n    d = [0] + [10**9] * a\n    for i in range(1, a + 1):\n        d[i] = min([d[i - k] + 1 for k in c if k <= i] + [10**9])\n    return d[a] if d[a] < 10**9 else -1",
     ["11, [1, 2, 5]", "3, [2]"], ["0, [1]", "6, [1, 3, 4]", "7, [2, 4]", "100, [25, 10, 5]", "8, [1, 4, 5]", "1, [2, 3]"]),
    ("top_words", "takes a text and an integer k and returns the k most frequent words as a list. Words are compared in lower case and consist of letters only; words that are equally frequent are ordered alphabetically",
     "import re\ndef top_words(t, k):\n    d = {}\n    for w in re.findall('[a-z]+', t.lower()):\n        d[w] = d.get(w, 0) + 1\n    return sorted(d, key=lambda w: (-d[w], w))[:k]",
     ["'the cat and the dog', 2", "'b a b a c', 3"], ["'', 3", "'One, one. TWO!', 1", "'x y z', 5", "'to be, or not to be', 2", "'a a a', 0", "'red blue red, blue green', 2"]),
    ("diagonals", "takes a square matrix and returns the absolute difference between the sums of its two diagonals",
     "def diagonals(m):\n    n = len(m)\n    return abs(sum(m[i][i] - m[i][n - 1 - i] for i in range(n)))",
     ["[[1, 2], [3, 4]]", "[[1, 2, 3], [4, 5, 6], [9, 8, 9]]"], ["[[5]]", "[[1, 0], [0, 1]]", "[[2, 0, 0], [0, 7, 0], [0, 0, 2]]", "[]", "[[-1, 4], [4, -1]]", "[[1, 1, 1], [1, 1, 1], [1, 1, 5]]"]),
    ("unflatten", "takes a dictionary whose keys are paths such as 'a.b' and returns the nested dictionary, so {'a.b': 1, 'a.c': 2} becomes {'a': {'b': 1, 'c': 2}}",
     "def unflatten(d):\n    out = {}\n    for k, v in d.items():\n        p = k.split('.')\n        n = out\n        for x in p[:-1]:\n            n = n.setdefault(x, {})\n        n[p[-1]] = v\n    return out",
     ["{'a.b': 1, 'a.c': 2}", "{'x': 5}"], ["{}", "{'a.b.c': 1}", "{'a.b.c': 1, 'a.b.d': 2, 'e': 3}", "{'a': 1, 'b.c': 2}", "{'p.q': [1, 2]}", "{'m.n': None, 'm.o': 'x'}"]),
    ("collatz_peak", "returns the largest value reached in the Collatz sequence that starts at n, including n itself. An even number is halved, an odd one is tripled and increased by one, until 1 is reached",
     "def collatz_peak(n):\n    p = n\n    while n != 1:\n        n = n // 2 if n % 2 == 0 else 3 * n + 1\n        p = max(p, n)\n    return p",
     ["6", "4"], ["1", "7", "27", "16", "9", "2"]),
    ("interleave", "takes a list of lists and returns their elements taken in turn: the first of each, then the second of each, and so on. Lists that have run out are skipped",
     "def interleave(x):\n    out = []\n    for i in range(max(map(len, x), default=0)):\n        out += [l[i] for l in x if i < len(l)]\n    return out",
     ["[[1, 2, 3], [4, 5]]", "[['a'], ['b', 'c']]"], ["[]", "[[], [1]]", "[[1], [2], [3]]", "[[1, 2, 3], [], [4]]", "[[0]]", "[[1, 2], [3, 4], [5, 6]]"]),
    ("checksum", "returns True if a string of digits passes the Luhn check: from the right, every second digit is doubled, 9 is subtracted if the result is above 9, and the sum of all digits must be divisible by 10",
     "def checksum(s):\n    t = 0\n    for i, c in enumerate(reversed(s)):\n        d = int(c)\n        if i % 2:\n            d = d * 2 - 9 * (d * 2 > 9)\n        t += d\n    return t % 10 == 0",
     ["'79927398713'", "'79927398710'"], ["'0'", "'18'", "'4539578763621486'", "'1'", "'59'", "'4539578763621487'"]),
    ("trim_mean", "takes a list of numbers and an integer k, removes the k smallest and the k largest values, and returns the mean of the rest rounded to 2 decimals, or None if nothing is left",
     "def trim_mean(x, k):\n    y = sorted(x)[k:len(x) - k]\n    return round(sum(y) / len(y), 2) if len(x) > 2 * k else None",
     ["[1, 2, 3, 4, 100], 1", "[5, 7], 1"], ["[1, 2, 3], 0", "[], 0", "[10, 0, 5, 5], 1", "[1, 2, 4], 1", "[9], 0", "[1, 1, 2, 9, 9, 9], 2"]),
]  # fmt: skip


def _run_reference(source: str, name: str, arguments: str) -> str:
    """The reference programs are part of this file, not written by a model."""
    space: dict[str, Any] = {}
    exec(source, space)  # noqa: S102
    return repr(eval(f"{name}({arguments})", space))  # noqa: S307


def programs() -> list[Task]:
    tasks = []
    for name, purpose, source, shown, hidden in _PROGRAMS:
        examples = [Example(call=f"{name}({a})", expected=_run_reference(source, name, a)) for a in shown]
        kept = [Example(call=f"{name}({a})", expected=_run_reference(source, name, a)) for a in hidden]
        listed = "\n".join(f"{e.call} -> {e.expected}" for e in examples)
        inside = ", ".join("xyz"[i] for i in range(_arity(shown[0])))
        text = f"Write a Python function `{name}({inside})` that {purpose}.\n\nExamples:\n{listed}"
        problem = Problem(text=text, domain=Domain.PROGRAMMING, answer_kind=AnswerKind.CODE, examples=examples)
        tasks.append(Task(id=f"program/{name}", family=name, domain=Domain.PROGRAMMING, problem=problem, truth=source, hidden=kept))
    return tasks


def _arity(arguments: str) -> int:
    import ast

    call = ast.parse(f"f({arguments})", mode="eval").body
    assert isinstance(call, ast.Call)
    return len(call.args)


SEEN: dict[Domain, list[Family]] = {
    Domain.MATHEMATICS: [leftovers, tickets, divisibility],
    Domain.SCIENCE: [journey, circuit, dataset_statistic],
    Domain.ANALYTICAL: [queue, islanders],
}
HELD_OUT: dict[Domain, list[Family]] = {
    Domain.MATHEMATICS: [price_chain, linear_equation, committee],
    Domain.SCIENCE: [mixing, decay, gas],
    Domain.ANALYTICAL: [project, assignment],
}


def build(split: str, per_domain: int, seed: int = 2026) -> list[Task]:
    """`train` uses the seen families only. `test` takes half from them, with other numbers, and half from held-out ones."""
    if split not in ("train", "test"):
        raise ValueError(f"{split} is not a split")
    tasks = []
    for domain, seen in SEEN.items():
        families = [seen[i % len(seen)] for i in range(per_domain)]
        if split == "test":
            # In turn, so that a larger benchmark contains every problem of a smaller one.
            held = HELD_OUT[domain]
            families = [(held if i % 2 else seen)[i // 2 % len(held if i % 2 else seen)] for i in range(per_domain)]
        for i, family in enumerate(families):
            # Seeded by name, so that adding a family does not change the others.
            generator = random.Random(f"{seed}:{split}:{family.__name__}:{i}")
            problem, truth = family(generator)
            tasks.append(Task(id=f"{split}/{family.__name__}/{i}", family=family.__name__, domain=domain, problem=problem, truth=truth))
    code = programs()
    random.Random(seed).shuffle(code)
    middle = len(code) // 2
    chosen = code[:middle] if split == "train" else code[middle:]
    return tasks + chosen[:per_domain]


def is_held_out(task: Task) -> bool:
    if task.domain is Domain.PROGRAMMING:
        return True  # every function appears in one split only
    return task.family in {f.__name__ for f in HELD_OUT[task.domain]}
