"""What GENII CODE needs from a language model, independent of who provides it."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


class ModelError(RuntimeError):
    """The model could not be used. The message is meant for the user."""


class ModelRefusal(ModelError):
    pass


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    requests: int = 0

    def add(self, *, input_tokens: int = 0, output_tokens: int = 0, cached_tokens: int = 0) -> None:
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.cached_tokens += cached_tokens
        self.requests += 1


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    #: JSON Schema of the input object.
    schema: dict[str, Any]
    run: Callable[[dict[str, Any]], str]


class ToolError(Exception):
    """Told to the model as a failed call, so it can correct itself."""


@dataclass
class Budget:
    turns: int
    output_tokens: int


@dataclass
class Outcome:
    text: str
    #: finished | turns | tokens | cancelled
    stopped: str = "finished"
    calls: int = 0
    usage: Usage = field(default_factory=Usage)


class Provider(Protocol):
    name: str
    model: str
    usage: Usage

    def structured(self, system: str, prompt: str, schema: type[T]) -> T:
        """One answer in the shape of a Pydantic model."""

    def agent(self, system: str, task: str, tools: list[Tool], budget: Budget, *, on_text: Callable[[str], None], on_call: Callable[[str, dict], None], cancelled: Callable[[], bool]) -> Outcome:
        """Let the model work with tools until it is done or the budget is used up."""


def check_input(tool: Tool, value: Any) -> dict[str, Any]:
    """Validate a tool call against its schema. Streamed calls can arrive cut short."""
    if not isinstance(value, dict):
        raise ToolError("The input must be a JSON object.")
    properties = tool.schema.get("properties", {})
    missing = [name for name in tool.schema.get("required", []) if name not in value]
    if missing:
        raise ToolError(f"Missing input: {', '.join(missing)}. The call may have been cut short; send it again.")
    types: dict[str, type | tuple[type, ...]] = {"string": str, "integer": int, "boolean": bool, "array": list, "object": dict, "number": (int, float)}
    for name, item in value.items():
        if name not in properties:
            raise ToolError(f"Unknown input: {name}.")
        expected = properties[name].get("type")
        if expected in types and (not isinstance(item, types[expected]) or (expected == "integer" and isinstance(item, bool))):
            raise ToolError(f"{name} must be of type {expected}.")
        if "enum" in properties[name] and item not in properties[name]["enum"]:
            raise ToolError(f"{name} must be one of {', '.join(properties[name]['enum'])}.")
    return value


def run_tool(tools: dict[str, Tool], name: str, value: Any) -> tuple[str, bool]:
    """(result text, is_error)"""
    tool = tools.get(name)
    if tool is None:
        return f"There is no tool named {name}.", True
    try:
        return tool.run(check_input(tool, value)) or "(no output)", False
    except (ToolError, ValueError, KeyError, OSError) as exc:
        return str(exc) or type(exc).__name__, True
