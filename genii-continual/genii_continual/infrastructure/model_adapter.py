"""Model adapters: one interface over the models GENII-CONTINUAL can train and evaluate.

* ``GeniiSpecialistAdapter`` - a byte-level decoder-only transformer trained here. It supports dense or
  mixture-of-experts feed-forward blocks, full, local or strided (sparse) causal attention, gradient checkpointing
  and LoRA adapters. It is the specialist model the continual engine updates every cycle.
* ``HuggingFaceAdapter`` - any causal language model loadable by Hugging Face Transformers (GENII base model
  weights exported in that format, Llama/Mistral/GPT-2 style models, MoE models such as Mixtral). Large models
  are updated through LoRA rather than full retraining.
* ``GeniiRemoteAdapter`` - the GENII platform over HTTP (``POST {"operation", "payload"}``), for a foundation model
  hosted elsewhere: training batches are sent as fine-tuning jobs and evaluation uses remote scoring.

All local adapters expose the same tensors-in, losses-out interface so the learning strategies (replay, EWC, LwF,
distillation, LoRA, curriculum) work with any of them.
"""

from __future__ import annotations

import copy
import io
import math
import os
from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
from torch.utils.checkpoint import checkpoint

from ..common.hashing import sha256_bytes

# ------------------------------------------------------------------------------------------------ tokenisation

PAD, BOS, EOS, SEP = 256, 257, 258, 259
BYTE_VOCAB = 260


class ByteTokenizer:
    """UTF-8 bytes plus four special tokens. The vocabulary never grows, so continual learning on new domains never
    needs to resize embeddings."""

    vocab_size = BYTE_VOCAB
    pad_id, bos_id, eos_id, sep_id = PAD, BOS, EOS, SEP

    def encode(self, text: str) -> list[int]:
        return list(text.encode("utf-8"))

    def decode(self, ids: Sequence[int]) -> str:
        return bytes(i for i in ids if 0 <= i < 256).decode("utf-8", errors="replace")


@dataclass
class EncodedBatch:
    input_ids: torch.Tensor  # [B, T]
    targets: torch.Tensor  # [B, T] next-token targets, PAD where ignored
    loss_mask: torch.Tensor  # [B, T] float, 1 where the target counts


def encode_examples(tokenizer: Any, prompts: Sequence[str], completions: Sequence[str], context: int,
                    device: torch.device | str = "cpu") -> EncodedBatch:
    """Encode (prompt, completion) pairs. Loss covers the completion tokens (and EOS); with an empty prompt the
    whole text is the completion, i.e. ordinary self-supervised language modelling."""
    rows: list[list[int]] = []
    masks: list[list[float]] = []
    for prompt, completion in zip(prompts, completions):
        p = tokenizer.encode(prompt) if prompt else []
        c = tokenizer.encode(completion) + [tokenizer.eos_id]
        seq = [tokenizer.bos_id] + p + ([tokenizer.sep_id] if prompt else []) + c
        mask = [0.0] * (1 + len(p) + (1 if prompt else 0)) + [1.0] * len(c)
        if len(seq) > context + 1:
            # keep the end of the prompt and as much of the completion as fits
            overflow = len(seq) - (context + 1)
            cut_prompt = min(overflow, len(p))
            seq = seq[:1] + seq[1 + cut_prompt:]
            mask = mask[:1] + mask[1 + cut_prompt:]
            seq, mask = seq[: context + 1], mask[: context + 1]
        rows.append(seq)
        masks.append(mask)
    width = max(len(r) for r in rows) - 1
    width = max(width, 1)
    ids = torch.full((len(rows), width), tokenizer.pad_id, dtype=torch.long)
    tgt = torch.full((len(rows), width), tokenizer.pad_id, dtype=torch.long)
    lm = torch.zeros((len(rows), width), dtype=torch.float32)
    for i, (seq, mask) in enumerate(zip(rows, masks)):
        n = len(seq) - 1
        if n <= 0:
            continue
        ids[i, :n] = torch.tensor(seq[:-1])
        tgt[i, :n] = torch.tensor(seq[1:])
        lm[i, :n] = torch.tensor(mask[1:])
    return EncodedBatch(ids.to(device), tgt.to(device), lm.to(device))


# ------------------------------------------------------------------------------------------------ LoRA

