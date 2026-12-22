"""Chooses a language model for each kind of task and returns validated, structured output only.

Models here have no tools. They return data that ordinary code checks; nothing they return is executed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from ..config import Settings
from ..core.errors import NotConfigured, PlanningFailed, TransientError

T = TypeVar("T", bound=BaseModel)
Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class TaskProfile:
    effort: Effort
    max_tokens: int = 16_000


#: Planning needs the most thought; bulk extraction and wording need less.
TASKS: dict[str, TaskProfile] = {
    "plan": TaskProfile("high", 32_000),
    "extract": TaskProfile("medium"),
    "draft": TaskProfile("medium"),
    "summarise": TaskProfile("low"),
}


class Provider(Protocol):
    name: str
    model: str

    async def structured(self, profile: TaskProfile, system: str, content: str, output: type[T]) -> T: ...

    async def close(self) -> None: ...


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str, client: Any = None) -> None:
        from anthropic import AsyncAnthropic

        self.model = model
        self._client = client or AsyncAnthropic(timeout=600.0)

    async def structured(self, profile: TaskProfile, system: str, content: str, output: type[T]) -> T:
        import anthropic

        try:
            # Streaming keeps long plans from running into request timeouts.
            async with self._client.beta.messages.stream(
                model=self.model,
                max_tokens=profile.max_tokens,
                thinking={"type": "adaptive"},
                output_config={"effort": profile.effort},
                output_format=output,
                # If the model declines for safety reasons the service picks a fallback model.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                messages=[{"role": "user", "content": content}],
            ) as stream:
                message = await stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise NotConfigured("the Claude API refused the credentials") from exc
        except anthropic.RateLimitError as exc:
            raise TransientError("the Claude API rate limit was reached") from exc
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500:
                raise TransientError(f"the Claude API had an internal error ({exc.status_code})") from exc
            raise PlanningFailed(f"the Claude API refused the request: {exc.message}") from exc
        except anthropic.APIConnectionError as exc:
            raise TransientError("the Claude API could not be reached") from exc
        except (ValidationError, json.JSONDecodeError) as exc:
            raise PlanningFailed("the model's answer did not match the required structure") from exc
        if message.stop_reason != "end_turn":
            reasons = {
                "refusal": "the model declined this request",
                "max_tokens": "the model's answer was cut off",
                "schema_enforcement_failed": "the model's answer did not match the required structure",
            }
            raise PlanningFailed(
                reasons.get(str(message.stop_reason), f"the model stopped early ({message.stop_reason})")
            )
        parsed = message.parsed_output
        if parsed is None:
            raise PlanningFailed("the model returned no structured answer")
        return output.model_validate(parsed.model_dump() if isinstance(parsed, BaseModel) else parsed)

    async def close(self) -> None:
        await self._client.close()


class GeminiProvider:
    name = "gemini"

    def __init__(self, model: str, client: Any = None) -> None:
        from google import genai

        self.model = model
        self._client = client or genai.Client()

    async def structured(self, profile: TaskProfile, system: str, content: str, output: type[T]) -> T:
        from google.genai import errors, types

        try:
            r = await self._client.aio.models.generate_content(
                model=self.model, contents=content,
                config=types.GenerateContentConfig(
                    system_instruction=system, max_output_tokens=profile.max_tokens, response_mime_type="application/json",
                    response_json_schema=output.model_json_schema(),
                ),
            )  # fmt: skip
        except errors.ServerError as exc:
            raise TransientError(f"the Gemini API had an internal error ({exc.code})") from exc
        except errors.ClientError as exc:
            raise (TransientError if exc.code == 429 else NotConfigured)(
                f"the Gemini API refused the request ({exc.code})"
            ) from exc
        try:
            return output.model_validate_json(r.text or "")
        except ValidationError as exc:
            raise PlanningFailed("the model's answer did not match the required structure") from exc

    async def close(self) -> None:
        return None


def _credentials_present() -> bool:
    """Whether the Anthropic SDK would find an API key, token or sign-in profile."""
    from anthropic import Anthropic, AnthropicError

    try:
        client = Anthropic()
    except AnthropicError:
        return False
    with client:
        return bool(client.api_key or client.auth_token or getattr(client, "credentials", None))


class ModelRouter:
    def __init__(self, settings: Settings, provider: Provider | None = None) -> None:
        self.settings = settings
        self.reason = ""
        self.provider = provider or self._choose()

    def _choose(self) -> Provider | None:
        import os

        s = self.settings
        if s.llm_provider == "none":
            self.reason = "language models are switched off (GENII_LLM_PROVIDER=none)"
            return None
        if s.llm_provider in ("auto", "anthropic"):
            try:
                if _credentials_present():
                    return AnthropicProvider(s.anthropic_model)
                self.reason = "no Claude API credentials were found"
            except ImportError:
                self.reason = "the 'anthropic' package is not installed"
        if s.llm_provider in ("auto", "gemini") and (
            os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        ):
            if not s.gemini_model:
                self.reason = "set GENII_GEMINI_MODEL to use Gemini"
                return None
            try:
                return GeminiProvider(s.gemini_model)
            except ImportError:
                self.reason = "the 'google-genai' package is not installed"
        elif s.llm_provider == "gemini":
            self.reason = "no Gemini API key was found"
        return None

    @property
    def available(self) -> bool:
        return self.provider is not None

    def status(self) -> dict[str, Any]:
        p = self.provider
        return {
            "available": p is not None, "provider": p.name if p else None, "model": p.model if p else None, "reason": "" if p else self.reason,
            "documents_may_be_sent": bool(p) and self.settings.llm_send_documents,
        }  # fmt: skip

    async def structured(self, task: str, system: str, content: str, output: type[T]) -> T:
        if self.provider is None:
            raise NotConfigured(f"no language model is available: {self.reason}")
        return await self.provider.structured(TASKS[task], system, content, output)

    async def close(self) -> None:
        if self.provider:
            await self.provider.close()
