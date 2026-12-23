"""A model inside the process: a tiny one with random weights, so the test needs no download. Its text is nonsense; the
limits, counts and cancellation around it are not."""

from __future__ import annotations

import asyncio
import time

import pytest

from genii_recursive.core.config import ModelSettings
from genii_recursive.infrastructure.model_adapter import GenerationRequest, TransformersAdapter

torch = pytest.importorskip("torch")
transformers = pytest.importorskip("transformers")

TEMPLATE = "{% for m in messages %}{{ m['role'] }} {{ m['content'] }} {% endfor %}{% if add_generation_prompt %}assistant {% endif %}"


@pytest.fixture(scope="module")
def folder(tmp_path_factory) -> str:
    from tokenizers import Tokenizer, models, pre_tokenizers

    words = ["<unk>", "<end>", "system", "user", "assistant", "add", "one", "and", "two", *(f"w{i}" for i in range(55))]
    tokenizer = Tokenizer(models.WordLevel({w: i for i, w in enumerate(words)}, unk_token="<unk>"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    fast = transformers.PreTrainedTokenizerFast(tokenizer_object=tokenizer, unk_token="<unk>", eos_token="<end>")
    fast.chat_template = TEMPLATE
    torch.manual_seed(0)
    config = transformers.LlamaConfig(
        vocab_size=64, hidden_size=32, intermediate_size=64, num_hidden_layers=2, num_attention_heads=2, max_position_embeddings=8192,
        eos_token_id=None, bos_token_id=None,
    )  # fmt: skip
    path = str(tmp_path_factory.mktemp("tiny"))
    fast.save_pretrained(path)
    transformers.LlamaForCausalLM(config).save_pretrained(path)
    return path


@pytest.fixture
def adapter(folder) -> TransformersAdapter:
    return TransformersAdapter(ModelSettings(backend="transformers", path=folder, device="cpu"))


async def test_it_generates_within_the_limit_and_counts(adapter):
    request = GenerationRequest.ask("add", "one and two", max_tokens=12)
    first = await adapter.generate(request)
    assert first.completion_tokens == 12
    assert first.prompt_tokens == 7
    assert first.text
    # Without sampling, the same question has the same answer.
    assert (await adapter.generate(request)).text == first.text


async def test_a_cancelled_request_stops_the_model(adapter):
    await adapter.generate(GenerationRequest.ask("add", "one", max_tokens=1))
    task = asyncio.create_task(adapter.generate(GenerationRequest.ask("add", "one", max_tokens=8000)))
    await asyncio.sleep(0.3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    # The next request does not have to wait for the 8000 tokens of the one that was given up.
    started = time.monotonic()
    await adapter.generate(GenerationRequest.ask("add", "one", max_tokens=1))
    assert time.monotonic() - started < 3
