"""Deterministic analysis of one instruction.

This is the engine that always runs, with or without a language model. It is transparent: the result
carries the cues that led to it, and anything it did not understand stays visible as `unmatched` text
instead of being dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from genii_code.core.models import Intent
from genii_code.nlp import lexicon


@dataclass
class Parsed:
    text: str
    intent: Intent = Intent.UNKNOWN
    confidence: float = 0.0
    cues: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=list)
    #: role -> language, from phrases such as "Rust for the backend".
    roles: dict[str, str] = field(default_factory=dict)
    #: The words each language was assigned to, in the author's own phrasing.
    role_phrases: dict[str, str] = field(default_factory=dict)
    application_type: str = "application"
    #: What is being built or changed, as a noun phrase.
    subject: str = ""
    #: Individually listed features and duties.
    items: list[str] = field(default_factory=list)
    exclusions: list[str] = field(default_factory=list)
    constraints: list[str] = field(default_factory=list)
    locales: list[str] = field(default_factory=list)
    databases: list[str] = field(default_factory=list)

    @property
    def lower(self) -> str:
        return self.text.lower()

    def excludes(self, pattern: str) -> bool:
        return any(re.search(pattern, e, re.I) for e in self.exclusions)

    def mentions(self, pattern: str) -> bool:
        """True when the text asks for something, ignoring the parts that exclude it."""
        text = self.text
        for exclusion in self.exclusions:
            text = text.replace(exclusion, " ")
        return bool(re.search(pattern, text, re.I))


_LIST_LEAD = re.compile(
    r"\b(?:include|including|includes|with support for|supporting|support|featuring|features?(?:\s*:)|must have|should have|needs?|comprising|consisting of|handling|provides?|providing|with)\s+(?P<list>[^.;\n]+)", re.I
)  # fmt: skip
_EXCLUDE = re.compile(r"\b(?:without|excluding|except(?: for)?|do(?:es)? not (?:include|need|want|add|use)|don'?t (?:include|need|want|add|use)|leave out|skip|no|not (?:in|with|using)|instead of|rather than|(?<=, )not)\s+(?:any\s+|an?\s+|the\s+)?(?P<what>(?:(?!\bbut\b)[^.;,\n])+)", re.I)
_CONSTRAINT = re.compile(r"(?:^|(?<=[.;\n]))\s*(?P<sentence>[^.;\n]*\b(?:must|shall|should|has to|have to|at least|at most|no more than|within)\b[^.;\n]*)", re.I)
_ARTICLE = re.compile(r"^(?:an?|the|some|its|their|our|my)\s+", re.I)


def split_list(text: str) -> list[str]:
    """Split "A, B and C" into items, keeping names such as "research and development" that contain no comma list intact."""
    text = re.sub(r"\s+", " ", text.strip().rstrip("."))
    # Details in brackets belong to their item: "vessels (name, tonnage)" is one entry.
    details: list[str] = []
    text = re.sub(r"\([^)]*\)", lambda m: details.append(m.group(0)) or f"\x00{len(details) - 1}\x00", text)
    parts = [p for p in re.split(r"\s*,\s*(?:and\s+|or\s+)?", text) if p]
    result: list[str] = []
    for index, part in enumerate(parts):
        # In a comma list, "and" separates items only in the last one.
        if index == len(parts) - 1:
            result += [p for p in re.split(r"\s+(?:and|as well as|plus)\s+", part) if p]
        else:
            result.append(re.sub(r"^(?:and|or)\s+", "", part))
    restored = (re.sub(r"\x00(\d+)\x00", lambda m: details[int(m.group(1))], p) for p in result)
    return [_ARTICLE.sub("", p).strip() for p in restored if p.strip()]


def _roles(text: str, mentions: list[tuple[int, int, str]]) -> tuple[dict[str, str], dict[str, str]]:
    roles: dict[str, str] = {}
    phrases: dict[str, str] = {}

    def assign(language: str, phrase: str) -> None:
        cleaned = _ARTICLE.sub("", phrase.strip(" ,.;")).strip()
        if not cleaned:
            return
        phrases.setdefault(language, cleaned)
        for role, pattern in lexicon.ROLES:
            if re.search(pattern, cleaned, re.I):
                roles.setdefault(role, language)
                return

    for index, (start, end, language) in enumerate(mentions):
        limit = mentions[index + 1][0] if index + 1 < len(mentions) else len(text)
        tail = text[end:limit]
        stop = re.search(r"[.;\n]", tail)
        tail = tail[: stop.start()] if stop else tail
        # "Rust for high-performance data processing"
        m = re.match(r"\s*(?:\w+\s+){0,2}?(?:for|as)\s+(?P<what>.+?)(?:\s+and\s*$|,\s*(?:and\s*)?$|$)", tail, re.I | re.S)
        if m:
            assign(language, m.group("what"))
            continue
        # "Rust backend", "R statistical analysis module"
        m = re.match(r"\s+(?P<what>[\w-]+(?:\s+[\w-]+){0,3})", tail)
        if m and any(re.search(p, m.group("what"), re.I) for _, p in lexicon.ROLES):
            assign(language, m.group("what"))
            continue
        # "the backend in Rust", "make the backend Rust"
        m = re.search(r"(?:the|an?|this|our|my)\s+(?P<what>[\w-]+(?:\s+[\w-]+){0,2}?)\s+(?:(?:written |implemented |developed )?in(?:to)?|to|using|with)?\s*$", text[:start], re.I)
        if m:
            assign(language, m.group("what"))
    return roles, phrases


def classify(text: str, *, has_project: bool) -> tuple[Intent, float, list[str]]:
    scores: dict[str, float] = {}
    cues: list[str] = []
    stripped = text.strip()
    first_sentence = re.split(r"(?<=[.!?])\s", stripped, maxsplit=1)[0]
    for intent, weight, pattern in lexicon.CUES:
        # The first sentence states the goal; cues further on describe it and count for half.
        m = re.search(pattern, first_sentence, re.I)
        factor = 1.0
        if not m and intent not in {"create_project", "explain", "add_feature"}:
            m, factor = re.search(pattern, stripped, re.I), 0.5
        if m:
            scores[intent] = scores.get(intent, 0.0) + weight * factor
            cues.append(f"{intent}: “{re.sub(r'\\s+', ' ', m.group(0)).strip()[:80]}”")
    creating = scores.get("create_project", 0.0)
    if creating:
        head = re.match(rf"^(?:please\s+|can you\s+)?{lexicon.MAKE}\s+(?:an?|the|some)?\s*(?P<np>[^,.;]*?)(?:\s+(?:for|to|that|which|with|in|using|from|as|of)\b|[,.;]|$)", first_sentence, re.I)
        phrase = head.group("np") if head else ""
        is_part = bool(re.search(rf"\b{lexicon.PART}$", phrase.strip(), re.I)) and not re.search(rf"\b{lexicon.PRODUCT}$", phrase.strip(), re.I)
        if has_project and is_part:
            scores["add_feature"] = scores.get("add_feature", 0.0) + creating + 0.5
            scores["create_project"] = 0.0
            cues.append(f"add_feature: “{phrase.strip()}” is part of the open project")
        elif not has_project or not is_part:
            scores["create_project"] = creating + (1.5 if not has_project else 0.5)
    elif has_project and re.match(rf"^(?:please\s+)?{lexicon.MAKE}\b", stripped, re.I) and not scores.get("refactor") and not scores.get("optimise"):
        scores["add_feature"] = scores.get("add_feature", 0.0) + 2.0
    elif not has_project and re.match(rf"^(?:please\s+)?{lexicon.MAKE}\b", stripped, re.I) and max(scores.values(), default=0) < 2.5:
        scores["create_project"] = 2.0
    if not has_project:
        # Without a project there is nothing to extend.
        scores["add_feature"] = scores.get("add_feature", 0.0) * 0.4
    ranked = sorted(((v, k) for k, v in scores.items() if v > 0), reverse=True)
    if not ranked:
        return Intent.UNKNOWN, 0.0, []
    best, name = ranked[0]
    runner_up = ranked[1][0] if len(ranked) > 1 else 0.0
    confidence = round(min(1.0, best / 4.0) * (0.5 + 0.5 * (best - runner_up) / best), 2)
    return Intent(name), confidence, [c for c in cues if c.startswith(name)] or cues


def parse(text: str, *, has_project: bool = False) -> Parsed:
    text = re.sub(r"[ \t]+", " ", text.strip().strip("\"“”")).strip()
    parsed = Parsed(text=text)
    if not text:
        return parsed
    parsed.intent, parsed.confidence, parsed.cues = classify(text, has_project=has_project)

    parsed.exclusions = [m.group(0).strip() for m in _EXCLUDE.finditer(text) if not re.match(r"no (?:more|less) than", m.group(0), re.I)]
    excluded_spans = [(m.start(), m.end()) for m in _EXCLUDE.finditer(text)]
    mentions = [m for m in lexicon.find_languages(text) if not any(s <= m[0] < e for s, e in excluded_spans)]
    parsed.languages = list(dict.fromkeys(language for _, _, language in mentions))
    parsed.roles, parsed.role_phrases = _roles(text, mentions)

    for name, pattern in lexicon.APPLICATION_TYPES:
        if parsed.mentions(pattern):
            parsed.application_type = name
            break
    parsed.databases = [name for name, pattern in lexicon.DATABASES.items() if parsed.mentions(pattern)]
    # "Polish retailers" describes customers; "support Polish" asks for a language.
    parsed.locales = [
        code for word, code in lexicon.LOCALES.items()
        if re.search(rf"\b{word}\b(?!\s+(?:\w+\s+)?(?:retailers?|markets?|compan(?:y|ies)|banks?|users|customers|shops?|railways?|governments?))", text, re.I)
    ]  # fmt: skip

    parsed.subject = _subject(text)
    seen: set[str] = set()
    for match in _LIST_LEAD.finditer(text):
        if any(s <= match.start() < e for s, e in excluded_spans):
            continue
        for item in split_list(match.group("list")):
            words = item.lower()
            is_language = any(re.fullmatch(rf"(?:{p})", item, re.I) for p in lexicon.STRONG_LANGUAGES) or item in lexicon.WEAK_LANGUAGES
            if is_language or words in lexicon.LOCALES or words in seen or not re.search(r"[a-z]", words):
                continue
            seen.add(words)
            parsed.items.append(item)
    parsed.constraints = [m.group("sentence").strip() for m in _CONSTRAINT.finditer(text) if not re.match(r"\s*(?:include|including)", m.group("sentence"), re.I)]
    return parsed


def _subject(text: str) -> str:
    first = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)[0].rstrip(".!?")
    first = re.sub(r"^(?:please|now|also|can you|could you|i (?:want|need|would like)(?: you)?(?: to)?)\s+", "", first, flags=re.I)
    first = re.sub(rf"^(?:{lexicon.MAKE}|add|include|integrate|improve|optimi[sz]e|containeri[sz]e)\s+(?:me\s+)?", "", first, flags=re.I)
    first = _ARTICLE.sub("", first)
    first = re.split(r",|\s+(?:using|with|including|written in)\s+", first, maxsplit=1)[0]
    return re.sub(r"\s+in\s+(?:Python|Rust|C\+\+|C|Kotlin|Go|Java|JavaScript|TypeScript|R|Julia)$", "", first).strip()


def title_from(parsed: Parsed) -> str:
    """Readable project title from the subject: "application for monitoring X" becomes "Monitoring X"."""
    subject = parsed.subject or "Untitled project"
    m = re.match(r"^(?:[\w-]+\s+){0,3}?(?:application|app|system|platform|tool|software|program|package|service)\s+(?:for|to|that)\s+(?P<rest>.+)$", subject, re.I)
    core = m.group("rest") if m else subject
    core = re.sub(r"[^\w\s+#./&-]", "", core)
    words = core.split()[:8]
    return " ".join(w if w.isupper() or any(c.isupper() for c in w[1:]) else (w.capitalize() if i == 0 or len(w) > 3 else w) for i, w in enumerate(words)) or "Untitled project"


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower().replace("+", "p").replace("#", "sharp")).strip("-")
    return slug[:48].rstrip("-") or "project"
