"""Synthetic data generators.

Everything produced here is labelled ``origin = "synthetic"`` with its generator, parameters, seed and source, is
stored separately from source data (``synthetic/<batch>.json``), and must pass quality control before any of it
is used for training (and then only up to ``synthetic.max_training_fraction``). Synthetic rows never become
knowledge-graph facts and never enter evaluation sets.

Tabular generators work on the numeric columns (in their original units) plus categorical columns:

* ``copula``     – Gaussian copula: empirical marginals, correlation of normal scores (Nelsen, 2006); categorical
                   columns are sampled conditionally on the nearest real row in normal-score space.
* ``vae``        – variational autoencoder on standardised values, sampled from the prior.
* ``gan``        – Wasserstein GAN with gradient penalty (Gulrajani et al., 2017), MLP generator and critic.
* ``diffusion``  – denoising diffusion probabilistic model (Ho et al., 2020) with an MLP noise predictor.
* ``stat_sim``   – smoothed bootstrap (kernel density sampling with Silverman bandwidth).
* ``agent_based``– time series: each variable is an agent whose next value depends on its own lags and on the lags
                   of the agents that influence it (discovered causal / Granger edges, else significant lagged
                   correlations); fitted by least squares and simulated forward with resampled residuals. Supports
                   interventions (``intervene={"heater_power_kw": +10%}``) for hypothesis exploration.

Text and knowledge generators:

* ``programmatic`` – deterministic derivations from *established* facts: unit conversions, alternative surface
                     forms (templates) and inverse relations. Derived, not invented.
* ``transformer``  – samples from the language model itself, prompted with real record prefixes; quality control
                     rejects anything asserting facts the graph does not support.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np
import pyarrow as pa
import torch
import torch.nn as nn
from scipy import stats

from ..common import units
from ..common.hashing import stable_seed
from ..common.ids import new_id
from ..common.logging import get_logger

log = get_logger("synthetic.generator")

INVERSE_RELATIONS = {"composed_of": "component_of", "part_of": "has_part", "contains": "contained_in",
                     "causes": "caused_by", "discovered_by": "discovered", "used_for": "uses"}
FACT_TEMPLATES = [
    "The {relation} of {subject} is {object}.",
    "{subject} has a {relation} of {object}.",
    "For {subject}, the {relation} is {object}.",
]


@dataclass
class SyntheticBatch:
    id: str
    generator: str
    kind: str  # table | examples
    source_dataset_id: str | None
    rows: list[dict[str, Any]] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    params: dict[str, Any] = field(default_factory=dict)
    seed: int = 0
    seconds: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        out["origin"] = "synthetic"
        return out


# ------------------------------------------------------------------------------------------------ table helpers

@dataclass
class TableView:
    numeric: np.ndarray  # [n, d] in original units, NaN allowed
    numeric_names: list[str]
    categorical: dict[str, list[str]]
    time_column: str | None = None
    entity_columns: list[str] = field(default_factory=list)

    @property
    def complete(self) -> np.ndarray:
        if self.numeric.size == 0:
            return self.numeric
        return self.numeric[~np.isnan(self.numeric).any(axis=1)]


def table_view(table: pa.Table, schema: Any, max_rows: int = 20000, max_levels: int = 50) -> TableView:
    names, cols = [], []
    cats: dict[str, list[str]] = {}
    entities: list[str] = []
    for f in schema.fields:
        if f.name.startswith("_") or f.name not in table.column_names or f.role == "identifier":
            continue
        if f.semantic_type in {"integer", "float"}:
            values = table.column(f.name).to_pylist()[:max_rows]
            cols.append(np.array([np.nan if v is None else float(v) for v in values], dtype=np.float64))
            names.append(f.name)
        elif f.semantic_type in {"categorical", "boolean", "text", "identifier"} and f.role != "metadata":
            values = [str(v) for v in table.column(f.name).to_pylist()[:max_rows]]
            if len(set(values)) > 0.5 * max(1, len(values)) and len(values) >= 5:
                entities.append(f.name)  # names an entity per row: never copied into synthetic rows
            elif f.semantic_type in {"categorical", "boolean"} and f.n_unique <= max_levels:
                cats[f.name] = values
    matrix = np.stack(cols, axis=1) if cols else np.zeros((min(table.num_rows, max_rows), 0))
    return TableView(matrix, names, cats, schema.timestamp_column, entities)


def _rows(matrix: np.ndarray, names: list[str], cats: dict[str, list[str]] | None = None,
          integer_columns: set[str] | None = None) -> list[dict[str, Any]]:
    out = []
    integer_columns = integer_columns or set()
    for i in range(len(matrix)):
        row: dict[str, Any] = {}
        for j, n in enumerate(names):
            v = float(matrix[i, j])
            row[n] = int(round(v)) if n in integer_columns else round(v, 6)
        for c, values in (cats or {}).items():
            row[c] = values[i]
        out.append(row)
    return out


class _Standardiser:
    def __init__(self, x: np.ndarray) -> None:
        self.mean = x.mean(axis=0)
        self.std = x.std(axis=0) + 1e-9
        self.lo, self.hi = x.min(axis=0), x.max(axis=0)

    def fwd(self, x: np.ndarray) -> np.ndarray:
        return (x - self.mean) / self.std

    def inv(self, z: np.ndarray, clip: bool = True) -> np.ndarray:
        x = z * self.std + self.mean
        if clip:  # keep samples inside a margin of the observed range (physically implausible values are QC'd too)
            span = self.hi - self.lo
            x = np.clip(x, self.lo - 0.1 * span, self.hi + 0.1 * span)
        return x


def _sample_categories(view: TableView, synth_numeric: np.ndarray, real: np.ndarray, rng: np.random.Generator,
                       real_index: np.ndarray | None = None) -> dict[str, list[str]]:
    """Categorical values for synthetic rows: copied from the nearest real row in standardised numeric space (keeps
    the dependence between categories and numbers); unconditional frequencies when there are no numbers."""
    if not view.categorical:
        return {}
    n = len(synth_numeric)
    if real.size and synth_numeric.size:
        st = _Standardiser(real)
        a, b = st.fwd(synth_numeric), st.fwd(real)
        nearest = np.argmin(((a[:, None, :] - b[None, :, :]) ** 2).sum(-1), axis=1) if len(b) <= 4000 else \
            rng.integers(0, len(b), n)
        idx = real_index[nearest] if real_index is not None else nearest
    else:
        idx = rng.integers(0, len(next(iter(view.categorical.values()))), n)
    return {c: [values[i] for i in idx] for c, values in view.categorical.items()}


def _integer_columns(view: TableView) -> set[str]:
    out = set()
    for j, n in enumerate(view.numeric_names):
        col = view.numeric[:, j]
        col = col[~np.isnan(col)]
        if len(col) and np.all(np.equal(np.mod(col, 1), 0)):
            out.add(n)
    return out


def _complete_with_index(view: TableView) -> tuple[np.ndarray, np.ndarray]:
    mask = ~np.isnan(view.numeric).any(axis=1) if view.numeric.size else np.ones(len(view.numeric), bool)
    return view.numeric[mask], np.flatnonzero(mask)


# ------------------------------------------------------------------------------------------------ tabular

def gaussian_copula(view: TableView, n: int, seed: int = 0) -> list[dict[str, Any]]:
    real, index = _complete_with_index(view)
    rng = np.random.default_rng(seed)
    if len(real) < 5 or real.shape[1] == 0:
        return []
    ranks = (stats.rankdata(real, axis=0) - 0.5) / len(real)
    z = stats.norm.ppf(ranks)
    corr = np.corrcoef(z, rowvar=False) if real.shape[1] > 1 else np.ones((1, 1))
    corr = np.nan_to_num(corr, nan=0.0) + 1e-6 * np.eye(real.shape[1])
    samples = rng.multivariate_normal(np.zeros(real.shape[1]), corr, size=n)
    u = stats.norm.cdf(samples)
    synth = np.column_stack([np.quantile(real[:, j], u[:, j], method="linear") for j in range(real.shape[1])])
    cats = _sample_categories(view, synth, real, rng, index)
    return _rows(synth, view.numeric_names, cats, _integer_columns(view))


def smoothed_bootstrap(view: TableView, n: int, seed: int = 0) -> list[dict[str, Any]]:
    real, index = _complete_with_index(view)
    rng = np.random.default_rng(seed)
    if len(real) < 5 or real.shape[1] == 0:
        return []
    d = real.shape[1]
    bandwidth = (4 / (d + 2)) ** (1 / (d + 4)) * len(real) ** (-1 / (d + 4))  # Silverman
    picks = rng.integers(0, len(real), n)
    noise = rng.normal(size=(n, d)) * real.std(axis=0) * bandwidth
    synth = real[picks] + noise
    cats = {c: [values[index[i]] for i in picks] for c, values in view.categorical.items()}
    return _rows(synth, view.numeric_names, cats, _integer_columns(view))


class _MLP(nn.Sequential):
    def __init__(self, sizes: list[int], act: type[nn.Module] = nn.SiLU) -> None:
        layers: list[nn.Module] = []
        for i in range(len(sizes) - 1):
            layers.append(nn.Linear(sizes[i], sizes[i + 1]))
            if i < len(sizes) - 2:
                layers.append(act())
        super().__init__(*layers)


def vae_sample(view: TableView, n: int, seed: int = 0, epochs: int = 300) -> list[dict[str, Any]]:
    from ..compression.neural_compression import VariationalAutoencoder

    real, index = _complete_with_index(view)
    if len(real) < 20 or real.shape[1] == 0:
        return []
    torch.manual_seed(seed)
    st = _Standardiser(real)
    x = torch.tensor(st.fwd(real), dtype=torch.float32)
    model = VariationalAutoencoder(x.shape[1], max(2, min(8, x.shape[1])), hidden=64, beta=0.5)
    opt = torch.optim.Adam(model.parameters(), lr=3e-3)
    for _ in range(epochs):
        perm = torch.randperm(len(x))
        for start in range(0, len(x), 128):
            loss, _ = model.loss(x[perm[start:start + 128]])
            opt.zero_grad()
            loss.backward()
            opt.step()
    model.eval()
    with torch.no_grad():
        z = model.sample(n, torch.Generator().manual_seed(seed)).numpy()
    synth = st.inv(z)
    cats = _sample_categories(view, synth, real, np.random.default_rng(seed), index)
    return _rows(synth, view.numeric_names, cats, _integer_columns(view))


def wgan_gp_sample(view: TableView, n: int, seed: int = 0, steps: int = 1500, latent: int = 16) -> list[dict[str, Any]]:
    real, index = _complete_with_index(view)
    if len(real) < 20 or real.shape[1] == 0:
        return []
    torch.manual_seed(seed)
    st = _Standardiser(real)
    x = torch.tensor(st.fwd(real), dtype=torch.float32)
    d = x.shape[1]
    gen, critic = _MLP([latent, 64, 64, d]), _MLP([d, 64, 64, 1], nn.LeakyReLU)
    g_opt = torch.optim.Adam(gen.parameters(), lr=1e-3, betas=(0.5, 0.9))
    c_opt = torch.optim.Adam(critic.parameters(), lr=1e-3, betas=(0.5, 0.9))
    batch = min(128, len(x))
    for step in range(steps):
        for _ in range(5):
            real_b = x[torch.randint(0, len(x), (batch,))]
            fake = gen(torch.randn(batch, latent)).detach()
            eps = torch.rand(batch, 1)
            mix = (eps * real_b + (1 - eps) * fake).requires_grad_(True)
            grad = torch.autograd.grad(critic(mix).sum(), mix, create_graph=True)[0]
            gp = ((grad.norm(dim=1) - 1) ** 2).mean()
            c_loss = critic(fake).mean() - critic(real_b).mean() + 10 * gp
            c_opt.zero_grad()
            c_loss.backward()
            c_opt.step()
        g_loss = -critic(gen(torch.randn(batch, latent))).mean()
        g_opt.zero_grad()
        g_loss.backward()
        g_opt.step()
    with torch.no_grad():
        z = gen(torch.randn(n, latent, generator=torch.Generator().manual_seed(seed))).numpy()
    synth = st.inv(z)
    cats = _sample_categories(view, synth, real, np.random.default_rng(seed), index)
    return _rows(synth, view.numeric_names, cats, _integer_columns(view))


def diffusion_sample(view: TableView, n: int, seed: int = 0, timesteps: int = 100, steps: int = 3000) -> list[dict[str, Any]]:
    real, index = _complete_with_index(view)
    if len(real) < 20 or real.shape[1] == 0:
        return []
    torch.manual_seed(seed)
    st = _Standardiser(real)
    x = torch.tensor(st.fwd(real), dtype=torch.float32)
    d = x.shape[1]
    betas = torch.linspace(1e-4, 0.05, timesteps)
    alphas = 1 - betas
    abar = torch.cumprod(alphas, 0)
    net = _MLP([d + 16, 128, 128, d])

    def embed(t: torch.Tensor) -> torch.Tensor:
        freqs = torch.exp(torch.linspace(0, math.log(1000), 8))
        ang = t[:, None].float() * freqs[None, :] / timesteps
        return torch.cat([torch.sin(ang), torch.cos(ang)], dim=1)

    opt = torch.optim.Adam(net.parameters(), lr=2e-3)
    batch = min(256, len(x))
    for _ in range(steps):
        x0 = x[torch.randint(0, len(x), (batch,))]
        t = torch.randint(0, timesteps, (batch,))
        noise = torch.randn_like(x0)
        xt = abar[t].sqrt()[:, None] * x0 + (1 - abar[t]).sqrt()[:, None] * noise
        loss = ((net(torch.cat([xt, embed(t)], 1)) - noise) ** 2).mean()
        opt.zero_grad()
        loss.backward()
        opt.step()
    g = torch.Generator().manual_seed(seed)
    with torch.no_grad():
        xt = torch.randn(n, d, generator=g)
        for step in reversed(range(timesteps)):
            t = torch.full((n,), step)
            eps = net(torch.cat([xt, embed(t)], 1))
            mean = (xt - betas[step] / (1 - abar[step]).sqrt() * eps) / alphas[step].sqrt()
            xt = mean + (betas[step].sqrt() * torch.randn(n, d, generator=g) if step > 0 else 0)
    synth = st.inv(xt.numpy())
    cats = _sample_categories(view, synth, real, np.random.default_rng(seed), index)
    return _rows(synth, view.numeric_names, cats, _integer_columns(view))


# ------------------------------------------------------------------------------------------------ agent-based

@dataclass
class AgentModel:
    names: list[str]
    lags: int
    parents: dict[str, list[str]]
    coefs: dict[str, np.ndarray]
    residuals: dict[str, np.ndarray]

    def describe(self) -> dict[str, Any]:
        return {"agents": self.names, "lags": self.lags, "influences": self.parents}


def fit_agents(series: np.ndarray, names: list[str], influences: dict[str, list[str]] | None = None,
               lags: int = 3, min_abs_corr: float = 0.3) -> AgentModel:
    """Each agent: x_i(t) = c + Σ_l a_l x_i(t−l) + Σ_{p∈parents} Σ_l b_{p,l} x_p(t−l) + ε."""
    T = len(series)
    parents: dict[str, list[str]] = {}
    for i, n in enumerate(names):
        given = (influences or {}).get(n)
        if given is not None:
            parents[n] = [p for p in given if p in names and p != n]
            continue
        found = []
        for j, m in enumerate(names):
            if i == j:
                continue
            r = np.corrcoef(series[1:, i], series[:-1, j])[0, 1]
            if abs(np.nan_to_num(r)) >= min_abs_corr:
                found.append(m)
        parents[n] = found
    coefs, residuals = {}, {}
    for i, n in enumerate(names):
        cols = [np.ones(T - lags)]
        for src in [n, *parents[n]]:
            j = names.index(src)
            for lag in range(1, lags + 1):
                cols.append(series[lags - lag:T - lag, j])
        X = np.column_stack(cols)
        y = series[lags:, i]
        beta, *_ = np.linalg.lstsq(X, y, rcond=None)
        coefs[n] = beta
        residuals[n] = y - X @ beta
    return AgentModel(names, lags, parents, coefs, residuals)


def simulate_agents(model: AgentModel, start: np.ndarray, steps: int, seed: int = 0,
                    intervene: dict[str, float] | None = None) -> np.ndarray:
    """Simulate forward from the last ``lags`` rows of ``start``. ``intervene`` multiplies an agent's simulated
    value by (1 + fraction) at every step (a sustained intervention)."""
    rng = np.random.default_rng(seed)
    hist = [row.copy() for row in start[-model.lags:]]
    out = []
    names = model.names
    for _ in range(steps):
        row = np.zeros(len(names))
        for i, n in enumerate(names):
            x = [1.0]
            for src in [n, *model.parents[n]]:
                j = names.index(src)
                for lag in range(1, model.lags + 1):
                    x.append(hist[-lag][j])
            res = model.residuals[n]
            row[i] = float(np.dot(model.coefs[n], x)) + (res[rng.integers(0, len(res))] if len(res) else 0.0)
            if intervene and n in intervene:
                row[i] *= 1 + intervene[n]
        hist.append(row)
        out.append(row)
    return np.array(out)


def agent_based_sample(view: TableView, n: int, seed: int = 0, influences: dict[str, list[str]] | None = None,
                       intervene: dict[str, float] | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    real, _ = _complete_with_index(view)
    if len(real) < 30 or real.shape[1] < 2:
        return [], {}
    model = fit_agents(real, view.numeric_names, influences)
    rng = np.random.default_rng(seed)
    start = rng.integers(model.lags, len(real) - 1)
    sim = simulate_agents(model, real[:start + 1], n, seed, intervene)
    return _rows(sim, view.numeric_names, None, _integer_columns(view)), model.describe()


# ------------------------------------------------------------------------------------------------ programmatic

def programmatic_examples(facts: list[dict[str, Any]], limit: int = 500, seed: int = 0) -> list[dict[str, Any]]:
    """Derived examples from established facts: unit conversions, alternative surface forms and inverse relations.
    Each carries the id of the fact it was derived from."""
    from ..learning.tasks import fact_prompt

    rng = random.Random(seed)
    out: list[dict[str, Any]] = []
    for f in facts:
        quantities = units.find_quantities(f["object"])
        if len(quantities) == 1:
            value, unit, _, _ = quantities[0]
            for alt in units.alternatives(unit)[:2]:
                converted = units.convert(value, unit, alt)
                if converted is None:
                    continue
                out.append({"prompt": fact_prompt(f["subject"], f["relation"]),
                            "completion": " " + units.format_quantity(round(converted, 6), alt),
                            "derivation": "unit_conversion", "fact_id": f["id"]})
        template = FACT_TEMPLATES[stable_seed(f["id"]) % len(FACT_TEMPLATES)]
        out.append({"prompt": "", "completion": template.format(relation=f["relation"].replace("_", " "),
                                                                subject=f["subject"], object=f["object"]),
                    "derivation": "surface_form", "fact_id": f["id"]})
        inverse = INVERSE_RELATIONS.get(f["relation"])
        if inverse and not quantities:
            out.append({"prompt": fact_prompt(f["object"], inverse), "completion": " " + f["subject"],
                        "derivation": "inverse_relation", "fact_id": f["id"]})
    rng.shuffle(out)
    return out[:limit]


def transformer_examples(adapter: Any, prefixes: list[str], n: int, seed: int = 0, max_new_tokens: int = 80,
                         temperature: float = 0.8) -> list[dict[str, Any]]:
    """Continue real record prefixes with the language model."""
    rng = random.Random(seed)
    out = []
    for i in range(n):
        prefix = rng.choice(prefixes)
        cut = prefix[: max(8, len(prefix) // 3)]
        text = adapter.generate(cut, max_new_tokens=max_new_tokens, temperature=temperature, seed=seed + i)
        out.append({"prompt": "", "completion": (cut + text).strip(), "derivation": "model_sample",
                    "prefix_chars": len(cut)})
    return out


# ------------------------------------------------------------------------------------------------ dispatcher

TABULAR = {"copula": gaussian_copula, "vae": vae_sample, "gan": wgan_gp_sample, "diffusion": diffusion_sample,
           "stat_sim": smoothed_bootstrap}


class SyntheticGenerator:
    def __init__(self, generators: list[str], per_dataset: int = 120, seed: int = 0) -> None:
        self.generators = generators
        self.per_dataset = per_dataset
        self.seed = seed

    def tabular(self, version: Any, influences: dict[str, list[str]] | None = None) -> list[SyntheticBatch]:
        table = version.split("train")  # synthetic data is modelled on training records only
        view = table_view(table, version.schema)
        if view.numeric.shape[1] == 0 or len(view.complete) < 20:
            return []
        out = []
        for name in self.generators:
            if name not in TABULAR and name != "agent_based":
                continue
            seed = stable_seed(self.seed, version.version_id, name)
            started = time.time()
            params: dict[str, Any] = {}
            try:
                if name == "agent_based":
                    if not view.time_column:
                        continue
                    rows, params = agent_based_sample(view, self.per_dataset, seed, influences)
                else:
                    rows = TABULAR[name](view, self.per_dataset, seed)
            except Exception as exc:  # noqa: BLE001 - one generator failing must not stop the others
                log.warning("generator %s failed on %s: %s", name, version.name, exc)
                continue
            if rows:
                # Entity-identifying columns get labelled placeholders: a synthetic row about "Chromium" would assert
                # invented properties of a real entity.
                for k, row in enumerate(rows):
                    for col in view.entity_columns:
                        row[col] = f"synthetic {col.replace('_', ' ')} {k + 1}"
                params = {**params, "anonymised_columns": view.entity_columns}
                out.append(SyntheticBatch(new_id("syn"), name, "table", version.dataset_id, rows,
                                          view.numeric_names + list(view.categorical) + view.entity_columns, params,
                                          seed, time.time() - started))
        return out

    def knowledge(self, facts: list[dict[str, Any]], cycle_id: str | None) -> SyntheticBatch | None:
        if "programmatic" not in self.generators or not facts:
            return None
        seed = stable_seed(self.seed, cycle_id, "programmatic")
        started = time.time()
        rows = programmatic_examples(facts, limit=self.per_dataset * 4, seed=seed)
        return SyntheticBatch(new_id("syn"), "programmatic", "examples", None, rows, ["prompt", "completion"],
                              {"facts": len(facts)}, seed, time.time() - started) if rows else None

    def model_samples(self, adapter: Any, prefixes: list[str], cycle_id: str | None) -> SyntheticBatch | None:
        if "transformer" not in self.generators or not prefixes or "generate" not in getattr(adapter, "capabilities", ()):
            return None
        seed = stable_seed(self.seed, cycle_id, "transformer")
        started = time.time()
        rows = transformer_examples(adapter, prefixes, min(self.per_dataset, 64), seed)
        return SyntheticBatch(new_id("syn"), "transformer", "examples", None, rows, ["prompt", "completion"],
                              {"prefixes": len(prefixes)}, seed, time.time() - started)