class LoRALinear(nn.Module):
    """Low-rank adapter around a frozen linear map: y = W x + (alpha / r) B A x. B starts at zero, so wrapping a
    model does not change its outputs. Works with ``nn.Linear`` and Transformers' ``Conv1D`` (weight stored
    transposed)."""

    def __init__(self, base: nn.Module, rank: int = 8, alpha: float = 16.0) -> None:
        super().__init__()
        self.base = base
        self.transposed = not isinstance(base, nn.Linear)
        weight = base.weight
        in_features, out_features = (weight.shape[0], weight.shape[1]) if self.transposed else (weight.shape[1],
                                                                                              weight.shape[0])
        self.rank = rank
        self.scale = alpha / rank
        self.lora_a = nn.Parameter(torch.randn(rank, in_features, device=weight.device) / math.sqrt(in_features))
        self.lora_b = nn.Parameter(torch.zeros(out_features, rank, device=weight.device))
        for p in self.base.parameters():
            p.requires_grad_(False)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.base(x) + (x @ self.lora_a.T @ self.lora_b.T) * self.scale

    @torch.no_grad()
    def merged_base(self) -> nn.Module:
        delta = (self.lora_b @ self.lora_a) * self.scale
        if self.transposed:
            self.base.weight += delta.T
        else:
            self.base.weight += delta
        for p in self.base.parameters():
            p.requires_grad_(True)
        return self.base


def inject_lora(model: nn.Module, targets: Sequence[str], rank: int, alpha: float) -> int:
    """Wrap every linear layer whose name ends with one of ``targets``; returns the number wrapped."""
    wrapped = 0
    for name, module in list(model.named_modules()):
        for child_name, child in list(module.named_children()):
            if isinstance(child, LoRALinear):
                continue
            full = f"{name}.{child_name}" if name else child_name
            is_linear = isinstance(child, nn.Linear) or type(child).__name__ == "Conv1D"
            if is_linear and any(full.endswith(t) for t in targets):
                setattr(module, child_name, LoRALinear(child, rank, alpha))
                wrapped += 1
    return wrapped


def merge_lora(model: nn.Module) -> int:
    merged = 0
    for name, module in list(model.named_modules()):
        for child_name, child in list(module.named_children()):
            if isinstance(child, LoRALinear):
                setattr(module, child_name, child.merged_base())
                merged += 1
    return merged


def has_lora(model: nn.Module) -> bool:
    return any(isinstance(m, LoRALinear) for m in model.modules())


# ------------------------------------------------------------------------------------------------ transformer

