"""Ontology alignment: map attribute and relation names from different datasets onto one canonical vocabulary.

Names are matched in three steps: the configured synonym table, then the normalised form (units and punctuation
stripped), then similarity of the names' embeddings against known canonical names. Units embedded in column names
("density_g_cm3", "melting_point_k") are recognised and returned with the canonical attribute.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..common import units
from ..common.text import normalise_name

BUILTIN_SYNONYMS: dict[str, list[str]] = {
    "is_a": ["is a", "is an", "type", "category", "class", "kind", "type_of", "kind_of", "instance_of", "classification"],
    "part_of": ["component_of", "belongs_to", "member_of", "is part of"],
    "contains": ["consists_of", "includes", "comprises", "has_part"],
    "composed_of": ["made_of", "alloy_of", "made from", "composed of"],
    "causes": ["leads_to", "results_in", "produces", "drives", "induces", "triggers"],
    "increases": ["raises", "boosts", "enhances", "amplifies"],
    "decreases": ["reduces", "lowers", "diminishes", "suppresses", "inhibits"],
    "used_for": ["used_in", "application", "applications", "use", "uses"],
    "proportional_to": ["scales_with", "directly proportional to"],
    "inversely_proportional_to": ["inversely proportional to"],
    "measured_in": ["unit", "units", "si_unit"],
    "discovered_by": ["discoverer", "found_by", "named_after"],
    "located_in": ["location", "found_in", "occurs_in"],
    "boiling_point": ["boils_at", "boiling_temperature", "bp", "boiling point"],
    "melting_point": ["melts_at", "melting_temperature", "mp", "melting point"],
    "freezing_point": ["freezes_at", "freezing point"],
    "density": ["rho", "mass_density", "specific_mass"],
    "thermal_conductivity": ["conductivity", "k_thermal", "thermal conductivity", "heat_conductivity"],
    "youngs_modulus": ["elastic_modulus", "e_modulus", "young's modulus", "youngs modulus", "modulus_of_elasticity"],
    "specific_heat": ["specific_heat_capacity", "heat_capacity", "cp"],
    "temperature": ["temp", "t"],
    "pressure": ["press", "p"],
    "speed": ["velocity"],
    "mass": ["weight"],
    "atomic_number": ["z", "proton_number"],
    "symbol": ["chemical_symbol", "element_symbol"],
    "value": ["constant_value", "numeric_value"],
}

UNIT_SUFFIXES = {
    "k": "K", "kelvin": "K", "c": "°C", "degc": "°C", "celsius": "°C", "f": "°F", "degf": "°F",
    "kg_m3": "kg/m3", "kgm3": "kg/m3", "g_cm3": "g/cm3", "gcm3": "g/cm3", "w_mk": "W/(m·K)", "w_m_k": "W/(m·K)",
    "gpa": "GPa", "mpa": "MPa", "kpa": "kPa", "pa": "Pa", "bar": "bar", "atm": "atm", "m_s": "m/s", "km_h": "km/h",
    "kg": "kg", "g": "g", "mg": "mg", "m": "m", "cm": "cm", "mm": "mm", "km": "km", "s": "s", "ms": "ms", "min": "min",
    "h": "h", "hz": "Hz", "khz": "kHz", "j": "J", "kj": "kJ", "mj": "MJ", "w": "W", "kw": "kW", "mw": "MW",
    "pct": "%", "percent": "%", "j_kgk": None, "j_kg_k": None, "ev": "eV", "v": "V", "a": "A", "n": "N", "kn": "kN",
}


@dataclass(frozen=True)
class AlignedName:
    canonical: str
    unit: str | None
    method: str  # synonym | normalised | embedding | new
    score: float


def _slug(text: str) -> str:
    text = normalise_name(text.replace("'", ""))
    return re.sub(r"[^a-z0-9]+", "_", text).strip("_")


class Ontology:
    def __init__(self, synonyms: dict[str, list[str]] | None = None, embedder: Any = None,
                 embedding_threshold: float = 0.82) -> None:
        self.synonyms: dict[str, str] = {}
        self.canonical: set[str] = set()
        merged: dict[str, list[str]] = {k: list(v) for k, v in BUILTIN_SYNONYMS.items()}
        for key, values in (synonyms or {}).items():
            merged.setdefault(key, []).extend(values)
        for canonical, names in merged.items():
            self.canonical.add(canonical)
            self.synonyms[_slug(canonical)] = canonical
            for name in names:
                self.synonyms[_slug(name)] = canonical
        self.embedder = embedder
        self.embedding_threshold = embedding_threshold
        self._canonical_list: list[str] = []
        self._canonical_emb: np.ndarray | None = None

    def split_unit(self, name: str) -> tuple[str, str | None]:
        """'density_g_cm3' -> ('density', 'g/cm3'); 'Temperature (°C)' -> ('temperature', '°C')."""
        bracket = re.search(r"[\(\[]\s*([^)\]]+)\s*[\)\]]\s*$", name)
        if bracket and units.lookup(bracket.group(1)):
            return _slug(name[: bracket.start()]), units.lookup(bracket.group(1)).symbol
        slug = _slug(name)
        parts = slug.split("_")
        for take in (3, 2, 1):
            if len(parts) > take:
                suffix = "_".join(parts[-take:])
                if suffix in UNIT_SUFFIXES and UNIT_SUFFIXES[suffix] is not None:
                    base = "_".join(parts[:-take])
                    ambiguous = take == 1 and len(suffix) == 1
                    known_base = base in self.synonyms or base in self.canonical or (
                        suffix in {"c", "k", "f"} and re.search(r"temp|point|melt|boil|freez", base) is not None)
                    if base and (not ambiguous or known_base):
                        return base, UNIT_SUFFIXES[suffix]
        return slug, None

    def align(self, name: str) -> AlignedName:
        base, unit = self.split_unit(name)
        if name in self.canonical:
            return AlignedName(name, None, "normalised", 1.0)
        slug = _slug(name)
        if slug in self.synonyms:
            # A synonym listed with its unit ("density_kg_m3") still carries that unit.
            return AlignedName(self.synonyms[slug], unit if base != slug else None, "synonym", 1.0)
        if base in self.synonyms:
            return AlignedName(self.synonyms[base], unit, "synonym", 1.0)
        if base in self.canonical:
            return AlignedName(base, unit, "normalised", 1.0)
        if name in self.canonical:
            return AlignedName(name, None, "normalised", 1.0)
        if self.embedder is not None and self.canonical:
            if self._canonical_emb is None or len(self._canonical_list) != len(self.canonical):
                self._canonical_list = sorted(self.canonical)
                self._canonical_emb = self.embedder.encode([c.replace("_", " ") for c in self._canonical_list])
            query = self.embedder.encode([base.replace("_", " ")])[0]
            sims = self._canonical_emb @ query
            best = int(np.argmax(sims))
            if sims[best] >= self.embedding_threshold:
                return AlignedName(self._canonical_list[best], unit, "embedding", float(sims[best]))
        return AlignedName(base or slug, unit, "new", 0.0)

    def register(self, canonical: str, *names: str) -> None:
        self.canonical.add(canonical)
        self.synonyms[_slug(canonical)] = canonical
        for n in names:
            self.synonyms[_slug(n)] = canonical
        self._canonical_emb = None

    def relation(self, phrase: str) -> str:
        return self.align(phrase).canonical
