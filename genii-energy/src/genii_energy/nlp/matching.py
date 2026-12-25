"""Which study an instruction asks for, and which of its inputs the instruction gives."""

from __future__ import annotations

import math
import re
import types
import typing
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Literal, get_args, get_origin

from genii_energy.fields import hints_of, is_primary, unit_of
from genii_energy.nlp.lexicon import CHOICES
from genii_energy.nlp.quantities import Quantity, date_in, years_in
from genii_energy.studies.core import Study, load_engines
from genii_energy.units import UnitError, convert, dimension

# Inputs without a unit label whose name says what they count.
SUFFIX = {"hours": "h", "years": "year", "life_years": "year", "chargers": "vehicle", "vehicles_per_day": "vehicle", "customers": "customer", "_millions": "vehicle", "output_t": "t", "steel_t": "t", "_t_per_h": "t/h", "kg_s": "kg/s", "_mt": "t", "volume_million_m3": "m3", "storage_million_m3": "m3", "base_twh": "TWh", "wave_height_m": "m", "full_load_hours": "h", "electricity_t": "tCO2e"}
FACTOR = {"_millions": 1e6, "_mt": 1e6, "million_m3": 1e6}


@dataclass
class Match:
    study: Study
    score: float
    span: str


STOP = set("the a an of in on at to for and or with our my this that is are be by from as it its what how does do we i can will would show run calculate model simulate system please me between into per".split())


def tokens(text: str) -> list[str]:
    """Words without endings, so that "forecasting" and "forecast" meet."""
    out = []
    for w in re.findall(r"[a-z][a-z0-9]+", text.lower().replace("-", " ")):
        if w in STOP:
            continue
        for end in ("ations", "ation", "ings", "ing", "ies", "ers", "er", "ed", "es", "s", "e"):
            if w.endswith(end) and len(w) - len(end) >= 4:
                w = w[: -len(end)]
                break
        out.append(w)
    return out


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, Counter[str]], dict[str, float], dict[str, float]]:
    """Term weights of every study, from its title, description, examples and input names."""
    docs: dict[str, Counter[str]] = {}
    for s in load_engines().values():
        terms: Counter[str] = Counter()
        for part, weight in ((s.title, 4), (" ".join(s.examples), 3), (s.description, 1), (s.id.replace(".", " ").replace("_", " "), 2), (" ".join(f.title or "" for f in s.input.model_fields.values()), 1)):
            for t in tokens(part):
                terms[t] += weight
        docs[s.id] = terms
    spread = Counter(t for d in docs.values() for t in d)
    idf = {t: math.log(len(docs) / n) + 0.2 for t, n in spread.items()}
    size = {k: math.sqrt(sum((1 + math.log(n)) ** 2 * idf[t] ** 2 for t, n in d.items())) for k, d in docs.items()}
    return docs, idf, size


@lru_cache(maxsize=1024)
def _gapped(pattern: str) -> re.Pattern[str]:
    count = iter(range(99))
    return re.compile(re.sub(r"(?<!\\)\.\*", lambda _: f"(?P<gap{next(count)}>.*)", pattern), re.I)


def rank(text: str) -> list[Match]:
    """Studies by how well they fit: their patterns, without what stands in the gaps, and the likeness of the words."""
    docs, idf, size = _index()
    query = Counter(t for t in tokens(text) if t in idf)
    length = math.sqrt(sum((idf[t] * n) ** 2 for t, n in query.items())) or 1.0
    out = []
    for s in load_engines().values():
        best, total, span = 0.0, 0.0, ""
        for p in s.patterns:
            m = _gapped(p).search(text)
            if not m:
                continue
            gaps = " ".join(g for k, g in m.groupdict().items() if k.startswith("gap") and g)
            words = max(1, len(tokens(m[0])) - len(tokens(gaps)))
            score = 1.6 + 0.7 * min(words, 4)
            total += 0.2 * score
            if score > best:
                best, span = score, m[0]
        d = docs[s.id]
        like = sum(idf[t] * n * (1 + math.log(d[t])) * idf[t] for t, n in query.items() if t in d) / (length * size[s.id])
        if best or like > 0.12:
            out.append(Match(s, best + total + 7 * like, span))
    return sorted(out, key=lambda m: -m.score)


@dataclass
class Filled:
    inputs: dict[str, Any] = field(default_factory=dict)
    used: list[Quantity] = field(default_factory=list)
    defaults: list[str] = field(default_factory=list)


def _label(name: str, info: Any) -> str:
    unit = unit_of(info)
    if unit:
        return unit
    return next((u for s, u in SUFFIX.items() if name.endswith(s)), "")


def _options(annotation: Any) -> tuple[Any, ...]:
    if get_origin(annotation) is Literal:
        return get_args(annotation)
    if get_origin(annotation) in (typing.Union, types.UnionType, list):
        for a in get_args(annotation):
            if o := _options(a):
                return o
    return ()


