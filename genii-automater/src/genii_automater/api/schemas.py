"""Request and response shapes of the HTTP interface."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

PROJECT = r"^[A-Za-z0-9][\w-]{0,59}$"


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Out(BaseModel):
    """Responses may carry more than is listed here; what is listed is stable."""

    model_config = ConfigDict(extra="allow")


# --- accounts ---


class Setup(Body):
    code: str
    organisation: str = Field(max_length=200)
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)


class SignIn(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=500)


class PasswordChange(Body):
    current: str = Field("", max_length=500)
    new: str = Field(max_length=500)


class NewKey(Body):
    label: str = Field(min_length=1, max_length=200)
    scopes: list[str] | None = None
    days: int | None = Field(None, ge=1, le=3650)


class NewUser(Body):
    email: str = Field(max_length=320)
    name: str = Field(min_length=1, max_length=200)
    role: Literal["viewer", "operator", "approver", "admin"]
    password: str = Field(max_length=500)


class UserChange(Body):
    role: Literal["viewer", "operator", "approver", "admin"] | None = None
    disabled: bool | None = None
    password: str | None = Field(None, max_length=500)


class Me(Out):
    user_id: str
    name: str
    email: str
    role: str
    organisation: str
    scopes: list[str]


# --- automations and runs ---


class PlanRequest(Body):
    instruction: str = Field(min_length=1, max_length=5000)
    files: list[str] = Field(default_factory=list, max_length=500)
    project_id: str = Field("default", pattern=PROJECT)
    timezone: str = "UTC"


class NewAutomation(Body):
    """Either an instruction to plan, or a finished definition."""

    instruction: str | None = Field(None, max_length=5000)
    definition: dict[str, Any] | None = None
    files: list[str] = Field(default_factory=list, max_length=500)
    default_inputs: dict[str, Any] = Field(default_factory=dict)
    manual_minutes: float | None = Field(None, ge=0, le=100_000)
    project_id: str = Field("default", pattern=PROJECT)
    timezone: str = "UTC"


class AutomationChange(Body):
    definition: dict[str, Any] | None = None
    base_version: int | None = Field(None, description="The version that was edited, to notice a colleague's change")
    note: str = Field("", max_length=500)
    enabled: bool | None = None
    default_inputs: dict[str, Any] | None = None
    manual_minutes: float | None = Field(None, ge=0, le=100_000)


class RunRequest(Body):
    inputs: dict[str, Any] = Field(default_factory=dict)
    test_mode: bool = False


class Reason(Body):
    reason: str = Field("", max_length=2000)


class Decision(Body):
    reason: str = Field("", max_length=2000)
    answers: dict[str, Any] = Field(
        default_factory=dict, description="Answers to the questions of an information request"
    )
    attestations: dict[str, Any] = Field(
        default_factory=dict, description="Declarations on a form, given by the approver"
    )


class Automation(Out):
    id: str
    name: str
    description: str
    instruction: str | None
    version: int
    enabled: bool
    plan_approved: bool
    schedule: dict[str, Any] | None
    next_run_at: str | None
    trigger: dict[str, Any] | None
    last_run: dict[str, Any] | None
    runs: dict[str, int]


class Execution(Out):
    id: str
    automation_id: str
    automation: str
    version: int
    state: str
    trigger: str
    test_mode: bool
    inputs: dict[str, Any]
    outputs: dict[str, Any] | None
    completion: dict[str, Any] | None
    error: dict[str, Any] | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    active_seconds: float
    elapsed_seconds: float


class Step(Out):
    key: str
    name: str
    type: str
    state: str
    level: int
    attempts: int


class ExecutionDetail(Execution):
    steps: list[Step]
    approvals: list[Approval]


class Approval(Out):
    id: str
    execution_id: str
    kind: Literal["approval", "input"]
    title: str
    level: int
    state: str
    preview: dict[str, Any]


# --- workflows ---


class WorkflowCheck(Body):
    definition: dict[str, Any]


class WorkflowRun(Body):
    definition: dict[str, Any]
    inputs: dict[str, Any] = Field(default_factory=dict)
    test_mode: bool = False
    project_id: str = Field("default", pattern=PROJECT)


# --- forms and documents ---


class AnalyseForm(Body):
    file: str | None = Field(None, description="A PDF, Word or Excel form in the workspace")
    url: str | None = Field(None, description="Address of a web form")
    profile: str | None = Field(None, description="Browser profile to open the address with")
    project_id: str = Field("default", pattern=PROJECT)


class PopulateForm(Body):
    form: str = Field(description="The blank form in the workspace")
    sources: list[str] = Field(default_factory=list)
    record: dict[str, Any] = Field(default_factory=dict)
    subject: str = ""
    answers: dict[str, Any] = Field(default_factory=dict)
    project_id: str = Field("default", pattern=PROJECT)


class ExtractDocument(Body):
    file: str
    fields: list[dict[str, Any]] = Field(
        default_factory=list, description="Fields to look for; empty to classify and read"
    )
    project_id: str = Field("default", pattern=PROJECT)


# --- connections, memory, processes ---


class NewConnector(Body):
    name: str = Field(pattern=r"^[A-Za-z][\w-]{0,59}$")
    kind: str
    config: dict[str, Any] = Field(description="Secrets are given as secret://NAME")


class NewSecret(Body):
    name: str = Field(pattern=r"^[A-Za-z][\w.-]{0,99}$")
    value: str = Field(min_length=1, max_length=20_000)


class NewProfile(Body):
    name: str = Field(min_length=1, max_length=120)
    allowed_domains: list[str] = Field(min_length=1, max_length=50)
    persist_session: bool = False


class MemoryChange(Body):
    value: dict[str, Any]


class Consent(Body):
    purpose: str = Field(min_length=5, max_length=500)
    applications: list[str] = Field(min_length=1, max_length=50)
    days: int = Field(30, ge=1, le=180)


class Activities(Body):
    events: list[dict[str, Any]] = Field(min_length=1, max_length=1000)


class Accept(Body):
    timezone: str = "UTC"


ExecutionDetail.model_rebuild()