class CausalSelfAttention(nn.Module):
    def __init__(self, d_model: int, n_heads: int, dropout: float, attention: str, window: int) -> None:
        super().__init__()
        assert d_model % n_heads == 0
        self.n_heads = n_heads
        self.qkv = nn.Linear(d_model, 3 * d_model)
        self.out = nn.Linear(d_model, d_model)
        self.dropout = dropout
        self.attention = attention
        self.window = window
        self._mask_cache: dict[tuple[int, str], torch.Tensor] = {}

    def _mask(self, t: int, device: torch.device) -> torch.Tensor | None:
        if self.attention == "full":
            return None
        key = (t, str(device))
        if key not in self._mask_cache:
            i = torch.arange(t, device=device)[:, None]
            j = torch.arange(t, device=device)[None, :]
            causal = j <= i
            if self.attention == "local":
                allowed = causal & (i - j < self.window)
            else:  # strided: local window plus every window-th position (Child et al., 2019)
                allowed = causal & ((i - j < self.window) | ((j % self.window) == self.window - 1))
            self._mask_cache[key] = allowed
        return self._mask_cache[key]

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, t, d = x.shape
        q, k, v = self.qkv(x).split(d, dim=2)
        q = q.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        k = k.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        v = v.view(b, t, self.n_heads, d // self.n_heads).transpose(1, 2)
        mask = self._mask(t, x.device)
        drop = self.dropout if self.training else 0.0
        if mask is None:
            y = F.scaled_dot_product_attention(q, k, v, is_causal=True, dropout_p=drop)
        else:
            y = F.scaled_dot_product_attention(q, k, v, attn_mask=mask, dropout_p=drop)
        return self.out(y.transpose(1, 2).contiguous().view(b, t, d))


class FeedForward(nn.Module):
    def __init__(self, d_model: int, d_ff: int, dropout: float) -> None:
        super().__init__()
        self.up = nn.Linear(d_model, d_ff)
        self.down = nn.Linear(d_ff, d_model)
        self.drop = nn.Dropout(dropout)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.drop(self.down(F.gelu(self.up(x))))


class MoEFeedForward(nn.Module):
    """Top-k routed mixture of experts with the Switch-Transformer load-balancing loss."""

    def __init__(self, d_model: int, d_ff: int, n_experts: int, top_k: int, dropout: float) -> None:
        super().__init__()
        self.router = nn.Linear(d_model, n_experts, bias=False)
        self.experts = nn.ModuleList(FeedForward(d_model, d_ff, dropout) for _ in range(n_experts))
        self.top_k = min(top_k, n_experts)
        self.n_experts = n_experts
        self.aux_loss = torch.tensor(0.0)
        self.last_load = torch.zeros(n_experts)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        b, t, d = x.shape
        flat = x.reshape(-1, d)
        probs = F.softmax(self.router(flat), dim=-1)
        weights, chosen = probs.topk(self.top_k, dim=-1)
        weights = weights / weights.sum(dim=-1, keepdim=True)
        out = torch.zeros_like(flat)
        for e, expert in enumerate(self.experts):
            hit = chosen == e
            rows = hit.any(dim=-1).nonzero(as_tuple=True)[0]
            if rows.numel() == 0:
                continue
            w = (weights * hit).sum(dim=-1)[rows].unsqueeze(-1)
            out.index_add_(0, rows, expert(flat[rows]) * w)
        load = F.one_hot(chosen[:, 0], self.n_experts).float().mean(dim=0)
        importance = probs.mean(dim=0)
        self.aux_loss = self.n_experts * torch.sum(load * importance)
        self.last_load = load.detach()
        return out.view(b, t, d)


class Block(nn.Module):
    def __init__(self, d_model: int, n_heads: int, d_ff: int, dropout: float, attention: str, window: int,
                 moe_experts: int, moe_top_k: int) -> None:
        super().__init__()
        self.ln1 = nn.LayerNorm(d_model)
        self.attn = CausalSelfAttention(d_model, n_heads, dropout, attention, window)
        self.ln2 = nn.LayerNorm(d_model)
        self.ff: nn.Module = (MoEFeedForward(d_model, d_ff, moe_experts, moe_top_k, dropout) if moe_experts > 0
                              else FeedForward(d_model, d_ff, dropout))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        x = x + self.attn(self.ln1(x))
        return x + self.ff(self.ln2(x))


class GeniiTransformerLM(nn.Module):
    def __init__(self, vocab_size: int = BYTE_VOCAB, d_model: int = 128, n_layers: int = 3, n_heads: int = 4,
                 d_ff: int = 384, context: int = 128, dropout: float = 0.05, moe_experts: int = 0,
                 moe_top_k: int = 2, attention: str = "full", attention_window: int = 32) -> None:
        super().__init__()
        self.context = context
        self.tok = nn.Embedding(vocab_size, d_model)
        self.pos = nn.Embedding(context + 1, d_model)
        self.drop = nn.Dropout(dropout)
        self.blocks = nn.ModuleList(
            Block(d_model, n_heads, d_ff, dropout, attention, attention_window, moe_experts, moe_top_k)
            for _ in range(n_layers)
        )
        self.ln = nn.LayerNorm(d_model)
        self.head = nn.Linear(d_model, vocab_size, bias=False)
        self.head.weight = self.tok.weight
        self.gradient_checkpointing = False
        self.apply(self._init)

    @staticmethod
    def _init(module: nn.Module) -> None:
        if isinstance(module, nn.Linear):
            nn.init.normal_(module.weight, std=0.02)
            if module.bias is not None:
                nn.init.zeros_(module.bias)
        elif isinstance(module, nn.Embedding):
            nn.init.normal_(module.weight, std=0.02)

    def forward(self, ids: torch.Tensor) -> torch.Tensor:
        t = ids.shape[1]
        pos = torch.arange(t, device=ids.device)
        x = self.drop(self.tok(ids) + self.pos(pos)[None])
        for block in self.blocks:
            if self.gradient_checkpointing and self.training:
                x = checkpoint(block, x, use_reentrant=False)
            else:
                x = block(x)
        return self.head(self.ln(x))

    def aux_loss(self) -> torch.Tensor:
        losses = [b.ff.aux_loss for b in self.blocks if isinstance(b.ff, MoEFeedForward)]
        return torch.stack(losses).mean() if losses else torch.tensor(0.0)

    def expert_load(self) -> list[list[float]]:
        return [b.ff.last_load.tolist() for b in self.blocks if isinstance(b.ff, MoEFeedForward)]


# ------------------------------------------------------------------------------------------------ adapters

class ModelAdapter(ABC):
    """What the continual learning engine needs from a model."""

    name: str = "model"
    capabilities: frozenset[str] = frozenset()

    def describe(self) -> dict[str, Any]:
        return {"adapter": self.name, "capabilities": sorted(self.capabilities)}


class LocalModelAdapter(ModelAdapter):
    capabilities = frozenset({"train", "score", "generate", "lora", "logits"})

    def __init__(self, module: nn.Module, tokenizer: Any, context: int, device: str | None = None) -> None:
        self.module = module
        self.tokenizer = tokenizer
        self.context = context
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.module.to(self.device)

    # -- parameters
    def parameters(self) -> list[nn.Parameter]:
        return list(self.module.parameters())

    def trainable_parameters(self) -> list[nn.Parameter]:
        return [p for p in self.module.parameters() if p.requires_grad]

    def named_trainable(self) -> list[tuple[str, nn.Parameter]]:
        return [(n, p) for n, p in self.module.named_parameters() if p.requires_grad]

    def n_parameters(self) -> int:
        return sum(p.numel() for p in self.module.parameters())

    def n_trainable(self) -> int:
        return sum(p.numel() for p in self.trainable_parameters())

    def train(self) -> None:
        self.module.train()

    def eval(self) -> None:
        self.module.eval()

    # -- forward
    def encode(self, prompts: Sequence[str], completions: Sequence[str]) -> EncodedBatch:
        return encode_examples(self.tokenizer, prompts, completions, self.context, self.device)

    @abstractmethod
    def logits(self, input_ids: torch.Tensor) -> torch.Tensor: ...

    def aux_loss(self) -> torch.Tensor:
        return torch.tensor(0.0, device=self.device)

    def per_example_loss(self, batch: EncodedBatch, logits: torch.Tensor | None = None) -> torch.Tensor:
        """Mean next-token NLL over the masked positions of each example: shape [B]."""
        logits = self.logits(batch.input_ids) if logits is None else logits
        nll = F.cross_entropy(logits.reshape(-1, logits.shape[-1]).float(), batch.targets.reshape(-1),
                              reduction="none", ignore_index=self.tokenizer.pad_id).view(batch.targets.shape)
        denom = batch.loss_mask.sum(dim=1).clamp_min(1.0)
        return (nll * batch.loss_mask).sum(dim=1) / denom

    @torch.no_grad()
    def score(self, prompts: Sequence[str], completions: Sequence[str], batch_size: int = 64) -> np.ndarray:
        """Mean log-likelihood per completion token of each completion given its prompt."""
        was_training = self.module.training
        self.module.eval()
        out: list[np.ndarray] = []
        for start in range(0, len(prompts), batch_size):
            batch = self.encode(prompts[start:start + batch_size], completions[start:start + batch_size])
            out.append((-self.per_example_loss(batch)).float().cpu().numpy())
        if was_training:
            self.module.train()
        return np.concatenate(out) if out else np.zeros(0)

    @torch.no_grad()
    def generate(self, prompt: str, max_new_tokens: int = 64, temperature: float = 0.8, top_k: int = 40,
                 seed: int | None = None, stop_at_eos: bool = True) -> str:
        was_training = self.module.training
        self.module.eval()
        generator = torch.Generator(device="cpu")
        if seed is not None:
            generator.manual_seed(seed)
        ids = [self.tokenizer.bos_id] + self.tokenizer.encode(prompt)
        produced: list[int] = []
        for _ in range(max_new_tokens):
            window = torch.tensor([ids[-self.context:]], device=self.device)
            logits = self.logits(window)[0, -1].float().cpu() / max(temperature, 1e-4)
            if top_k:
                kth = torch.topk(logits, min(top_k, logits.numel())).values[-1]
                logits[logits < kth] = -float("inf")
            nxt = int(torch.multinomial(F.softmax(logits, dim=-1), 1, generator=generator))
            if stop_at_eos and nxt == self.tokenizer.eos_id:
                break
            ids.append(nxt)
            produced.append(nxt)
        if was_training:
            self.module.train()
        return self.tokenizer.decode(produced)

    # -- state
    def state_dict(self) -> dict[str, torch.Tensor]:
        return {k: v.detach().cpu().clone() for k, v in self.module.state_dict().items()}

    def load_state_dict(self, state: dict[str, torch.Tensor]) -> None:
        self.module.load_state_dict(state)

    def param_hash(self) -> str:
        buffer = io.BytesIO()
        for key, value in sorted(self.module.state_dict().items()):
            buffer.write(key.encode())
            buffer.write(value.detach().cpu().contiguous().numpy().tobytes())
        return sha256_bytes(buffer.getvalue())

    def clone(self) -> LocalModelAdapter:
        twin = copy.copy(self)
        twin.module = copy.deepcopy(self.module)
        return twin

    def frozen_copy(self) -> LocalModelAdapter:
        twin = self.clone()
        twin.module.eval()
        for p in twin.module.parameters():
            p.requires_grad_(False)
        return twin

    # -- parameter-efficient adaptation
    def lora_targets(self) -> list[str]:
        return ["qkv", "out", "up", "down"]

    def enable_lora(self, rank: int, alpha: float, targets: Sequence[str] | None = None) -> int:
        for p in self.module.parameters():
            p.requires_grad_(False)
        count = inject_lora(self.module, list(targets or self.lora_targets()), rank, alpha)
        self.module.to(self.device)
        return count

    def merge_lora(self) -> int:
        merged = merge_lora(self.module)
        for p in self.module.parameters():
            p.requires_grad_(True)
        return merged

    def has_lora(self) -> bool:
        return has_lora(self.module)

    def set_gradient_checkpointing(self, enabled: bool) -> None:
        if hasattr(self.module, "gradient_checkpointing"):
            self.module.gradient_checkpointing = enabled
        elif enabled and hasattr(self.module, "gradient_checkpointing_enable"):
            self.module.gradient_checkpointing_enable()


class GeniiSpecialistAdapter(LocalModelAdapter):
    name = "genii_specialist"

    def __init__(self, config: dict[str, Any] | None = None, device: str | None = None, seed: int = 0) -> None:
        cfg = {"d_model": 128, "n_layers": 3, "n_heads": 4, "d_ff": 384, "context": 128, "dropout": 0.05,
               "moe_experts": 0, "moe_top_k": 2, "attention": "full", "attention_window": 32}
        cfg.update({k: v for k, v in (config or {}).items() if k in cfg})
        self.config = cfg
        torch.manual_seed(seed)
        module = GeniiTransformerLM(**cfg)
        super().__init__(module, ByteTokenizer(), cfg["context"], device)

    def logits(self, input_ids: torch.Tensor) -> torch.Tensor:
        return self.module(input_ids)

    def aux_loss(self) -> torch.Tensor:
        return self.module.aux_loss().to(self.device)

    def describe(self) -> dict[str, Any]:
        return {**super().describe(), "config": self.config, "parameters": self.n_parameters(),
                "expert_load": self.module.expert_load()}


class HuggingFaceAdapter(LocalModelAdapter):
    """A Transformers causal LM. Give ``model_path`` (a local directory with weights and tokenizer) or, for tests and
    experiments, a ``config`` object to build an untrained model that uses the byte tokenizer."""

    name = "huggingface"

    def __init__(self, model_path: str | None = None, config: Any = None, lora_targets: Sequence[str] | None = None,
                 device: str | None = None, context: int = 256) -> None:
        from transformers import AutoModelForCausalLM, AutoTokenizer

        if model_path:
            module = AutoModelForCausalLM.from_pretrained(model_path)
            hf_tok = AutoTokenizer.from_pretrained(model_path)
            tokenizer: Any = _HFTokenizer(hf_tok)
            context = min(context, int(getattr(module.config, "max_position_embeddings", context) or context))
        elif config is not None:
            module = AutoModelForCausalLM.from_config(config)
            tokenizer = ByteTokenizer()
        else:
            raise ValueError("HuggingFaceAdapter needs model_path or config")
        self._targets = list(lora_targets or ["q_proj", "v_proj", "c_attn"])
        super().__init__(module, tokenizer, context, device)

    def logits(self, input_ids: torch.Tensor) -> torch.Tensor:
        attention = (input_ids != self.tokenizer.pad_id).long()
        return self.module(input_ids=input_ids, attention_mask=attention).logits

    def lora_targets(self) -> list[str]:
        return self._targets


class _HFTokenizer:
    def __init__(self, tok: Any) -> None:
        self.tok = tok
        self.vocab_size = len(tok)
        self.eos_id = tok.eos_token_id if tok.eos_token_id is not None else 0
        self.bos_id = tok.bos_token_id if tok.bos_token_id is not None else self.eos_id
        self.pad_id = tok.pad_token_id if tok.pad_token_id is not None else self.eos_id
        self.sep_id = tok.sep_token_id if tok.sep_token_id is not None else self.eos_id

    def encode(self, text: str) -> list[int]:
        return list(self.tok.encode(text, add_special_tokens=False))

    def decode(self, ids: Sequence[int]) -> str:
        return self.tok.decode(list(ids), skip_special_tokens=True)


class GeniiRemoteAdapter(ModelAdapter):  # pragma: no cover - needs a GENII platform endpoint
    """GENII foundation model hosted by the GENII platform. Contract: ``POST url`` with
    ``{"operation": op, "payload": {...}}`` and a bearer token, answering JSON ``{"ok": true, "result": ...}``.

    Operations used: ``score`` {prompts, completions} -> [float]; ``generate`` {prompt, max_new_tokens,
    temperature} -> text; ``fine_tune`` {examples: [{prompt, completion, origin, weight}], method: "lora",
    params} -> {job_id, model_version}; ``describe`` {} -> {...}.
    """

    name = "genii_remote"
    capabilities = frozenset({"score", "generate", "remote_train"})

    def __init__(self, url: str, token_env: str = "GENII_PLATFORM_TOKEN", timeout: float = 120.0) -> None:
        import httpx

        self.url = url
        token = os.environ.get(token_env)
        if token and not (url.startswith("https://") or "127.0.0.1" in url or "localhost" in url):
            raise ValueError("refusing to send the GENII token over plain HTTP to a remote host")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.client = httpx.Client(timeout=timeout, headers=headers)

    def _call(self, operation: str, payload: dict[str, Any]) -> Any:
        response = self.client.post(self.url, json={"operation": operation, "payload": payload})
        response.raise_for_status()
        body = response.json()
        if not body.get("ok", False):
            raise RuntimeError(f"GENII platform error for {operation}: {body.get('error')}")
        return body.get("result")

    def score(self, prompts: Sequence[str], completions: Sequence[str], batch_size: int = 64) -> np.ndarray:
        out: list[float] = []
        for start in range(0, len(prompts), batch_size):
            out.extend(self._call("score", {"prompts": list(prompts[start:start + batch_size]),
                                            "completions": list(completions[start:start + batch_size])}))
        return np.asarray(out, dtype=np.float32)

    def generate(self, prompt: str, max_new_tokens: int = 64, temperature: float = 0.8, **_: Any) -> str:
        return str(self._call("generate", {"prompt": prompt, "max_new_tokens": max_new_tokens,
                                           "temperature": temperature}))

    def fine_tune(self, examples: list[dict[str, Any]], method: str = "lora", **params: Any) -> dict[str, Any]:
        return dict(self._call("fine_tune", {"examples": examples, "method": method, "params": params}))

    def describe(self) -> dict[str, Any]:
        return {**super().describe(), "url": self.url, "remote": self._call("describe", {})}


def make_model(settings, device: str | None = None) -> ModelAdapter:  # noqa: ANN001
    cfg = settings.learning.model
    if cfg.adapter == "huggingface":
        if not cfg.hf_model_path:
            raise ValueError("learning.model.hf_model_path is required for the huggingface adapter")
        return HuggingFaceAdapter(cfg.hf_model_path, lora_targets=cfg.hf_lora_targets, device=device,
                                  context=cfg.context)
    if cfg.adapter == "genii_remote":
        if not cfg.remote_url:
            raise ValueError("learning.model.remote_url is required for the genii_remote adapter")
        return GeniiRemoteAdapter(cfg.remote_url, cfg.remote_token_env)
    return GeniiSpecialistAdapter(cfg.model_dump(), device=device, seed=settings.seed)