def _near(text: str, q: Quantity, words: list[str], title: str) -> float:
    """How strongly the words around a quantity point at an input. The closest words count most."""
    before, after = text[max(0, q.start - 34) : q.start].lower(), text[q.end : q.end + 34].lower()
    # Words beyond a comma or "and" belong to something else.
    before = re.split(r",|;|\band\b|\bwith\b", before)[-1]
    after_near = re.split(r",|;|\band\b|\bwith\b|\bfrom\b|\bto\b|\bat\b", after)[0]
    score = 0.0
    for w in words:
        if re.search(rf"\b{re.escape(w)}", after_near):
            # In "40% demand growth" the last word is the head of the phrase.
            score = max(score, 2.8 + min(after_near.find(w), 20) / 100)
        if re.search(rf"\b{re.escape(w)}", before):
            score = max(score, 2.6 - (len(before) - before.rfind(w)) / 50)
        if re.search(rf"\b{re.escape(w)}", q.text.lower()):
            score = max(score, 2.5)
    for w in re.findall(r"[a-z]{4,}", title.lower()):
        if w in after_near or w in before:
            score += 0.35
    return score


def fill(s: Study, text: str, found: list[Quantity], given: dict[str, Any] | None = None) -> Filled:
    """Give each quantity to the input it fits best, by dimension first and by the words around it second."""
    out = Filled(dict(given or {}))
    fields = s.input.model_fields
    pairs: list[tuple[float, Quantity, str, float]] = []
    open_ = [q for q in found if not q.used]
    labels = {n: _label(n, i) for n, i in fields.items()}
    for q in open_:
        only = sum(1 for label in labels.values() if label and _fit(q, label, 0) is not None) == 1
        for name, info in fields.items():
            if name in out.inputs or name in ("seed", "steps", "max_steps"):
                continue
            label = _label(name, info)
            hints, title = hints_of(info), (info.title or name)
            near = _near(text, q, hints, title)
            if not q.unit:
                # A plain number needs a word that names the input.
                if label or not hints or near < 1.5 or info.annotation is bool or _options(info.annotation):
                    if not (label in ("vehicle", "customer") and near >= 1.5):
                        continue
                follows = text[q.end : q.end + 24].lower()
                times = 365 if name.endswith("_per_year") and re.search(r"(per|a|each) day|daily", follows) else 1 / 365 if name.endswith("_per_day") and re.search(r"(per|a|each) year", follows) else 1
                pairs.append((near, q, name, q.value * times))
                continue
            value = _fit(q, label, near)
            if value is None and not label and hints and near >= 1.5 and q.unit in ("%", "h", "year", "vehicle"):
                value = q.value
            if value is None:
                continue
            value /= next((f for k, f in FACTOR.items() if name.endswith(k)), 1.0)
            bounds = _bounds(info)
            if not bounds[0] <= value <= bounds[1]:
                continue
            score = near + (0.0 if not is_primary(info) else 1.0 if near == 0 else 0.15) + (0.3 if not hints else 0.0)
            # An input that its own words describe is no place for a number that stands elsewhere.
            if hints and near == 0 and not is_primary(info) and not (only and q.unit != "%"):
                score = -1.0 if dimension_of(q.unit) != "percent" else -2.0
            pairs.append((score, q, name, value))
    taken: set[str] = set()
    for score, q, name, value in sorted(pairs, key=lambda x: (-x[0], x[1].start)):
        if name in taken or q.used or score < 0:
            continue
        info = fields[name]
        allowed = _options(info.annotation)
        if allowed and all(isinstance(o, int) for o in allowed):
            value = min(allowed, key=lambda o: abs(o - value))
        elif info.annotation is int or int in get_args(info.annotation):
            value = round(value)
        out.inputs[name] = float(f"{value:.10g}") if isinstance(value, float) else value
        taken.add(name)
        q.used = True
        out.used.append(q)
    _choices(s, text, out)
    _switches(s, text, out)
    _dates(s, text, out)
    out.defaults = [f"{i.title or n}: {i.default:g} {unit_of(i) or ''}".strip() for n, i in fields.items() if is_primary(i) and n not in out.inputs and isinstance(i.default, int | float) and not isinstance(i.default, bool)]
    return out


def dimension_of(unit: str) -> str:
    try:
        return dimension(unit)
    except UnitError:
        return ""


def _bounds(info: Any) -> tuple[float, float]:
    low, high = -math.inf, math.inf
    for m in info.metadata:
        low = max(low, getattr(m, "ge", None) if getattr(m, "ge", None) is not None else -math.inf, getattr(m, "gt", None) if getattr(m, "gt", None) is not None else -math.inf)
        high = min(high, getattr(m, "le", None) if getattr(m, "le", None) is not None else math.inf, getattr(m, "lt", None) if getattr(m, "lt", None) is not None else math.inf)
    return low, high


