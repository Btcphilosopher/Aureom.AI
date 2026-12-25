"""The typed plan that both interpreters write. Nothing else can reach the model or the engines."""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import Field

from genii_energy.fields import Strict
from genii_energy.model.system import ModelOperation


class Amount(Strict):
    value: float
    unit: str = Field("", description="Unit as in MW, MWh, kV, km, h, %, kg/h, t/day, GBP/MWh. Empty for a count")


class NewModel(Strict):
    """Start a new model, empty or from a reference system. The open model is kept."""

    do: Literal["new_model"] = "new_model"
    name: str = ""
    template: str | None = Field(None, description="british_region, great_britain, scotland or network_132kv")


class Add(Strict):
    """Add an asset."""

    do: Literal["add"] = "add"
    asset: str = Field(description="Key of an asset, for example offshore_wind, battery, nuclear, substation, data_centre")
    amounts: list[Amount] = Field(default_factory=list, description="Sizes the user gave, each with its unit")
    at: str | None = Field(None, description="Busbar, substation or component it joins: a name, an identifier or 'it'")
    voltage_kv: float | None = None
    place: str | None = Field(None, description="Geographic place the user named")
    name: str | None = None
    values: dict[str, Any] = Field(default_factory=dict, description="Other fields of the component the user gave")


class Connect(Strict):
    """Connect something in the model to a busbar, a substation or the grid."""

    do: Literal["connect"] = "connect"
    what: str = "it"
    to: str | None = Field(None, description="Name of what it connects to, 'grid', or empty for a new substation")
    voltage_kv: float | None = None
    length_km: float | None = None
    cable: bool | None = None
    circuits: int | None = None
    new_substation: bool = False


class Change(Strict):
    """Change one value of a component."""

    do: Literal["change"] = "change"
    target: str = "it"
    field: str | None = Field(None, description="Field of the component; empty to choose it from the unit")
    mode: Literal["set", "by", "times"] = "set"
    amount: Amount | None = None
    text: str | None = Field(None, description="Value of a field that is a choice or a name")


class Remove(Strict):
    do: Literal["remove"] = "remove"
    target: str


class Rename(Strict):
    do: Literal["rename"] = "rename"
    target: str = "it"
    name: str


class Switch(Strict):
    """Take a component out of service or put it back."""

    do: Literal["switch"] = "switch"
    target: str
    on: bool


class Move(Strict):
    """Connect a component to another busbar."""

    do: Literal["move"] = "move"
    target: str
    to: str


class RunStudy(Strict):
    """Run an engineering study."""

    do: Literal["study"] = "study"
    study: str
    inputs: dict[str, Any] = Field(default_factory=dict, description="Inputs the user gave, in the units of the study")
    why: str = ""


class Ask(Strict):
    """A question about the open model or the last result. The answer comes from the record."""

    do: Literal["ask"] = "ask"
    topic: Literal["summary", "component", "list", "capacity", "assumptions", "result", "help", "studies", "measured", "trade"] = "summary"
    target: str | None = None
    """The component or kind. For `measured`, the question itself."""


class Undo(Strict):
    do: Literal["undo"] = "undo"


class Unclear(Strict):
    """The instruction, or a part of it, could not be mapped."""

    do: Literal["unclear"] = "unclear"
    text: str
    question: str


Command = Annotated[
    NewModel | Add | Connect | Change | Remove | Rename | Switch | Move | RunStudy | Ask | Undo | Unclear,
    Field(discriminator="do"),
]


class CommandPlan(Strict):
    commands: list[Command]


class Assumption(Strict):
    text: str
    component: str | None = None
    field: str | None = None


class Question(Strict):
    """Something the user should decide. Work goes on with the stated assumption."""

    text: str
    component: str | None = None
    field: str | None = None
    suggestions: list[str] = Field(default_factory=list, description="Instructions that would answer it")


class StudyRequest(Strict):
    study: str
    inputs: dict[str, Any] = Field(default_factory=dict)
    why: str = ""


class Plan(Strict):
    """What will be done: operations on the model, then studies."""

    interpreter: Literal["rules", "claude"] = "rules"
    commands: list[Command] = Field(default_factory=list)
    operations: list[ModelOperation] = Field(default_factory=list)
    studies: list[StudyRequest] = Field(default_factory=list)
    new_model: bool = False
    model_name: str = ""
    template: str | None = None
    undo: bool = False
    answers: list[str] = Field(default_factory=list)
    done: list[str] = Field(default_factory=list, description="Each change in words")
    assumptions: list[Assumption] = Field(default_factory=list)
    questions: list[Question] = Field(default_factory=list)
    problems: list[str] = Field(default_factory=list)
    unused: list[str] = Field(default_factory=list, description="Quantities of the instruction that nothing used")
    focus: list[str] = Field(default_factory=list, description="Components the conversation is about now")

    @property
    def intent(self) -> str:
        kinds = {c.do for c in self.commands}
        names = {"new_model": "create", "add": "create" if self.new_model else "add", "connect": "connect", "change": "change", "remove": "remove", "rename": "change", "switch": "change", "move": "change", "study": "study", "ask": "question", "undo": "undo", "unclear": "unclear"}
        order = ["undo", "new_model", "add", "connect", "change", "remove", "move", "switch", "rename", "study", "ask", "unclear"]
        found = [names[k] for k in order if k in kinds]
        return " and ".join(dict.fromkeys(found)) or "unclear"
