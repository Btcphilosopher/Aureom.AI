"""The one place that knows how a language model is reached. Everything else asks a role for text."""

from __future__ import annotations

import asyncio
import json
import re
import threading
import time
from collections.abc import Callable
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from ..core.config import ModelRoles, ModelSettings
from .inference_client import InferenceClient, ModelUnavailable

Role = Literal["generator", "critic", "verifier"]
Schema = TypeVar("Schema", bound=BaseModel)


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class GenerationRequest(BaseModel):
    messages: list[Message]
    max_tokens: int = 700
    temperature: float = 0.0
    seed: int = 0
    # A JSON schema the reply must follow. Servers that support it constrain the output, others are asked.
    json_schema: dict[str, Any] | None = None

    @classmethod
    def ask(cls, system: str, user: str, **options: Any) -> GenerationRequest:
        return cls(messages=[Message(role="system", content=system), Message(role="user", content=user)], **options)


class GenerationResult(BaseModel):
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    seconds: float = 0
    finish_reason: str = "stop"

    @property
    def tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class ModelAdapter(Protocol):
    # Two roles with the same identity share their mistakes, so their agreement counts for less.
    identity: str

    async def generate(self, request: GenerationRequest) -> GenerationResult: ...

    async def check(self) -> str | None:
        """None if the model answers, else what is wrong."""

    async def close(self) -> None: ...


class OpenAIAdapter:
    """Any server with an OpenAI-compatible chat endpoint: llama.cpp, vLLM, Ollama, or a GENII server."""

    def __init__(self, settings: ModelSettings) -> None:
        self.settings = settings
        self.identity = settings.model
        self.client = InferenceClient(settings.base_url, settings.api_key_env, settings.timeout_seconds, settings.max_retries)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        body: dict[str, Any] = {
            "model": self.settings.model,
            "messages": [m.model_dump() for m in request.messages],
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "seed": request.seed,
            **self.settings.extra_body,
        }
        if request.json_schema:
            schema = {"name": "reply", "strict": True, "schema": request.json_schema}
            body["response_format"] = {"type": "json_schema", "json_schema": schema}
        started = time.monotonic()
        reply = await self.client.post("/chat/completions", body)
        choice = reply["choices"][0]
        usage = reply.get("usage") or {}
        text = choice["message"].get("content") or ""
        return GenerationResult(
            text=strip_thinking(text),
            model=self.identity,
            prompt_tokens=usage.get("prompt_tokens") or _estimate("".join(m.content for m in request.messages)),
            completion_tokens=usage.get("completion_tokens") or _estimate(text),
            seconds=time.monotonic() - started,
            finish_reason=choice.get("finish_reason") or "stop",
        )

    async def check(self) -> str | None:
        try:
            await self.client.get("/models")
        except ModelUnavailable as error:
            return str(error)
        return None

    async def close(self) -> None:
        await self.client.close()


class TransformersAdapter:
    """A model in this process, through PyTorch and Transformers. One request at a time."""

    def __init__(self, settings: ModelSettings) -> None:
        if not settings.path:
            raise ValueError("models: the transformers backend needs `path`, a folder or a model name")
        self.settings = settings
        self.identity = settings.gguf_file or settings.path
        self._lock = threading.Lock()
        self._loaded: tuple[Any, Any] | None = None

    def _load(self) -> tuple[Any, Any]:
        if self._loaded is None:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            assert self.settings.path
            options: dict[str, Any] = {"gguf_file": self.settings.gguf_file} if self.settings.gguf_file else {}
            device = self.settings.device
            if device == "auto":
                device = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
            tokenizer = AutoTokenizer.from_pretrained(self.settings.path, **options)
            dtype = torch.float32 if device == "cpu" else "auto"
            model = AutoModelForCausalLM.from_pretrained(self.settings.path, dtype=dtype, **options)
            self._loaded = tokenizer, model.to(device).eval()
        return self._loaded

    def _generate(self, request: GenerationRequest, stop: threading.Event) -> GenerationResult:
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        class Stop(StoppingCriteria):
            def __call__(self, input_ids: Any, scores: Any, **_: Any) -> Any:
                return torch.full((input_ids.shape[0],), stop.is_set(), device=input_ids.device)

        with self._lock:
            started = time.monotonic()
            tokenizer, model = self._load()
            messages = [m.model_dump() for m in request.messages]
            if request.json_schema:
                messages[-1]["content"] += _schema_request(request.json_schema)
            template = self.settings.extra_body.get("chat_template_kwargs", {})
            inputs = tokenizer.apply_chat_template(
                messages, add_generation_prompt=True, return_tensors="pt", return_dict=True, **template
            ).to(model.device)
            torch.manual_seed(request.seed)
            sampling = {"temperature": request.temperature} if request.temperature > 0 else {}
            with torch.inference_mode():
                output = model.generate(
                    **inputs, max_new_tokens=request.max_tokens, do_sample=request.temperature > 0,
                    stopping_criteria=StoppingCriteriaList([Stop()]),
                    pad_token_id=tokenizer.pad_token_id or tokenizer.eos_token_id, **sampling,
                )  # fmt: skip
            prompt = inputs["input_ids"].shape[1]
            produced = output[0][prompt:]
            return GenerationResult(
                text=strip_thinking(tokenizer.decode(produced, skip_special_tokens=True)),
                model=self.identity,
                prompt_tokens=prompt,
                completion_tokens=len(produced),
                seconds=time.monotonic() - started,
                finish_reason="length" if len(produced) >= request.max_tokens else "stop",
            )

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        stop = threading.Event()
        try:
            return await asyncio.to_thread(self._generate, request, stop)
        finally:
            stop.set()

    async def check(self) -> str | None:
        try:
            await asyncio.to_thread(self._load)
        except (OSError, ValueError, ImportError, RuntimeError) as error:
            return f"The model at {self.settings.path} cannot be loaded: {error}"
        return None

    async def close(self) -> None:
        self._loaded = None


