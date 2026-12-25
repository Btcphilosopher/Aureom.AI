"""The rule interpreter: reads instructions without a language model and writes the same typed commands."""

from __future__ import annotations

import re

from genii_energy.model.components import (
    Bus,
    Component,
    DistributionNetwork,
    Storage,
    Substation,
    WindFarm,
)
from genii_energy.nlp import commands as c
from genii_energy.nlp.answers import GROUPS
from genii_energy.nlp.compiler import POINTERS, REFERENCES, Compiler, Session, Unresolved
from genii_energy.nlp.lexicon import Mention, mentions, place_in
from genii_energy.nlp.matching import Match, fill, rank
from genii_energy.nlp.measured import asked
from genii_energy.nlp.quantities import Quantity, quantities
from genii_energy.studies.core import get_study
from genii_energy.units import convert, dimension

CREATE = r"(?:model|build|design|create|construct|develop|make|set ?up|draft|lay out|specify|configure)"
ADD = r"(?:add|include|install|place|attach|insert|put in|site|co-?locate|introduce)"
VERBS = rf"{CREATE}|{ADD}|run|show|calculate|compute|simulate|optimi[sz]e|forecast|compare|connect|remove|delete|increase|reduce|set|change|assume|plan|find|analy[sz]e|estimate|size|link|double|halve|rename|move|check|dispatch"
TEMPLATES = [
    ("network_132kv", r"(?:132 ?kv|sub-?transmission) (?:distribution |electricity |sub-?transmission )?(?:network|system|grid)(?! substation)"),
    ("scotland", r"(?:scotland|scottish)(?: (?:system|network|grid|model))?"),
    ("british_region", r"(?:the )?(?:demonstration|demo|synthetic(?: british)?|reference region|regional)(?: (?:region|system|model|network|energy system))?"),
    ("great_britain", r"(?:great britain|british|national|gb|uk)(?: (?:electricity|power|energy|transmission))*(?: (?:system|network|grid|model))|great britain"),
]
NOT_BUILT = re.compile(r"\b(impact|effect|economics?|cost of|costs?|lcoe|npv|irr|compare|yield|revenue|emissions?|footprint|how (?:much|many|long|does|do|close)|what|payback|energy use|degrad\w+|losses)\b", re.I)
# Studies that describe one asset: building it as well makes sense.
BUILDS = {"renewables.wind_farm", "renewables.solar_farm", "renewables.other", "renewables.hydro", "storage.battery_design", "generation.unit", "hydrogen.operation", "hydrogen.electrolyser", "microgrid.simulate", "microgrid.design", "grid.power_flow", "transmission.connection_impact", "storage.battery_dispatch", "economics.project", "transmission.corridor", "storage.physical", "hydrogen.power", "hydrogen.storage", "carbon.avoided", "industrial.chp"}
NATURAL = {"wind_farm": "renewables.wind_farm", "solar_farm": "renewables.solar_farm", "storage": "storage.battery_design", "electrolyser": "hydrogen.electrolyser", "generator": "generation.unit"}
FIRM = 3.0
OUTAGES = REFERENCES["element"]
"""Below this score a study only counts as a suggestion."""


def clauses(text: str) -> list[str]:
    """Split where a new instruction begins: at a full stop, "then", or "and" before a verb."""
    text = re.sub(r"\s+", " ", text.strip())
    parts = re.split(r"(?<=[a-z0-9%)])[.!;]\s+(?=[A-Za-z])|\?\s+|\n+", text)
    out: list[str] = []
    for p in parts:
        out += re.split(rf",?\s+(?:and )?then\s+|,?\s+and\s+(?=(?:{VERBS})\b)|;\s*|,\s+(?=(?:{VERBS})\s+(?:the|a|an|it|its|our|to)\b)", p, flags=re.I)
    return [x.strip(" ,.") for x in out if x.strip(" ,.?")]