def _fit(q: Quantity, label: str, near: float) -> float | None:
    if not label:
        return None
    if q.unit == "GBP/t" and label == "GBP/tCO2e":
        return q.value
    if q.unit == "GBP/tCO2e" and label == "GBP/t":
        return None
    if q.unit == "GBP" and label.startswith("GBP/"):  # "£85 power": the unit follows from the word beside it.
        return q.value if near >= 1.5 else None
    if q.unit == "t/day" and label == "t/day":
        return q.value
    if {q.unit, label} == {"vehicle", "customer"}:
        return None
    if label == "year" and q.unit != "year":
        return None
    try:
        return convert(q.value, q.unit, label)
    except UnitError:
        return None


def _choices(s: Study, text: str, out: Filled) -> None:
    for name, info in s.input.model_fields.items():
        if name in out.inputs:
            continue
        options = [o for o in _options(info.annotation) if isinstance(o, str)]
        hits: list[tuple[int, int, str]] = []
        for o in options:
            pattern = CHOICES.get(o) or re.escape(o.replace("_", " "))
            if name == "change":
                pattern = CHANGE.get(o, r"(?!)")
            m = re.search(pattern, text, re.I)
            if m:
                hits.append((m.start(), -len(m[0]), o))
        if not hits:
            continue
        if get_origin(info.annotation) is list:
            chosen = [o for _, _, o in sorted(hits)]
            if len(chosen) >= 2 or name != "technologies":
                out.inputs[name] = chosen
        elif name in ("method", "grid", "case") and name == "case" and not re.search(r"maximum|minimum", text, re.I):
            continue
        else:
            # The most specific word wins: "arc furnace" before "steel".
            order = [o for o in options if any(h[2] == o for h in hits)]
            best = max(hits, key=lambda h: (SPECIAL.get(h[2], 0), -h[1], -h[0]))[2]
            out.inputs[name] = best if len(order) > 1 else order[0]
    if s.id == "markets.simulate" and out.inputs.get("change") in ("wind", "solar", "interconnector", "storage", "demand", "gas_capacity"):
        moved = out.inputs.pop("p_mw", None)
        if moved is not None and re.search(r"\b(less|fewer|lower|reduc\w+|remov\w+|clos\w+)\b", text, re.I):
            moved = -moved
        if moved is not None:
            out.inputs["p_mw"] = moved


CHANGE = {
    "wind": r"\bwind\b", "solar": r"\bsolar\b", "nuclear_outage": r"nuclear", "gas_price": r"gas price|price of gas", "carbon_price": r"carbon price|price of carbon", "interconnector": r"interconnector",
    "storage": r"storage|batter", "demand": r"\bdemand\b|data cent|heat pump", "gas_capacity": r"gas (?:capacity|plant|station)",
}  # fmt: skip
SPECIAL = {"steel_eaf": 2, "ocgt": 2, "gas_engine": 2, "hydrogen_turbine": 2, "fuel_cell": 2, "smr_ccs": 2, "surplus": 3, "wind_only": 2, "gas_price": 2, "carbon_price": 2, "generation_outage": 2, "interconnector_outage": 3, "salt_cavern": 1, "liquid": 1, "steel_bf": 1, "sector": 1, "model": 1, "wind_offshore": 1}


def _switches(s: Study, text: str, out: Filled) -> None:
    for name, info in s.input.model_fields.items():
        if info.annotation is not bool or name in out.inputs:
            continue
        words = hints_of(info) or [name.replace("_", " ")]
        for w in words:
            m = re.search(rf"(\b(?:no|without|ignor\w+|not|except)\b[\w\s]{{0,12}})?\b{re.escape(w)}", text, re.I)
            if m:
                out.inputs[name] = not m[1]
                break
        if name == "offshore" and name not in out.inputs and re.search(r"\bonshore\b", text, re.I):
            out.inputs[name] = False
        if name == "islanded" and re.search(r"without (?:the )?(?:external |main )?grid", text, re.I):
            out.inputs[name] = True


def _dates(s: Study, text: str, out: Filled) -> None:
    fields = s.input.model_fields
    if "start" in fields and "start" not in out.inputs and (d := date_in(text)):
        out.inputs["start"] = d
    years = years_in(text)
    if years and "horizon_years" in fields and "horizon_years" not in out.inputs:
        options = _options(fields["horizon_years"].annotation)
        out.inputs["horizon_years"] = min(options, key=lambda o: abs(o - (years[-1] - 2026)))
    if years and s.id == "demand.long_term" and "years" not in out.inputs:
        out.inputs["years"] = max(5, years[-1] - 2026)
