"""Knowledge extraction: claims (subject, relation, object) from text passages and from table rows.

Text uses a set of lexico-syntactic patterns over sentences (attribute statements with quantities, class
membership, composition, causation, proportionality, use, discovery), with negation detected and kept as polarity.
Tables become claims through an entity column: every other column is an attribute of that row's entity, with
units read from the schema or the column name. Every claim records the sentence or row it came from.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

import pyarrow as pa

from ..common import units
from ..common.text import STOPWORDS, normalise_name, sentences
from ..ingestion.schema_detector import UNIT_VALUE_RE, DatasetSchema
from .ontology import Ontology

NP = r"(?P<{name}>(?:the |a |an )?[A-Za-z][\w\-'’/]*(?: [\w\-'’/]+){{0,5}}?)"
NEG = r"(?P<neg>\b(?:not|never|no longer)\b )?"


def _np(name: str) -> str:
    return NP.format(name=name)


VALUE = r"(?P<value>[-+]?\d[\d,]*(?:\.\d+)?(?:[eE][-+]?\d+)?\s*(?:degrees? (?:celsius|fahrenheit)|°\s?[CF]|℃|℉|[A-Za-zµ%][\w/^·³²()\-]*)?)"

# (pattern, relation or attribute group name, kind). Order matters: more specific patterns first.
TEXT_PATTERNS: list[tuple[re.Pattern[str], str, str]] = [
    (re.compile(rf"^{_np('subject')} (?:does |do )?{NEG}(?P<verb>boils|boil|melts|melt|freezes|freeze|sublimes|sublime)s? at {VALUE}", re.IGNORECASE), "verb_attribute", "quantity"),
    (re.compile(rf"^the (?P<attribute>[\w\- ]+?) of {_np('subject')} (?:is|are|was|equals|measures) (?:about |approximately |roughly |around )?{VALUE}", re.IGNORECASE), "attribute", "quantity"),
    (re.compile(rf"^{_np('subject')} (?:has|have|had) (?:a|an) (?P<attribute>[\w\- ]+?) of (?:about |approximately |roughly |around )?{VALUE}", re.IGNORECASE), "attribute", "quantity"),
    (re.compile(rf"^{_np('subject')}['’]s (?P<attribute>[\w\- ]+?) (?:is|are|was) (?:about |approximately )?{VALUE}", re.IGNORECASE), "attribute", "quantity"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}(?:an? )?(?:alloy|mixture|compound) of {_np('object')}$", re.IGNORECASE), "composed_of", "entity_list"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}(?:made|composed|formed) (?:of|from) {_np('object')}$", re.IGNORECASE), "composed_of", "entity_list"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}(?:directly )?proportional to {_np('object')}$", re.IGNORECASE), "proportional_to", "entity"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}inversely proportional to {_np('object')}$", re.IGNORECASE), "inversely_proportional_to", "entity"),
    (re.compile(rf"^{_np('object')} (?:is|are|was|were) {NEG}caused by {_np('subject')}$", re.IGNORECASE), "causes", "entity"),
    (re.compile(rf"^{_np('subject')} (?:does |do |can |may )?{NEG}(?P<verb>causes?|leads? to|results? in|produces?|drives?|induces?|triggers?|increases?|raises?|decreases?|reduces?|lowers?|inhibits?) {_np('object')}$", re.IGNORECASE), "verb_relation", "entity"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}(?:a |an )?(?:part|component) of {_np('object')}$", re.IGNORECASE), "part_of", "entity"),
    (re.compile(rf"^{_np('subject')} (?:consists|consist) of {_np('object')}$", re.IGNORECASE), "contains", "entity_list"),
    (re.compile(rf"^{_np('subject')} (?:contains|contain|includes|include) {_np('object')}$", re.IGNORECASE), "contains", "entity_list"),
    (re.compile(rf"^{_np('subject')} (?:is|are) {NEG}(?:widely |commonly |often )?used (?:in|for) {_np('object')}$", re.IGNORECASE), "used_for", "entity_list"),
    (re.compile(rf"^{_np('subject')} (?:is|are) measured in {_np('object')}$", re.IGNORECASE), "measured_in", "entity"),
    (re.compile(rf"^{_np('subject')} (?:was|were) discovered by {_np('object')}(?: in (?P<year>\d{{3,4}}))?$", re.IGNORECASE), "discovered_by", "entity"),
    (re.compile(rf"^{_np('subject')} (?:is|are) (?:located|found) in {_np('object')}$", re.IGNORECASE), "located_in", "entity"),
    (re.compile(rf"^{_np('subject')} (?:is|are|was) {NEG}(?:a|an|the) {_np('object')}$", re.IGNORECASE), "is_a", "entity"),
    (re.compile(rf"^{_np('subject')} (?:equals|is equal to) {VALUE}$", re.IGNORECASE), "value", "quantity"),
]

VERB_ATTRIBUTES = {"boil": "boiling_point", "melt": "melting_point", "freeze": "freezing_point", "sublime": "sublimation_point"}
VERB_RELATIONS = {"cause": "causes", "lead": "causes", "result": "causes", "produce": "causes", "drive": "causes",
                  "induce": "causes", "trigger": "causes", "increase": "increases", "raise": "increases",
                  "decrease": "decreases", "reduce": "decreases", "lower": "decreases", "inhibit": "decreases"}
CUT_WORDS = re.compile(r"\b(which|that|who|whose|where|when|because|while|although|if|since|whereas)\b.*$", re.IGNORECASE)


@dataclass
class Claim:
    subject: str
    relation: str
    object: str
    object_kind: str  # entity | quantity | literal
    value_num: float | None = None
    unit: str | None = None
    polarity: bool = True
    confidence: float = 0.7
    statement: str = ""
    record_id: str | None = None
    dataset_id: str | None = None
    version_id: str | None = None
    source: str = "text"  # text | table
    pattern: str = ""
    origin: str = "original"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def subject_key(self) -> str:
        return normalise_name(self.subject)

    @property
    def object_key(self) -> str:
        return normalise_name(self.object)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def as_fact_text(self) -> tuple[str, str]:
        """(prompt, completion) used to teach and test the model: subject and relation -> object."""
        rel = self.relation.replace("_", " ")
        negation = "not " if not self.polarity else ""
        return f"{self.subject} | {negation}{rel} |", f" {self.object}"


def clean_np(text: str) -> str:
    text = CUT_WORDS.sub("", text).strip(" ,;:.\"'()[]")
    text = re.sub(r"^(?:the|a|an|this|these|those|its|their)\s+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+(?:also|too|as well)$", "", text, flags=re.IGNORECASE)
    words = text.split()
    while words and words[-1].lower() in STOPWORDS:
        words.pop()
    while words and words[0].lower() in STOPWORDS:
        words.pop(0)
    return " ".join(words[:6])


def _split_list(text: str) -> list[str]:
    parts = re.split(r",\s*|\s+and\s+|\s+or\s+|\s*&\s*", text)
    return [clean_np(p) for p in parts if clean_np(p)]


def _parse_value(raw: str) -> tuple[str, float | None, str | None]:
    raw = raw.strip().rstrip(".")
    found = units.find_quantities(raw)
    if found:
        value, symbol, _, _ = found[0]
        return units.format_quantity(value, symbol), value, symbol
    try:
        value = float(re.sub(r"[,\s]", "", raw))
        return raw, value, None
    except ValueError:
        return raw, None, None


class KnowledgeExtractor:
    def __init__(self, ontology: Ontology | None = None) -> None:
        self.ontology = ontology or Ontology()

    # -------------------------------------------------------------------------------------- text
    def extract_text(self, text: str, record_id: str | None = None, dataset_id: str | None = None,
                     version_id: str | None = None) -> list[Claim]:
        claims: list[Claim] = []
        for sentence in sentences(text):
            body = sentence.strip().rstrip(".!?;")
            body = re.sub(r"^(?:in (?:general|practice|addition)|however|thus|therefore|moreover|typically|"
                          r"at (?:sea level|standard pressure|room temperature)),?\s+", "", body, flags=re.IGNORECASE)
            for pattern, relation, kind in TEXT_PATTERNS:
                match = pattern.match(body)
                if not match:
                    continue
                claims.extend(self._claims_from_match(match, relation, kind, sentence, record_id, dataset_id,
                                                      version_id, pattern.pattern[:40]))
                break
        return claims

    def _claims_from_match(self, match: re.Match[str], relation: str, kind: str, sentence: str,
                           record_id: str | None, dataset_id: str | None, version_id: str | None,
                           pattern: str) -> list[Claim]:
        groups = match.groupdict()
        subject = clean_np(groups.get("subject") or "")
        if not subject or subject.lower() in STOPWORDS or subject.lower() in {"it", "they", "this", "there"}:
            return []
        polarity = not bool(groups.get("neg"))
        base = {"statement": sentence, "record_id": record_id, "dataset_id": dataset_id, "version_id": version_id,
                "polarity": polarity, "source": "text", "pattern": pattern}
        if relation == "verb_attribute":
            verb = re.sub(r"(es|s)$", "", groups["verb"].lower())
            relation = VERB_ATTRIBUTES.get(verb, verb + "_point")
        elif relation == "verb_relation":
            verb = groups["verb"].lower().split()[0]
            verb = re.sub(r"(es|s)$", "", verb) if not verb.endswith("ss") else verb
            relation = VERB_RELATIONS.get(verb, VERB_RELATIONS.get(verb.rstrip("e"), "causes"))
        elif relation == "attribute":
            relation = self.ontology.align(groups["attribute"]).canonical
        else:
            relation = self.ontology.relation(relation)
        if kind == "quantity":
            text, value, unit = _parse_value(groups["value"])
            if value is None:
                return []
            if unit and not units.plausible(value, unit):
                return []
            return [Claim(subject, relation, text, "quantity", value, unit, confidence=0.8, **base)]
        objects = _split_list(groups.get("object") or "") if kind == "entity_list" else [clean_np(groups.get("object") or "")]
        out = []
        for obj in objects:
            if not obj or normalise_name(obj) == normalise_name(subject):
                continue
            claim = Claim(subject, relation, obj, "entity", confidence=0.7 if relation != "is_a" else 0.6, **base)
            if groups.get("year"):
                claim.extra["year"] = groups["year"]
            out.append(claim)
        return out

    # -------------------------------------------------------------------------------------- tables
    def entity_column(self, table: pa.Table, schema: DatasetSchema) -> str | None:
        candidates = []
        for f in schema.fields:
            if f.name.startswith("_") or f.semantic_type not in {"categorical", "identifier", "text"}:
                continue
            if f.semantic_type == "text" and f.stats.get("mean_length", 0) > 40:
                continue
            ratio = f.n_unique / max(1, schema.n_rows)
            name_bonus = 1.0 if re.search(r"(name|material|element|entity|substance|item|title|label|compound|species|"
                                          r"concept|subject|term)", f.name, re.IGNORECASE) else 0.0
            candidates.append((name_bonus + ratio, f.name))
        if not candidates:
            return None
        score, name = max(candidates)
        return name if score >= 0.6 else None

    def extract_table(self, table: pa.Table, schema: DatasetSchema, dataset_id: str | None = None,
                      version_id: str | None = None, max_rows: int = 20000) -> list[Claim]:
        entity_col = self.entity_column(table, schema)
        if entity_col is None:
            return []
        claims: list[Claim] = []
        attributes = []
        for f in schema.fields:
            if f.name in {entity_col} or f.name.startswith("_") or f.role in {"identifier", "metadata"}:
                continue
            if f.semantic_type in {"text", "vector", "json", "binary"}:
                continue
            aligned = self.ontology.align(f.name)
            unit = aligned.unit or (units.lookup(f.unit).symbol if f.unit and units.lookup(f.unit) else None)
            attributes.append((f, aligned.canonical, unit))
        rows = table.slice(0, max_rows).to_pylist()
        for row in rows:
            subject = row.get(entity_col)
            if subject is None or not str(subject).strip():
                continue
            subject = str(subject).strip()
            rid = row.get("_record_id")
            for f, attribute, unit in attributes:
                value = row.get(f.name)
                if value is None or (isinstance(value, float) and value != value) or (isinstance(value, str) and not value.strip()):
                    continue
                statement = f"{entity_col}={subject}; {f.name}={value}"
                base = {"record_id": rid, "dataset_id": dataset_id, "version_id": version_id, "source": "table",
                        "statement": statement, "pattern": f"column:{f.name}"}
                if f.semantic_type == "quantity" and isinstance(value, str):
                    m = UNIT_VALUE_RE.match(value)
                    if m:
                        number = float(m.group(1).replace(",", "."))
                        symbol = units.lookup(m.group(2)).symbol if units.lookup(m.group(2)) else m.group(2)
                        claims.append(Claim(subject, attribute, units.format_quantity(number, symbol), "quantity",
                                            number, symbol, confidence=0.9, **base))
                    continue
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    text = units.format_quantity(float(value), unit) if unit else (
                        str(int(value)) if float(value).is_integer() else f"{float(value):.6g}")
                    claims.append(Claim(subject, attribute, text, "quantity", float(value), unit, confidence=0.9,
                                        **base))
                else:
                    kind = "entity" if f.semantic_type == "categorical" else "literal"
                    relation = "is_a" if attribute in {"is_a", "category", "type", "class"} else attribute
                    claims.append(Claim(subject, relation, str(value).strip(), kind, confidence=0.85, **base))
        return self._entity_level(claims)

    @staticmethod
    def _entity_level(claims: list[Claim], max_varying: float = 0.1) -> list[Claim]:
        """Keep only attributes of the entity itself.

        When the entity column repeats (a table of tests or observations of each material), a column whose value
        changes between rows of the same entity is a measurement, not a property: 'Nickel length 2.52 m' from one
        beam test would contradict the next test. Such columns are left to statistical discovery; columns that are
        constant for every entity (a material's category) are kept once per entity."""
        groups: dict[tuple[str, str], list[Claim]] = {}
        for c in claims:
            groups.setdefault((normalise_name(c.subject), c.relation), []).append(c)
        repeated: dict[str, int] = {}
        varying: dict[str, int] = {}
        for (_, relation), members in groups.items():
            if len(members) < 2:
                continue
            repeated[relation] = repeated.get(relation, 0) + 1
            values = {m.value_num if m.value_num is not None else normalise_name(m.object) for m in members}
            if len(values) > 1:
                varying[relation] = varying.get(relation, 0) + 1
        measurement = {r for r, n in repeated.items() if varying.get(r, 0) / n > max_varying}
        out: list[Claim] = []
        for (_, relation), members in groups.items():
            if relation in measurement:
                continue
            values = {m.value_num if m.value_num is not None else normalise_name(m.object) for m in members}
            out.extend(members if len(values) > 1 else members[:1])
        return out