class RuleInterpreter:
    name = "rules"

    def interpret(self, text: str, session: Session) -> list[c.Command]:
        """Commands in the order of the text. Each clause sees the model as the earlier ones leave it."""
        commands: list[c.Command] = []
        self.unused: list[str] = []
        compiler = Compiler(session)
        parts = clauses(text)
        for part in parts:
            new = self.clause(part, compiler, session, commands)
            # A question mark or a polite opening changes nothing about what is asked.
            commands += new
            compiler.run(new)
        return commands

    # --- One clause ---

    def clause(self, raw: str, k: Compiler, session: Session, before: list[c.Command]) -> list[c.Command]:
        text = re.sub(r"^(?:please|could you|can you|now|ok(?:ay)?|also|next|finally|first|i(?:'d| would) like (?:you )?to|i want (?:you )?to|let(?:'s| us)|we (?:want|need) to|help me)[, ]+", "", raw.strip(), flags=re.I)
        text = re.sub(r"^(?:please|also|now)[, ]+", "", text, flags=re.I)
        low = text.lower()
        if session.last_study and re.match(r"(?:now|again|re-?run|what about|what if|same|try|but|repeat)\b", raw.strip(), re.I):
            last = get_study(session.last_study.study)
            new = fill(last, text, quantities(text))
            ranked = rank(text)
            if new.inputs and (not ranked or ranked[0].score < 5.0 or ranked[0].study.id == last.id):
                return [c.RunStudy(study=last.id, inputs={**session.last_study.inputs, **new.inputs}, why="The last study again with changed inputs")]
        for attempt in (self.simple, self.question, self.change, self.connect):
            if (found := attempt(text, low, k, session)) is not None:
                return found
        if (found := self.build(text, low, k)) is not None:
            return found
        return self.study(raw, text, low, k, session)

    def simple(self, text: str, low: str, k: Compiler, session: Session) -> list[c.Command] | None:
        if re.match(r"(?:undo|revert|go back|cancel that|take that back)\b", low):
            return [c.Undo()]
        if re.match(r"(?:help|what can you do|examples?)\b", low):
            return [c.Ask(topic="help")]
        if m := re.match(r"(?:remove|delete|drop|get rid of|take out|scrap|demolish|take away)\s+(.+)", low):
            return [c.Remove(target=m[1])]
        if m := re.match(r"(?:rename|call)\s+(.+?)\s+(?:to|as|:)\s+(.+)", text, re.I):
            return [c.Rename(target=m[1], name=m[2])]
        if m := re.match(r"(?:switch off|turn off|disconnect|de-?energi[sz]e|shut down)\s+(.+)", low) or re.match(r"take\s+(.+?)\s+out of service", low):
            return [c.Switch(target=m[1], on=False)]
        if m := re.match(r"(?:switch on|turn on|re-?energi[sz]e)\s+(.+)", low) or re.match(r"(?:put|bring|return)\s+(.+?)\s+back(?: (?:in|into|to) service)?$", low):
            return [c.Switch(target=m[1], on=True)]
        if m := re.match(r"(?:move|relocate|shift)\s+(.+?)\s+to\s+(.+)", low):
            return [c.Move(target=m[1], to=m[2])]
        if k.system.components and re.match(r"(?:assess|review|check|analy[sz]e|study|evaluate)\s+(?:the |this |our |my )?(?:whole |entire |full |complete )?(?:system|model|network|design|project)(?: as a whole| completely| fully)?$", low):
            return [c.RunStudy(study="assessment", inputs={}, why="A joint study of the whole model")]
        # Opening a reference system.
        opening = re.match(rf"(?:open|load|use|start with|switch to|show(?: me)?|{CREATE}|simulate|analy[sz]e)\s+(?:the |a |an )?(.+)", low)
        if opening:
            rest = opening[1]
            has_size = any(q.unit and dimension(q.unit) in ("power", "energy") for q in quantities(rest))
            for key, pattern in TEMPLATES:
                m = re.match(rf"(?:model of |map of )?(?:the |a )?(?:{pattern})(.*)$", rest)
                if m and not has_size and len(m[m.lastindex or 0].split()) <= 3 and "micro" not in rest:
                    out: list[c.Command] = [c.NewModel(template=key)]
                    if re.match(r"simulate|analy", low):
                        out.append(c.RunStudy(study="grid.power_flow", why="A simulation of a network starts with a power flow"))
                    return out
        if re.match(rf"(?:{CREATE}|start|open)\s+(?:a |an )?(?:new |empty |blank )+(?:model|system|project)\b", low):
            m = re.search(r"(?:called|named)\s+(.+)$", text, re.I)
            return [c.NewModel(name=m[1].strip("'\" ") if m else "")]
        return None

    def question(self, text: str, low: str, k: Compiler, session: Session) -> list[c.Command] | None:
        if asked(low):
            return [c.Ask(topic="measured", target=text)]
        if re.match(r"(?:please |now )?(?:(?:buy|sell|trade)\b.*(?:\d\s?[mgk]wh?\b|\b(?:power|electricity|energy|gas|hydrogen|certificates|allowances|futures|forwards?)\b)|(?:place|submit|send|enter|execute|make)\s+(?:a |an |the |this |my |our |\d+ )*(?:\w+ ){0,3}(?:order|bid|offer|trade)s?\b)", low) and not re.search(r"\b(?:if|simulate|model|optimi[sz]e|value|backtest)\b", low):
            return [c.Ask(topic="trade")]
        if re.search(r"\b(?:what (?:did|have) you assume|which assumptions|(?:list|show) (?:the |all )?assumptions|what is assumed)", low):
            return [c.Ask(topic="assumptions")]
        if re.search(r"(?:which|what|list|show) (?:the )?(?:studies|analyses|calculations) (?:can|do|are)|list (?:the )?studies", low):
            return [c.Ask(topic="studies")]
        if re.search(r"(?:explain|summari[sz]e|what (?:does|do)) (?:that|this|the|these|those) (?:last )?results?|what does (?:that|this) mean|why (?:did|does|is) (?:it|that) (?:fail|not)", low):
            return [c.Ask(topic="result")]
        if re.match(r"(?:describe|summari[sz]e|give me an overview of|what(?:'s| is) in|show me|show)\s+(?:the |this |our |my )?(?:open |current |active )?(?:model|system)$", low):
            return [c.Ask(topic="summary")]
        if re.search(r"(?:total|installed) (?:generation |generating )?capacity|capacity (?:mix|of (?:the|this|our) (?:model|system))|how much capacity", low) and not re.search(r"hosting|transfer|required|needed", low):
            return [c.Ask(topic="capacity")]
        m = re.match(r"(?:list|which|how many|name)\s+(?:all |the |of the )*(.+?)(?:\s+(?:are|do|does|is|in|on)\b.*)?$", low)
        if m and (mentions(m[1]) or m[1] in GROUPS) and k.system.components and not re.search(r"\bconnect|capacity|technolog|cheap|best|load(?:ed|ing)|exceed|limit|\blos[et]|outage|fail|trip|high|low|weak|worst|critical|congest", low):
            return [c.Ask(topic="list", target=m[1])]
        m = re.match(r"(?:what is|what's|what are|how (?:big|large|long|high) is) (?:the )?(?:(?:power|energy|rated|installed|nominal)? ?(?:capacity|size|power|energy|rating|voltage|length|duration|efficiency|location|status|settings|parameters) of )?(?:the|our|my|this) (.+?)$", low)
        if m and k.system.components and mentions(m[1]) and re.search(r" of |^how ", low):
            return [c.Ask(topic="component", target=m[1].strip("?"))]
        m = re.match(r"(?:what is|what's|tell me about|describe|inspect|show(?: me)?)\s+(?:the )?(.+?)$", low)
        if m and k.system.components:
            wanted = m[1].strip("?")
            for x in k.system.components.values():
                if wanted in (x.name.lower(), x.id):
                    return [c.Ask(topic="component", target=x.id)]
            if mentions(wanted) and re.match(r"(?:tell me about|describe|inspect)", low):
                return [c.Ask(topic="component", target=wanted)]
        return None

    # --- Changes ---

    def change(self, text: str, low: str, k: Compiler, session: Session) -> list[c.Command] | None:
        if not k.system.components:
            return None
        found = quantities(text)
        for q in found:  # "to -50 MW" is a negative value, "10-50 MW" and a list are not.
            if q.value > 0 and re.search(r"\b(?:to|by|at|of|is|=)\s+(?:[-−]\s?|minus |negative )$", text[: q.start], re.I):
                q.value = -q.value
                q.start -= len(re.search(r"(?:[-−]\s?|minus |negative )$", text[: q.start], re.I)[0])  # type: ignore[index]
        if m := re.match(r"(double|halve|triple|quadruple)\s+(.+)", low):
            target, field = self._split(m[2])
            return [c.Change(target=target, field=field, mode="times", amount=c.Amount(value={"double": 2, "halve": 0.5, "triple": 3, "quadruple": 4}[m[1]]))]
        m = re.match(rf"(?:{ADD}|give it)\s+(?:another|an extra|an additional|\d[\d.,]*\s?\w+ more|extra)\b(.*?)\b(?:to|of)\s+(.+)", low)
        if m and found and found[0].unit:
            return [c.Change(target=re.sub(r"\b(?:capacity|power|energy|more)\b", "", m[2]).strip() or "it", mode="by", amount=self._amount(found[0]))]
        verb = re.match(r"(increase|raise|grow|extend|expand|upgrade|upsize|boost|enlarge|reduce|decrease|lower|cut|shrink|shorten|downsize|set|change|make|adjust|update|put|resize|modify)\s+(.+)", low)
        if verb and found:
            q = found[-1]
            body = text[verb.start(2) : q.start]
            down = verb[1] in ("reduce", "decrease", "lower", "cut", "shrink", "shorten", "downsize")
            joint = re.search(r"\s+(to|by|at|as|=|is)\s*(?:about |around |roughly )?$", body, re.I)
            if not joint and verb[1] in ("make",) and re.search(r"\blong|high|deep|large\b", text[q.end :], re.I):
                joint = re.search(r"()$", body)
            if joint is None and verb[1] in ("set", "make", "change", "resize"):
                joint = re.search(r"()\s*(?:a |an )?$", body)
            if joint is not None:
                target, field = self._split(body[: joint.start()].strip().lower())
                if target == "it" and field and session.last_study and re.search(r"price|growth|discount|demand level|reserve|wind output|horizon|period", field):
                    return None  # An input of a study, not a value of the model
                if self._known(target, k) or field:
                    mode = "by" if (joint[1] or "").lower() == "by" else "set"
                    a = self._amount(q)
                    if mode == "by" and down:
                        a.value = -a.value
                    if not q.unit and mode == "set" and field is None:
                        return None
                    return [c.Change(target=target, field=field, mode=mode, amount=a)]  # type: ignore[arg-type]
        m = re.match(r"(?:set|change|make|switch)\s+(.+?)\s+(?:to|as)\s+(.+)$", low)
        if m and not found:
            target, field = self._split(m[1])
            if field and self._known(target, k):
                return [c.Change(target=target, field=field, text=m[2].strip().replace(" ", "_"))]
        m = re.match(r"(?:assume|suppose|use|take|let|with|give it|say|consider)\s+(.+)", low)
        if m and found and not self._study_like(text):
            q = found[0]
            rest = (text[: q.start] + " " + text[q.end :]).lower()
            rest = re.sub(r"^\s*(?:assume|suppose|use|take|let|with|give it|say|consider)\b", "", rest)
            words = re.sub(r"\b(?:of|is|a|an|the|that|for|to|be|has|have|with|at|per|and)\b", " ", rest)
            if q.unit and dimension(q.unit) == "time" and re.search(r"storage|batter|duration|discharg|energy", rest):
                return [c.Change(target="the battery" if self._has(k, Storage) else "it", field=None, amount=self._amount(q))]
            about = [m for m in mentions(rest) if m.asset.key not in ("grid", "load") or "grid connection" in rest]
            target = about[0].text if about and self._known(about[0].text, k) else "it"
            field = re.sub(r"\s+", " ", words.replace(about[0].text.lower(), " ") if about and target != "it" else words).strip()
            field = re.sub(r"\b(?:rating|capacity|size|power|turbines?)\b", "", field).strip() or None
            if len(found) == 1 and (q.unit or field) and not re.search(r"\b(?:price|demand level|discount|inflation|growth)\b", rest):
                return [c.Change(target=target, field=field, amount=self._amount(q))]
        m = re.match(r"(?:the |its |it'?s? )(.*?)\s*(?:is|are|has|should be|must be|will be)\s+(?:about |around |roughly )?(?=[\d£a-z])", low)
        if m and found and text[: found[0].start].lower().strip().endswith(("is", "are", "has", "be", "about", "around", "roughly")) and not low.startswith(("what", "how", "which")):
            tail = text[found[0].end :].lower()
            words = m[1] + (" length" if re.search(r"\blong|away\b", tail) else "")
            target, field = self._split(words)
            unit = found[0].unit
            if unit and dimension(unit) == "length" and re.search(r"connection|site|substation|away|line|cable", low):
                return self._length(k, convert(found[0].value, unit, "km"))
            if self._known(target, k):
                return [c.Change(target=target, field=field, amount=self._amount(found[0]))]
        return None

    def _length(self, k: Compiler, km: float) -> list[c.Command]:
        lines = [x for x in k.system.components.values() if x.kind == "line"]
        recent = [i for i in reversed(k.focus) if any(x.id == i for x in lines)]
        if recent or len(lines) == 1:
            return [c.Change(target=recent[0] if recent else lines[0].id, field="length_km", amount=c.Amount(value=km, unit="km"))]
        # The site stood next to the substation: put a line between them.
        trafos = [x for x in k.system.components.values() if x.kind == "transformer" and x.id in k.focus] or [x for x in k.system.components.values() if x.kind == "transformer"]
        if trafos:
            t = trafos[-1]
            hv = k.system.get(t.bus_hv, Bus)  # type: ignore[attr-defined]
            near = c.Add(asset="bus", voltage_kv=hv.v_nom_kv, name=f"Site {hv.v_nom_kv:g} kV")
            line = c.Add(asset="line", amounts=[c.Amount(value=km, unit="km"), c.Amount(value=round(k.total_mw(), 1), unit="MW")], values={"from": f"Site {hv.v_nom_kv:g} kV", "to": hv.id})
            return [near, line, c.Change(target=t.id, field="bus_hv", text=self._id_of(k, f"Site {hv.v_nom_kv:g} kV"))]
        return [c.Unclear(text=f"{km:g} km", question="There is no line whose length could change. Connect the site first.")]

    @staticmethod
    def _id_of(k: Compiler, name: str) -> str:
        from genii_energy.model.components import slug

        return k.system.free_id(slug(name))

    def _split(self, words: str) -> tuple[str, str | None]:
        """Separate "the length of line 3" or "the battery's power" into target and field."""
        words = re.sub(r"\s+", " ", words.strip().strip("'\""))
        words = re.sub(r"^(?:the )?(?:size|capacity|rating|output|power) of (?=the |our |it)", "", words)
        if m := re.match(r"(?:the |its )?(.+?) (?:of|at|for) (?:the |our )?(.+)$", words):
            if not mentions(m[1]) or re.search(r"length|limit|price|level|speed|tilt|rating|diameter|factor|efficiency|voltage", m[1]):
                return m[2], m[1]
        if m := re.match(r"(.+?)(?:'s|s') (.+)$", words):
            return re.sub(r"^(?:the|our) ", "", m[1]), m[2]
        if m := re.match(r"its (.+)$", words):
            return "it", m[1]
        found = mentions(words)
        if found and found[0].end < len(words) and words[found[0].end :].strip() and found[0].start <= 12:
            rest = words[found[0].end :].strip()
            if re.match(r"(?:capacity|size|power|rating|output)$", rest):
                return words[: found[0].end], None
            return words[: found[0].end], rest
        if not found and words not in POINTERS and re.search(r"length|limit|price|level|speed|tilt|rating|diameter|efficiency|spacing", words):
            return "it", words
        return words or "it", None

    @staticmethod
    def _known(target: str, k: Compiler) -> bool:
        try:
            k.resolve(target)
        except Unresolved as e:
            return "fit" in str(e)
        return True

    @staticmethod
    def _has(k: Compiler, *kinds: type[Component]) -> bool:
        return any(True for _ in k.system.of(*kinds))

    @staticmethod
    def _amount(q: Quantity) -> c.Amount:
        q.used = True
        return c.Amount(value=q.value, unit=q.unit)

    @staticmethod
    def _study_like(text: str) -> bool:
        r = rank(text)
        return bool(r) and r[0].score > 4.5

    # --- Connections ---

    def connect(self, text: str, low: str, k: Compiler, session: Session) -> list[c.Command] | None:
        m = re.match(r"(?:connect|link|join|tie|hook up)\s+(it|this|that|them|the .+?|our .+?|[a-z0-9][\w -]*?)\s+(?:up )?(?:to|with|into)\s+(.+)", low)
        if not m or not k.system.components or re.match(r"(?:a|an|another|new|\d)\b", m[1]):
            return None
        return [self._connect(m[1], m[2], k)]

    def _connect(self, what: str, rest: str, k: Compiler) -> c.Connect:
        found = quantities(rest)
        kv = next((convert(q.value, q.unit, "kV") for q in found if q.unit and dimension(q.unit) == "voltage"), None)
        km = next((convert(q.value, q.unit, "km") for q in found if q.unit and dimension(q.unit) == "length"), None)
        to = re.split(r"\s+(?:with|using|via|by|through|over|at a distance|which is|that is|,)\s+", rest)[0]
        named = self._named(to, k)
        about = mentions(to)
        new = bool(re.match(r"(?:a|an|the nearest|a new|some)\b", to.strip())) and any(x.asset.kind in ("substation", "bus") for x in about) and not named
        grid = any(x.asset.key == "grid" for x in about)
        n = re.search(r"\b(two|three|2|3|double|second)[- ]circuits?", rest)
        return c.Connect(
            what=what, to="the grid" if grid else named or (None if new else to), voltage_kv=kv, length_km=km, cable=True if re.search(r"cable|underground|subsea", rest) else None,
            circuits={"two": 2, "2": 2, "double": 2, "three": 3, "3": 3}.get(n[1]) if n else None, new_substation=new,
        )  # fmt: skip

    def _named(self, text: str, k: Compiler, places: bool = False) -> str | None:
        """An existing busbar, substation or component that the text names. With `places`, a name that is only a common noun does not count."""
        t = text.lower()
        best: tuple[int, str] | None = None
        for x in k.system.components.values():
            if places and not isinstance(x, Substation | Bus) and _common(x.name):
                continue
            keys = [x.name.lower()]
            if isinstance(x, Substation):
                keys.append(re.sub(r"\s*(?:sub-?station|400 kv|275 kv|132 kv)$", "", x.name.lower()))
            for key in keys:
                if len(key) >= 3 and re.search(rf"\b{re.escape(key)}\b", t) and (best is None or len(key) > best[0]):
                    best = (len(key), x.id)
        return best[1] if best else None

    # --- Building ---

    def build(self, text: str, low: str, k: Compiler) -> list[c.Command] | None:
        creating = re.match(rf"{CREATE}\b", low)
        adding = re.match(rf"(?:{ADD}|connect (?:a|an|another|new|\d)|put (?:a|an|another|\d)|there (?:is|are|will be))\b", low)
        if not creating and not adding:
            return None
        found = quantities(text)
        about = mentions(text)
        micro = re.search(r"micro-?grids?", low)
        ranked = rank(text)
        top = ranked[0] if ranked else None
        if creating:
            sized = any(q.unit and dimension(q.unit) in ("power", "energy") for q in found)
            grid = any(m.asset.key == "grid" for m in about)
            assets = [m for m in about if m.asset.kind not in ("external_grid", "substation", "bus", "line")]
            if NOT_BUILT.search(low) or not (assets or micro) or not (sized or grid) or (top and top.score >= FIRM and top.study.id not in BUILDS):
                return None
        if adding and not about:
            return None
        out: list[c.Command] = []
        named = self._named(text, k, places=True)
        inside = named or re.search(r"\b(?:to|in|into|on|at|within) (?:the|this|our|my) (?:model|system|network|site|grid|region)\b", low)
        if creating and not (inside and k.system.components):
            out.append(c.NewModel(name=self._title(text)))
            named = None
        if micro:
            return out + self._microgrid(text, low, found, about, micro.start())
        groups, loose = self._share(text, found, about)
        kv = next((convert(q.value, q.unit, "kV") for q in loose if dimension(q.unit) == "voltage"), None)
        km = next((convert(q.value, q.unit, "km") for q in loose if dimension(q.unit) == "length"), None)
        place = place_in(text)
        to_grid = next((m for m in about if m.asset.key == "grid"), None)
        joined = re.search(r"\b(?:connect(?:ed|ing|s)?|link(?:ed|ing)?|attached|tied|feeding|exporting)\s+(?:in)?to\b", low)
        station = next((m for m in about if m.asset.kind in ("substation", "bus") and joined and m.start > joined.start()), None)
        if station:
            kv = next((convert(q.value, q.unit, "kV") for q in groups.get(station.start, []) if dimension(q.unit) == "voltage"), kv)
        at = named
        if not at and (m := re.search(r"\b(?:next to|beside|alongside|with|at the same (?:site|busbar) as|behind) (the [\w -]+)", low)) and adding and k.system.components and self._known(m[1], k):
            at = m[1]
        for m in about:
            if m is to_grid or m is station or (named and m.asset.kind in ("substation", "bus")):
                continue
            mine = groups.get(m.start, [])
            if m.asset.kind == "line" and joined and m.start > joined.start():
                km = next((convert(q.value, q.unit, "km") for q in mine if q.unit and dimension(q.unit) == "length"), km)
                kv = next((convert(q.value, q.unit, "kV") for q in mine if q.unit and dimension(q.unit) == "voltage"), kv)
                continue
            values: dict = {}
            if m.asset.kind in ("line", "transformer"):
                ends = self._ends(text, k)
                if len(ends) == 2:
                    values = {"from": ends[0], "to": ends[1]}
                if re.search(r"cable|underground|subsea", m.text.lower()):
                    values["construction"] = "cable"
                mine = mine + [q for q in loose if dimension(q.unit) in ("length", "apparent power", "power")]
            volt = next((convert(q.value, q.unit, "kV") for q in mine if q.unit and dimension(q.unit) == "voltage"), None) or (kv if not station and not to_grid else None)
            if m.asset.kind == "wind_farm":
                if s := re.search(r"(\d+(?:\.\d+)?) (?:rotor )?diameters?\b", low):
                    values["spacing_d"] = float(s[1])
                if s := re.search(r"(\d+) (?:\d+ mw )?turbines?\b", low):
                    values["turbines"] = int(s[1])
            if m.asset.kind == "solar_farm" and re.search(r"track", low):
                values["tracking"] = True
            if m.asset.kind == "storage" and re.search(r"grid[- ]forming", low):
                values["grid_forming"] = True
            if m.asset.kind == "wind_farm" and offshore_word(low) and m.asset.key == "onshore_wind":
                m = Mention(_asset("offshore_wind"), m.start, m.end, m.text)
            amounts = [self._amount(q) for q in mine if q.unit and dimension(q.unit) != "voltage"]
            count = self._count(text, m)
            for i in range(count):
                name = self._name(text) if count == 1 and adding else None
                out.append(c.Add(asset=m.asset.key, amounts=amounts, at=at, voltage_kv=volt, place=place[0] if place else None, values=dict(values), name=name if i == 0 else None))
        if not any(isinstance(x, c.Add) for x in out):
            return None
        for q in loose:
            if dimension(q.unit) in ("voltage", "length"):
                q.used = True
        if to_grid or station:
            tail = text[(to_grid or station).start :]  # type: ignore[union-attr]
            out.append(c.Connect(what="it", to="the grid" if to_grid else None, voltage_kv=kv, length_km=km, new_substation=bool(station), cable=True if re.search(r"cable|subsea|underground", tail, re.I) else None))
        if creating:
            out += self._natural(text, found, out, top)
        return out

    def _natural(self, text: str, found: list[Quantity], built: list[c.Command], top: Match | None) -> list[c.Command]:
        """The study that describes what was just built."""
        first = next((x for x in built if isinstance(x, c.Add)), None)
        if first is None:
            return []
        kind = _asset(first.asset).kind
        id_ = top.study.id if top and top.score >= FIRM and top.study.id in BUILDS and top.study.id != "grid.power_flow" and not top.study.needs_model else NATURAL.get(kind)
        if id_ is None:
            return []
        for q in found:
            q.used = False
        study = get_study(id_)
        filled = fill(study, text, found)
        inputs = filled.inputs
        if id_ in ("renewables.wind_farm", "renewables.solar_farm"):
            inputs = {"farm": "the wind farm" if kind == "wind_farm" else "the solar farm"}
        elif id_ == "storage.battery_design" and _asset(first.asset).technology:
            inputs["technology"] = _asset(first.asset).technology
        for q in found:
            q.used = True
        return [c.RunStudy(study=id_, inputs=inputs, why=f"{study.title} describes what was built")]

    def _microgrid(self, text: str, low: str, found: list[Quantity], about: list[Mention], at: int) -> list[c.Command]:
        """A site behind one connection: the size before the word "microgrid" is its demand."""
        groups, _ = self._share(text, [q for q in found if q.start > at], [m for m in about if m.asset.kind != "external_grid"])
        study = fill(get_study("microgrid.simulate"), text, found)
        demand = study.inputs.get("load_mw", 20.0)
        sector = study.inputs.get("sector", "industrial")
        key = {"industrial": "industrial_load", "commercial": "commercial_load", "residential": "town", "data_centre": "data_centre"}.get(sector, "load")
        out: list[c.Command] = [c.Add(asset=key, amounts=[c.Amount(value=demand, unit="MW")], name="Site demand")]
        for m in about:
            if m.asset.kind in ("external_grid", "load", "substation", "bus", "line"):
                continue
            values = {"grid_forming": True} if m.asset.kind == "storage" else {}
            amounts = [c.Amount(value=q.value, unit=q.unit) for q in groups.get(m.start, []) if q.unit and dimension(q.unit) in ("power", "energy", "time")]
            out.append(c.Add(asset=m.asset.key, amounts=amounts, at="Site demand", values=values))
        if any(m.asset.kind == "external_grid" for m in about) or re.search(r"grid[- ]connected|grid connection", low):
            out.append(c.Connect(what="Site demand", to="the grid"))
        run = "microgrid.design" if re.search(r"optimi|cheapest|best|size\b", low) else "microgrid.simulate"
        for q in found:
            q.used = True
        out.append(c.RunStudy(study=run, inputs=study.inputs if run == "microgrid.simulate" else fill(get_study(run), text, quantities(text)).inputs, why="Operation of the microgrid with and without the grid"))
        return out

    def _share(self, text: str, found: list[Quantity], about: list[Mention]) -> tuple[dict[int, list[Quantity]], list[Quantity]]:
        """Which size belongs to which noun: the noun that follows, else the noun before."""
        groups: dict[int, list[Quantity]] = {}
        loose: list[Quantity] = []
        for q in found:
            if not q.unit:
                continue
            after = next((m for m in about if m.start >= q.end), None)
            gap = text[q.end : after.start] if after else ""
            for other in found:
                if other is not q and q.end <= other.start and after and other.end <= after.start:
                    gap = gap.replace(other.text, "")
            tight = after is not None and not re.search(r"\b(?:and|with|connected|at|for|of|to|from|on|in|via|plus|over|using|near)\b", gap, re.I) and "(" not in gap and gap.count(",") <= 1 and len(gap) <= 40
            joined = tight or (after is not None and re.fullmatch(r"\s*(?:/|,|and|x)?\s*", gap.replace(" ", " ")) is not None)
            before = next((m for m in reversed(about) if m.end <= q.start), None)
            kind = dimension(q.unit)
            if joined and after:
                groups.setdefault(after.start, []).append(q)
            elif kind in ("voltage", "length") and not (before and before.asset.kind in ("substation", "bus", "line", "hydrogen_pipeline")):
                loose.append(q)
            elif before:
                groups.setdefault(before.start, []).append(q)
            elif after and kind not in ("voltage", "length"):
                groups.setdefault(after.start, []).append(q)
            else:
                loose.append(q)
        return groups, loose

    @staticmethod
    def _count(text: str, m: Mention) -> int:
        n = re.search(r"\b(two|three|four|five|2|3|4|5)\s+(?:\d[\d.,]*\s?(?:mw|kw|gw)\s+)?(?:\w+\s)?$", text[: m.start], re.I)
        plural = m.text.lower().rstrip(")").endswith("s")
        return {"two": 2, "three": 3, "four": 4, "five": 5}.get(n[1].lower()) or int(n[1]) if n and plural else 1  # type: ignore[return-value]

    @staticmethod
    def _name(text: str) -> str | None:
        m = re.search(r"\b(?:called|named)\s+[\"']?([^\"',.]+)", text, re.I)
        return m[1].strip() if m else None

    @staticmethod
    def _title(text: str) -> str:
        t = re.sub(rf"^(?:{CREATE})\s+(?:a |an |the )?", "", text, flags=re.I)
        t = re.split(r"\s+(?:connected|with|using|for|that|which|near|at|in|of|and)\b", t)[0].strip(" .,")
        return (t[:1].upper() + t[1:])[:80] or "New model"

    def _ends(self, text: str, k: Compiler) -> list[str]:
        m = re.search(r"\b(?:from|between)\s+(.+?)\s+(?:to|and)\s+(.+?)(?:\s+(?:of|with|using|at|via|over|that)\b|$|,)", text, re.I)
        return [self._named(p, k) or p for p in (m[1], m[2])] if m else []

    # --- Studies ---

    def study(self, raw: str, text: str, low: str, k: Compiler, session: Session) -> list[c.Command]:
        if (about := self._about_it(low, k)) is not None:
            return about
        ranked = rank(text)
        top = ranked[0] if ranked else None
        if (top is None or top.score < FIRM or top.study.id in ("grid.power_flow", "grid.contingency") or (top.study.id == "balance.frequency_response" and "frequenc" not in low)) and (out := self._one_outage(low, k)) is not None:
            return out
        found = quantities(text)
        again = re.match(r"(?:now|again|re-?run|repeat|same|what about|what if|and|with|try|but|do (?:it|that) again|run (?:it|that) again)\b", raw.lower().strip())
        if session.last_study and (again or top is None or top.score < FIRM):
            last = get_study(session.last_study.study)
            new = fill(last, text, quantities(text))
            if new.inputs and ((again and (top is None or top.score < 5.5 or top.study.id == last.id)) or top is None or top.score < FIRM):
                return [c.RunStudy(study=last.id, inputs={**session.last_study.inputs, **new.inputs}, why="The last study again with changed inputs")]
            if again and re.search(r"again|repeat|re-?run", low) and not new.inputs and (top is None or top.score < FIRM):
                return [c.RunStudy(study=last.id, inputs=session.last_study.inputs, why="The last study again")]
        if top is None or top.score < FIRM:
            near = [m.study for m in ranked[:3] if m.score > 1.8]
            hint = " Did you mean: " + "; ".join(f"“{s.examples[0]}”" for s in near if s.examples) + "?" if near else " Try “What can you do?” for examples."
            return [c.Unclear(text=raw, question=f"I could not match “{raw}” to a change of the model or to a study.{hint}")]
        filled = fill(top.study, text, found)
        inputs = self._context(top.study.id, filled.inputs, text, low, k)
        self.unused += [q.text.strip() for q in found if q.unit and not q.used]
        run = c.RunStudy(study=top.study.id, inputs=inputs, why=f"“{top.span}” asks for it" if top.span else "The words fit this study best")
        return [*self._modelled(run, low, k), run]

    @staticmethod
    def _modelled(run: c.RunStudy, low: str, k: Compiler) -> list[c.Command]:
        """"Model" and "design" also leave a model behind that can be changed, where the study describes a whole system."""
        if k.system.components or not re.match(rf"(?:{CREATE}|design|build)\b", low):
            return []
        if run.study == "system.integrated":
            region = get_study(run.study).input.model_validate(run.inputs).region  # type: ignore[attr-defined]
            return [c.NewModel(template=region)] if region in ("scotland", "great_britain") else []
        if run.study == "hydrogen.operation":
            p = get_study(run.study).input.model_validate(run.inputs)
            wind = p.wind_mw if p.wind_mw is not None else 1.6 * p.p_max_mw  # type: ignore[attr-defined]
            electrolyser = {"pem": "electrolyser_pem", "alkaline": "electrolyser_alkaline", "soec": "electrolyser_soec"}.get(p.technology, "electrolyser")  # type: ignore[attr-defined]
            farm = [c.Add(asset="offshore_wind" if p.offshore else "onshore_wind", amounts=[c.Amount(value=round(wind, 3), unit="MW")])] if wind and p.supply != "grid" else []  # type: ignore[attr-defined]
            return [*farm, c.Add(asset=electrolyser, amounts=[c.Amount(value=p.p_max_mw, unit="MW")])]  # type: ignore[attr-defined]
        return []

    @staticmethod
    def _one_outage(low: str, k: Compiler) -> list[c.Command] | None:
        """"What happens if we lose the Northmoor to Midvale line?" means the outage of that component."""
        m = re.search(r"\b(?:lose|losing|loses|loss of|outage of|trip of|without)\s+(?:one |a )?(?:circuit |unit )?(?:of )?(?:the |our )?(.+)$", low) or re.search(r"\b(?:if|when)\s+(?:the |our )?(.+?)\s+(?:trips|fails|is lost|goes out|is out|is switched out|is out of service)\b", low)
        if m is None or not k.system.components:
            return None
        name = re.sub(r"(?:\s+(?:trips|fails))?[\s?.!]*$", "", m[1])
        if re.match(r"(?:any|each|every|single|largest|biggest)\b", name) or (quantities(name) and not mentions(name)):
            return None
        named = [x for x in mentions(name) if x.asset.kind in OUTAGES]
        known = next((x for x in k.system.components.values() if x.kind in OUTAGES and x.name.lower() == name), None)
        if known is None and (not named or (named[-1].asset.kind in ("line", "transformer") and not name[: named[-1].start].strip())):
            return None
        what = known.id if known else name
        kind = known.kind if known else named[-1].asset.kind
        out: list[c.Command] = [c.RunStudy(study="grid.contingency", inputs={"element": what}, why="The outage of one component is asked for")]
        if kind in ("generator", "wind_farm", "hvdc_link") and not re.search(r"power flow|voltage|loading|line", low):
            out.append(c.RunStudy(study="balance.frequency_response", inputs={"unit": what}, why="The loss of a unit also moves the frequency"))
        return out

    def _about_it(self, low: str, k: Compiler) -> list[c.Command] | None:
        """"What does it cost?" and "How much does it yield?" mean the component in focus."""
        if not re.search(r"\b(?:it|this|that)\b", low) or len(low.split()) > 9:
            return None
        cost = re.search(r"\bcosts?\b|worth|pay ?back|economic|irr|npv|lcoe|viable|profitable", low)
        output = re.search(r"yield|produce|generate|output|make\b|perform|degrade", low)
        carbon = re.search(r"carbon|co2|emission", low)
        if not (cost or output or carbon):
            return None
        if k.session.focus and k.session.focus[-1].startswith("study:") and k.session.last_study:
            return self._about_study(k.session, bool(cost), bool(carbon))
        for i in reversed(k.focus):
            x = k.system.components.get(i)
            if x is None or x.kind not in NATURAL:
                continue
            tech = ("wind_offshore" if x.offshore else "wind_onshore") if isinstance(x, WindFarm) else "solar_pv" if x.kind == "solar_farm" else getattr(x, "technology", "")
            size = getattr(x, "p_max_mw", None) or getattr(x, "p_ac_mw", None) or getattr(x, "p_discharge_mw", None)
            if x.kind == "storage":
                return [c.RunStudy(study="storage.battery_design", inputs={"p_mw": size, "e_mwh": x.e_mwh}, why=f"About {x.name}")]  # type: ignore[attr-defined]
            if x.kind == "electrolyser":
                return [c.RunStudy(study="economics.hydrogen" if cost else "hydrogen.electrolyser", inputs={} if cost else {"p_max_mw": size}, why=f"About {x.name}")]
            if cost or carbon:
                return [c.RunStudy(study="economics.project" if cost else "carbon.avoided", inputs={"technology": tech, "p_max_mw": size}, why=f"About {x.name}")]
            return [c.RunStudy(study=NATURAL[x.kind], inputs={"farm": x.id} if x.kind in ("wind_farm", "solar_farm") else {"p_max_mw": size}, why=f"About {x.name}")]
        return None

    @staticmethod
    def _about_study(session: Session, cost: bool, carbon: bool) -> list[c.Command] | None:
        """The last study was about something outside the model, so "it" is what that study designed."""
        last = session.last_study
        assert last is not None
        why = f"About the result of {get_study(last.study).title.lower()}"
        if last.study.startswith("hydrogen.") and cost:
            r = next((r for r in reversed(session.results) if r.study == last.study), None)
            given = {k: r.inputs[k] for k in ("full_load_hours", "electricity_price", "technology") if k in r.inputs} if r else {}
            size = next((k.value for k in r.kpis if k.key == "p_mw"), None) if r else None
            return [c.RunStudy(study="economics.hydrogen", inputs={**given, **({"p_max_mw": size} if size else {})}, why=why)]
        technology = {"renewables.wind_farm": "wind_offshore" if last.inputs.get("offshore", True) else "wind_onshore", "renewables.solar_farm": "solar_pv"}.get(last.study)
        if technology and (cost or carbon):
            size = last.inputs.get("p_max_mw") or last.inputs.get("p_ac_mw")
            return [c.RunStudy(study="economics.project" if cost else "carbon.avoided", inputs={"technology": technology, **({"p_max_mw": size} if size else {})}, why=why)]
        return None

    def _context(self, id_: str, inputs: dict, text: str, low: str, k: Compiler) -> dict:
        """Let the open model fill what the instruction only points at: "our battery", "the nuclear plant"."""
        s = k.system
        fields = get_study(id_).input.model_fields
        if not s.components:
            return inputs
        sized = {"p_mw", "p_max_mw", "p_ac_mw", "e_mwh", "peak_mw", "load_mw", "loss_mw", "hours", "duration_h"} & inputs.keys() - ({"hours"} if id_ != "storage.battery_design" else set())
        about = mentions(text)
        if "battery" in fields and "battery" not in inputs and not sized and self._has(k, Storage):
            try:
                inputs["battery"] = k.resolve(next((m.text for m in about if m.asset.kind == "storage"), "battery"), ("storage",)).id
            except Unresolved:
                cells = [x for x in s.of(Storage) if k.is_a(x, _asset("battery"))] or list(s.of(Storage))
                inputs["battery"] = max(cells, key=lambda x: x.p_discharge_mw).id
        if "farm" in fields and "farm" not in inputs and not sized:
            word = "wind farm" if id_ == "renewables.wind_farm" else "solar farm"
            try:
                inputs["farm"] = k.resolve(next((m.text for m in about if m.asset.kind in ("wind_farm", "solar_farm")), word), ("wind_farm" if "wind" in word else "solar_farm",)).id
            except Unresolved:
                pass
        if "unit" in fields and "unit" not in inputs and not sized and not re.search(r"largest", low):
            for m in about:
                if m.asset.kind in ("generator", "wind_farm", "hvdc_link"):
                    try:
                        inputs["unit"] = k.resolve(m.text, ("generator", "wind_farm", "hvdc_link")).id
                        break
                    except Unresolved:
                        continue
        if "network" in fields and fields["network"].annotation is not bool and "network" not in inputs and not sized and self._has(k, DistributionNetwork):
            inputs["network"] = next(iter(s.of(DistributionNetwork))).id
        if "bus" in fields and "bus" not in inputs and (n := self._named(text, k)):
            bus = k.bus_of(s.get(n))
            if bus:
                inputs["bus"] = bus.id
        if {"source", "sink"} <= fields.keys():
            ends = [k.bus_of(s.get(e)) for e in self._ends(text, k) if e in s.components]
            if len(ends) == 2 and all(ends):
                inputs["source"], inputs["sink"] = ends[0].id, ends[1].id  # type: ignore[union-attr]
        if id_ == "demand.forecast" and "scope" not in inputs and re.search(r"\b(?:our|this|the) (?:demand|site|region|system|model|network)\b", low):
            inputs["scope"] = "model"
        if id_ in ("economics.project", "carbon.avoided") and not sized and re.search(r"\b(?:it|this|that|our|the project)\b", low):
            for i in reversed(k.focus):
                x = s.components.get(i)
                if isinstance(x, WindFarm) or (x is not None and x.kind in ("solar_farm", "generator")):
                    tech = ("wind_offshore" if x.offshore else "wind_onshore") if isinstance(x, WindFarm) else "solar_pv" if x.kind == "solar_farm" else x.technology  # type: ignore[attr-defined]
                    inputs.setdefault("technology", tech)
                    inputs["p_max_mw"] = getattr(x, "p_max_mw", None) or getattr(x, "p_ac_mw", None)
                    break
        return inputs


def offshore_word(low: str) -> bool:
    return bool(re.search(r"\boffshore\b", low)) and not re.search(r"\bonshore\b", low)


def _common(name: str) -> bool:
    """Whether a name only says what a thing is, like "Battery 2"."""
    found = mentions(name)
    rest = name.lower()
    for m in found:
        rest = rest.replace(m.text.lower(), " ")
    return bool(found) and not re.sub(r"[\d\s]|demand|farm|pem|alkaline|plant|grid|connection|facility", "", rest)


def _asset(key: str):
    from genii_energy.nlp.lexicon import BY_KEY

    return BY_KEY[key]
