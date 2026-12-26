"""Claude, through the official Anthropic SDK.

Credentials are found by the SDK itself (`ANTHROPIC_API_KEY`, or the profile written by `ant auth login`)
and are never read, stored or logged here.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, TypeVar

import anthropic
from pydantic import BaseModel, ValidationError

from genii_code.llm.base import Budget, ModelError, ModelRefusal, Outcome, Tool, Usage, run_tool

DEFAULT_MODEL = "claude-opus-5-6"
MAX_TOKENS = 64_000
#: If a safety classifier declines a request, the API retries it on a suitable other model.
_FALLBACK_BETA = "server-side-fallback-2026-07-01"
T = TypeVar("T", bound=BaseModel)


class Claude:
    name = "claude"

    def __init__(self, model: str | None = None, *, effort: str | None = None, base_url: str | None = None, api_key: str | None = None) -> None:
        self.model = model or DEFAULT_MODEL
        self.effort = effort or os.environ.get("GENII_EFFORT", "medium")
        self.usage = Usage()
        options: dict[str, Any] = {"max_retries": 4}
        if base_url:
            options["base_url"] = base_url
        if api_key:
            options["api_key"] = api_key
        self._client = anthropic.Anthropic(**options)
        # Proxies and gateways may not know newer request fields.
        self._direct = base_url is None and not os.environ.get("ANTHROPIC_BASE_URL")

    # ------------------------------------------------------------------ requests

    def _count(self, usage: Any) -> None:
        self.usage.add(input_tokens=(usage.input_tokens or 0) + (usage.cache_creation_input_tokens or 0) + (usage.cache_read_input_tokens or 0), output_tokens=usage.output_tokens or 0, cached_tokens=usage.cache_read_input_tokens or 0)

    def _stream(self, **request: Any) -> Any:
        if self._direct:
            with self._client.beta.messages.stream(**request, betas=[_FALLBACK_BETA], fallbacks="default") as stream:
                return stream.get_final_message()
        with self._client.messages.stream(**request) as stream:
            return stream.get_final_message()

    def structured(self, system: str, prompt: str, schema: type[T]) -> T:
        for attempt in range(2):
            try:
                response = self._stream(
                    model=self.model, max_tokens=MAX_TOKENS, system=system, output_config={"effort": self.effort},
                    messages=[{"role": "user", "content": prompt}], output_format=schema,
                )  # fmt: skip
            except (ValidationError, ValueError) as exc:
                if attempt:
                    raise ModelError(f"The model's answer did not have the requested form: {exc}") from exc
                continue
            except anthropic.APIError as exc:
                raise _explain(exc) from exc
            self._count(response.usage)
            if response.stop_reason == "refusal":
                raise ModelRefusal("The model declined this request.")
            if response.parsed_output is not None and response.stop_reason == "end_turn":
                return response.parsed_output
        raise ModelError("The model did not give a complete answer in the requested form.")

    def _turn(self, system: str, messages: list[dict], tools: list[dict]) -> Any:
        request: dict[str, Any] = {
            "model": self.model, "max_tokens": MAX_TOKENS, "system": system, "messages": messages, "tools": tools,
            "output_config": {"effort": self.effort}, "cache_control": {"type": "ephemeral"},
        }  # fmt: skip
        for attempt in range(3):
            try:
                return self._stream(**request)
            except anthropic.APIError as exc:
                raise _explain(exc) from exc
            except ValueError as exc:
                # The SDK could not parse a tool input it was streaming. Nothing was run, so asking again is safe.
                if attempt == 2:
                    raise ModelError(f"The model's tool call could not be read: {exc}") from exc
        raise AssertionError("unreachable")

    # ------------------------------------------------------------------ agent loop

    def agent(self, system: str, task: str, tools: list[Tool], budget: Budget, *, on_text: Callable[[str], None], on_call: Callable[[str, dict], None], cancelled: Callable[[], bool]) -> Outcome:
        by_name = {t.name: t for t in tools}
        definitions = [{"name": t.name, "description": t.description, "input_schema": t.schema, **({"eager_input_streaming": True} if self._direct else {})} for t in tools]
        messages: list[dict] = [{"role": "user", "content": task}]
        outcome = Outcome("", usage=self.usage)
        start = self.usage.output_tokens
        discarded = 0
        for _ in range(budget.turns):
            if cancelled():
                outcome.stopped = "cancelled"
                return outcome
            response = self._turn(system, messages, definitions)
            self._count(response.usage)
            if response.stop_reason == "refusal":
                raise ModelRefusal("The model declined this task.")
            if response.stop_reason == "schema_enforcement_failed":
                discarded += 1
                if discarded > 2:
                    raise ModelError("The model repeatedly produced calls that do not fit the tools.")
                continue
            messages.append({"role": "assistant", "content": response.content})
            text = "\n".join(b.text for b in response.content if b.type == "text").strip()
            if text:
                on_text(text)
                outcome.text = text
            if response.stop_reason == "pause_turn":
                continue
            if response.stop_reason == "tool_use":
                results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    outcome.calls += 1
                    on_call(block.name, block.input if isinstance(block.input, dict) else {})
                    result, failed = run_tool(by_name, block.name, block.input)
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": result, "is_error": failed})
                messages.append({"role": "user", "content": results})
            elif response.stop_reason == "max_tokens":
                # A tool call in a truncated answer is incomplete and must not run, but each one needs a result.
                cut = [{"type": "tool_result", "tool_use_id": b.id, "content": "The answer was cut off, so this call did not run. Send smaller steps.", "is_error": True} for b in response.content if b.type == "tool_use"]
                messages.append({"role": "user", "content": cut or "Your answer was cut off. Continue."})
            else:
                return outcome
            if self.usage.output_tokens - start >= budget.output_tokens:
                outcome.stopped = "tokens"
                return outcome
        outcome.stopped = "turns"
        return outcome


def _explain(exc: anthropic.APIError) -> ModelError:
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return ModelError("Anthropic did not accept the credentials. Run `ant auth login`, or set ANTHROPIC_API_KEY.")
    if isinstance(exc, anthropic.NotFoundError):
        return ModelError("The configured model does not exist or is not available to this account (GENII_MODEL).")
    if isinstance(exc, anthropic.RateLimitError):
        return ModelError("The rate limit was reached and retries did not help. Try again later.")
    if isinstance(exc, anthropic.APIConnectionError):
        return ModelError("The Anthropic API cannot be reached from this machine.")
    if isinstance(exc, anthropic.APIStatusError):
        return ModelError(f"The Anthropic API answered with status {exc.status_code}: {exc.message}")
    return ModelError(f"The request to the Anthropic API failed: {exc.message}")


def available() -> bool:
    """True when the SDK can find credentials on this machine."""
    try:
        client = anthropic.Anthropic()
    except anthropic.AnthropicError:
        return False
    return bool(client.api_key or client.auth_token or getattr(client, "credentials", None))