class ScriptedAdapter:
    """Replies from a function. For tests: it makes a known mistake at a known moment."""

    def __init__(self, reply: Callable[[GenerationRequest], str], identity: str = "scripted") -> None:
        self.reply = reply
        self.identity = identity
        self.requests: list[GenerationRequest] = []

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        self.requests.append(request)
        await asyncio.sleep(0)
        text = self.reply(request)
        prompt = "".join(m.content for m in request.messages)
        return GenerationResult(text=text, model=self.identity, prompt_tokens=_estimate(prompt), completion_tokens=_estimate(text))

    async def check(self) -> str | None:
        return None

    async def close(self) -> None:
        return None


def build_adapter(settings: ModelSettings) -> ModelAdapter:
    return OpenAIAdapter(settings) if settings.backend == "openai" else TransformersAdapter(settings)


class ModelRegistry:
    """The model behind each role. A role without a model of its own uses the generator's."""

    def __init__(self, adapters: dict[str, ModelAdapter]) -> None:
        if "generator" not in adapters:
            raise ValueError("a generator model is required")
        self.adapters = adapters

    @classmethod
    def from_settings(cls, roles: ModelRoles) -> ModelRegistry:
        built: dict[str, ModelAdapter] = {}
        adapters: dict[str, ModelAdapter] = {}
        for role in ("generator", "critic", "verifier"):
            settings = getattr(roles, role) or roles.generator
            key = settings.model_dump_json()
            if key not in built:
                built[key] = build_adapter(settings)
            adapters[role] = built[key]
        return cls(adapters)

    def get(self, role: str) -> ModelAdapter:
        return self.adapters.get(role) or self.adapters["generator"]

    def independent(self, a: str, b: str) -> bool:
        return self.get(a).identity != self.get(b).identity

    async def check(self) -> dict[str, str | None]:
        """For each distinct model, None or what is wrong with it."""
        distinct = {a.identity: a for a in self.adapters.values()}
        states = await asyncio.gather(*[a.check() for a in distinct.values()])
        return dict(zip(distinct, states, strict=True))

    async def close(self) -> None:
        for adapter in {id(a): a for a in self.adapters.values()}.values():
            await adapter.close()


def strip_thinking(text: str) -> str:
    return re.sub(r"<think>.*?(?:</think>|\Z)", "", text, flags=re.S).strip()


def _estimate(text: str) -> int:
    return max(1, len(text) // 4)


def _schema_request(schema: dict[str, Any]) -> str:
    return f"\n\nReply with one JSON object that follows this schema, and nothing else:\n{json.dumps(schema)}"


def parse_reply(text: str, schema: type[Schema]) -> Schema | None:
    """The object in a reply. None if there is none that fits; a caller must treat that as no answer."""
    text = strip_thinking(text)
    candidates = [text, *re.findall(r"```(?:json)?\s*(.*?)```", text, re.S)]
    start, end = text.find("{"), text.rfind("}")
    if 0 <= start < end:
        candidates.append(text[start : end + 1])
    for candidate in candidates:
        try:
            return schema.model_validate_json(candidate.strip())
        except ValidationError:
            continue
    return None


def reply_schema(schema: type[BaseModel]) -> dict[str, Any]:
    """The JSON schema with references resolved, since not every server follows `$ref`."""
    root = schema.model_json_schema()
    definitions = root.pop("$defs", {})

    def resolve(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return resolve(definitions[node["$ref"].rsplit("/", 1)[-1]])
            # Keywords only: a property may itself be called `title` or `description`.
            drop = {k for k in ("title", "default", "description") if not isinstance(node.get(k), dict)}
            return {k: resolve(v) for k, v in node.items() if k not in drop}
        return [resolve(v) for v in node] if isinstance(node, list) else node

    resolved = resolve(root)

    def close(node: Any) -> Any:
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["required"] = list(node["properties"])
                node["additionalProperties"] = False
            for value in node.values():
                close(value)
        elif isinstance(node, list):
            for value in node:
                close(value)
        return node

    return close(resolved)
