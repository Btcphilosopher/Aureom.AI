"""The optional language-model interpreter. It writes the same commands as the rules, or it is not used.

The model never computes: it names assets, studies and quantities. Quantities come back as text and pass through the same
grammar as the user's own words. Its explanations are shown only when every number in them is in the record.
"""

from __future__ import annotations

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from genii_energy.fields import unit_of
from genii_energy.model.system import EnergySystem
from genii_energy.nlp import commands as c
from genii_energy.nlp.compiler import Session
from genii_energy.nlp.explain import record, ungrounded
from genii_energy.nlp.lexicon import ASSETS, BY_KEY
from genii_energy.nlp.quantities import quantities
from genii_energy.studies.core import Study, StudyResult, load_engines
from genii_energy.units import UnitError, convert


class LanguageModelError(RuntimeError):
    """The language model gave nothing usable. The rules take over."""


class Setting(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(description="Input of the study or field of the component")
    value: str = Field(description="As text, with its unit: '90 GBP/t', '48 h', 'pem', 'yes'")


class Step(BaseModel):
    """One command. Use an empty string or an empty list for what does not apply."""

    model_config = ConfigDict(extra="forbid")
    do: Literal["new_model", "add", "connect", "change", "remove", "rename", "switch", "move", "study", "ask", "undo", "unclear"]
    asset: str = Field(description="add: key of the asset")
    target: str = Field(description="Component meant: its identifier, or 'it'. study: identifier of the study. ask: topic")
    to: str = Field(description="connect, move, add: where to. 'the grid' for the wider grid, 'new' for a new substation. rename: new name. new_model: template")
    field: str = Field(description="change: field of the component. Empty to choose it from the unit")
    mode: Literal["set", "by", "times"]
    quantities: list[str] = Field(description="Sizes the user gave, as written, each with its unit: '400 MW', '4 h', '132 kV', '12 km', '-20 %'")
    settings: list[Setting]
    text: str = Field(description="new_model: name. unclear: the question to ask. switch: 'on' or 'off'")


class Steps(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[Step]


INSTRUCTIONS = """You turn instructions about electricity, gas and hydrogen systems into commands for a numerical modelling platform.

You do not calculate and you do not answer engineering questions yourself: a study does. Never state or estimate a result.

- "Model", "build", "design" or "create" an asset starts a new model (new_model), then add, then connect if it is connected to something, then the study that describes it.
- "Add", "include" or "connect a ..." changes the open model. Change only what the user asked for.
- Give a quantity only if the user gave it. Leave out what is missing: the platform assumes a documented value and says so. Power (MW) and energy (MWh) are different things; pass each only as given.
- "It" is the component listed first under "In focus".
- A question that needs a calculation is a study. A question about the open model is ask, with target summary, component, list, capacity, assumptions, result, help, studies or measured. A question about a past or present measurement of the real world (the grid frequency now, the price yesterday) is ask with target measured and the question in to. Never answer it with a study.
- "Assess" or "review the whole system" is the study `assessment`.
- When an instruction cannot be mapped to these commands, use unclear and ask one short question. Do not choose something that merely sounds similar.
"""

EXPLAIN = """You explain the outcome of a calculation to an energy engineer, using only the record you are given.

Write two to five plain sentences. Lead with the answer to the instruction. Then say what limits or qualifies it: failed checks, assumptions that matter, a synthetic model. Use the numbers as they stand in the record, with their units. Do not add numbers, causes or recommendations that the record does not contain. No headings, no lists, no markdown."""


def _catalogue() -> str:
    assets = "\n".join(f"- {a.key}: {a.label}" for a in ASSETS)
    studies = []
    for s in load_engines().values():
        fields = []
        for name, info in s.input.model_fields.items():
            unit = unit_of(info)
            fields.append(name + (f" [{unit}]" if unit else ""))
        studies.append(f"- {s.id}: {s.title}. Example: {s.examples[0] if s.examples else ''} Inputs: {', '.join(fields) or 'none'}")
    return f"Assets:\n{assets}\n\nTemplates: british_region, great_britain, scotland, network_132kv\n\nStudies:\n" + "\n".join(studies)


def _context(session: Session) -> str:
    s = session.system
    if s is None or not s.components:
        model = "No model is open."
    else:
        rows = [f"{x.id} | {x.kind} | {x.name}" for x in s.components.values()]
        model = f"Open model: {s.name}\nComponents (identifier | kind | name):\n" + "\n".join(rows[:400])
        if session.focus:
            model += "\nIn focus: " + ", ".join(reversed(session.focus[-3:]))
    if session.last_study:
        model += f"\nLast study: {session.last_study.study} with {json.dumps(session.last_study.inputs)}"
    return model


class ClaudeInterpreter:
    name = "claude"

    def __init__(self, model: str, client: Any = None, timeout: float = 90.0) -> None:
        import anthropic

        self.model = model
        self.client = client or anthropic.Anthropic(timeout=timeout, max_retries=1)
        self.unused: list[str] = []
        self.notes: list[str] = []

    @staticmethod
    def available() -> bool:
        """Whether the SDK is installed and finds a credential."""
        try:
            from anthropic import Anthropic, AnthropicError
        except ImportError:
            return False
        try:
            client = Anthropic()
        except AnthropicError:
            return False
        return bool(client.api_key or client.auth_token or getattr(client, "credentials", None))

    def _call(self, system: str, context: str, text: str, output: type[BaseModel] | None, effort: str) -> Any:
        import anthropic

        request: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 16000,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": f"{context}\n\n<instruction>\n{text}\n</instruction>" if context else text}],
            "output_config": {"effort": effort},
            "betas": ["server-side-fallback-2026-07-01"],
            "fallbacks": "default",
        }
        try:
            if output is None:
                reply = self.client.beta.messages.create(**request)
            else:
                reply = self.client.beta.messages.parse(**request, output_format=output)
        except (ValidationError, ValueError) as e:
            raise LanguageModelError(f"The language model's answer does not fit the schema: {type(e).__name__}") from e
        except anthropic.AuthenticationError as e:
            raise LanguageModelError("The language model refused the credentials") from e
        except anthropic.RateLimitError as e:
            raise LanguageModelError("The language model is rate limited") from e
        except anthropic.APIStatusError as e:
            raise LanguageModelError(f"The language model answered with status {e.status_code}") from e
        except anthropic.APIConnectionError as e:
            raise LanguageModelError("The language model cannot be reached") from e
        if reply.stop_reason != "end_turn":
            raise LanguageModelError(f"The language model stopped early: {reply.stop_reason}")
        return reply

    def interpret(self, text: str, session: Session) -> list[c.Command]:
        self.unused, self.notes = [], []
        reply = self._call(f"{INSTRUCTIONS}\n{_catalogue()}", _context(session), text, Steps, "low")
        parsed = reply.parsed_output
        if parsed is None or not parsed.steps:
            raise LanguageModelError("The language model returned no commands")
        said = [q.value for q in quantities(text)]
        out = [self._command(s, said) for s in parsed.steps]
        return out

    # --- From its flat steps to the typed commands ---

    def _amounts(self, step: Step, said: list[float]) -> list[c.Amount]:
        out = []
        for raw in step.quantities:
            found = quantities(raw)
            if not found:
                self.unused.append(raw)
                continue
            q = found[0]
            if not any(abs(abs(q.value) - abs(v)) <= 1e-6 * max(1, abs(v)) for v in said):
                self.notes.append(f"{raw} was read from your words by the language model. Check it")
            out.append(c.Amount(value=q.value, unit=q.unit))
        return out

    def _command(self, s: Step, said: list[float]) -> c.Command:
        amounts = self._amounts(s, said)
        kv = next((convert(a.value, a.unit, "kV") for a in amounts if a.unit in ("kV", "V")), None)
        km = next((convert(a.value, a.unit, "km") for a in amounts if a.unit in ("km", "m")), None)
        target = s.target or "it"
        if s.do == "new_model":
            return c.NewModel(name=s.text, template=s.to or None)
        if s.do == "add":
            if s.asset not in BY_KEY:
                return c.Unclear(text=s.asset, question=f"What kind of asset is “{s.asset or s.target}”?")
            values = {x.name: _plain(x.value) for x in s.settings if x.name != "place"}
            place = next((x.value for x in s.settings if x.name == "place"), None)
            return c.Add(asset=s.asset, amounts=[a for a in amounts if a.unit not in ("kV", "V")], at=s.to or None, voltage_kv=kv, place=place, name=s.text or None, values=values)
        if s.do == "connect":
            new = s.to in ("", "new")
            return c.Connect(what=target, to=None if new else s.to, voltage_kv=kv, length_km=km, new_substation=new)
        if s.do == "change":
            word = next((x.value for x in s.settings), s.text) if not amounts else None
            return c.Change(target=target, field=s.field or None, mode=s.mode, amount=amounts[0] if amounts else None, text=word or None)
        if s.do == "remove":
            return c.Remove(target=target)
        if s.do == "rename":
            return c.Rename(target=target, name=s.to or s.text)
        if s.do == "switch":
            return c.Switch(target=target, on=s.text != "off")
        if s.do == "move":
            return c.Move(target=target, to=s.to)
        if s.do == "study":
            if s.target == "assessment":
                return c.RunStudy(study="assessment", inputs={}, why="A joint study of the whole model")
            study = load_engines().get(s.target)
            if study is None:
                return c.Unclear(text=s.target, question="Which calculation do you mean?")
            return c.RunStudy(study=study.id, inputs=self._inputs(study, s), why="The instruction asks for it")
        if s.do == "ask":
            topics = ("summary", "component", "list", "capacity", "assumptions", "result", "help", "studies", "measured", "trade")
            return c.Ask(topic=s.target if s.target in topics else "summary", target=s.to or None)  # type: ignore[arg-type]
        if s.do == "undo":
            return c.Undo()
        return c.Unclear(text=s.text, question=s.text or "What should be changed or calculated?")

    def _inputs(self, study: Study, s: Step) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for x in s.settings:
            info = study.input.model_fields.get(x.name)
            if info is None:
                self.unused.append(f"{x.name} {x.value}")
                continue
            unit = unit_of(info)
            found = quantities(x.value)
            if found and info.annotation in (int, float, int | None, float | None):
                q = found[0]
                try:
                    value = convert(q.value, q.unit, unit) if unit and q.unit else q.value
                except UnitError:
                    self.unused.append(f"{x.name} {x.value}")
                    continue
                out[x.name] = round(value) if info.annotation in (int, int | None) else value
            elif "list" in str(info.annotation).lower():
                out[x.name] = [v.strip() for v in re.split(r",|;", x.value) if v.strip()]
            else:
                out[x.name] = _plain(x.value)
        return out

    # --- Explanation ---

    def explain(self, text: str, plan: c.Plan, results: list[StudyResult], errors: list[str]) -> str:
        """An explanation in the model's words, or an error if it says a number the record does not hold."""
        facts = record(plan, results, errors)
        reply = self._call(EXPLAIN, "", f"<instruction>\n{text}\n</instruction>\n<record>\n{json.dumps(facts, ensure_ascii=False)}\n</record>", None, "low")
        answer = "".join(b.text for b in reply.content if b.type == "text").strip()
        foreign = ungrounded(answer, {**facts, "instruction": text})
        if not answer or foreign:
            raise LanguageModelError(f"The explanation used numbers that are not in the record: {', '.join(foreign[:5])}" if foreign else "The explanation was empty")
        return answer


def _plain(text: str) -> Any:
    low = text.strip().lower()
    if low in ("yes", "true", "on"):
        return True
    if low in ("no", "false", "off"):
        return False
    try:
        return float(low) if "." in low else int(low)
    except ValueError:
        return text.strip()


def open_model(system: EnergySystem | None) -> str:
    return _context(Session(system=system))
