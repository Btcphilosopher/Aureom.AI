"""Gemini, through the official google-genai SDK. The model must be named in GENII_MODEL."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from genii_code.llm.base import Budget, ModelError, ModelRefusal, Outcome, Tool, Usage, run_tool

T = TypeVar("T", bound=BaseModel)


class Gemini:
    name = "gemini"

    def __init__(self, model: str | None, *, client: Any = None) -> None:
        from google import genai

        if not model:
            raise ModelError("Name the Gemini model to use in GENII_MODEL.")
        self.model = model
        self.usage = Usage()
        self._client = client or genai.Client()

    def _generate(self, contents: Any, config: dict[str, Any]) -> Any:
        from google.genai import errors

        try:
            response = self._client.models.generate_content(model=self.model, contents=contents, config=config)
        except errors.APIError as exc:
            raise ModelError(f"The Gemini API answered with status {exc.code}: {exc.message}") from exc
        used = response.usage_metadata
        if used:
            self.usage.add(input_tokens=used.prompt_token_count or 0, output_tokens=(used.candidates_token_count or 0) + (used.thoughts_token_count or 0), cached_tokens=used.cached_content_token_count or 0)
        if not response.candidates:
            raise ModelRefusal("The model declined this request.")
        return response

    def structured(self, system: str, prompt: str, schema: type[T]) -> T:
        response = self._generate(prompt, {"system_instruction": system, "response_mime_type": "application/json", "response_json_schema": schema.model_json_schema()})
        try:
            return schema.model_validate_json(response.text or "")
        except ValidationError as exc:
            raise ModelError(f"The model's answer did not have the requested form: {exc}") from exc

    def agent(self, system: str, task: str, tools: list[Tool], budget: Budget, *, on_text: Callable[[str], None], on_call: Callable[[str, dict], None], cancelled: Callable[[], bool]) -> Outcome:
        by_name = {t.name: t for t in tools}
        config = {
            "system_instruction": system, "automatic_function_calling": {"disable": True},
            "tools": [{"function_declarations": [{"name": t.name, "description": t.description, "parameters_json_schema": t.schema} for t in tools]}],
        }  # fmt: skip
        contents: list[Any] = [{"role": "user", "parts": [{"text": task}]}]
        outcome, start = Outcome("", usage=self.usage), self.usage.output_tokens
        for _ in range(budget.turns):
            if cancelled():
                outcome.stopped = "cancelled"
                return outcome
            content = self._generate(contents, config).candidates[0].content
            if content is None or not content.parts:
                return outcome
            contents.append(content)
            text = "".join(p.text for p in content.parts if p.text and not p.thought).strip()
            if text:
                on_text(text)
                outcome.text = text
            calls = [p.function_call for p in content.parts if p.function_call]
            if not calls:
                return outcome
            answers = []
            for call in calls:
                outcome.calls += 1
                on_call(call.name, dict(call.args or {}))
                result, failed = run_tool(by_name, call.name, dict(call.args or {}))
                answers.append({"function_response": {"id": call.id, "name": call.name, "response": {"error" if failed else "output": result}}})
            contents.append({"role": "user", "parts": answers})
            if self.usage.output_tokens - start >= budget.output_tokens:
                outcome.stopped = "tokens"
                return outcome
        outcome.stopped = "turns"
        return outcome


def available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
