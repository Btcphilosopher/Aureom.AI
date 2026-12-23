"""Neural compression: autoencoders, variational autoencoders and vector-quantised autoencoders for numeric data
and embeddings, and product quantisation (with an inverted file) for vector memory.

Storage is always counted honestly: latent codes plus the decoder parameters needed to reconstruct, compared with
the float32 original.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F


# ------------------------------------------------------------------------------------------------ autoencoders

class _MLP(nn.Sequential):
    def __init__(self, sizes: list[int]) -> None:
        layers: list[nn.Module] = []
        for a, b in zip(sizes[:-1], sizes[1:]):
            layers += [nn.Linear(a, b), nn.GELU()]
        super().__init__(*layers[:-1])


class Autoencoder(nn.Module):
    kind = "ae"

    def __init__(self, dim: int, latent: int, hidden: int = 64) -> None:
        super().__init__()
        self.encoder = _MLP([dim, hidden, latent])
        self.decoder = _MLP([latent, hidden, dim])

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        return self.encoder(x)

    def decode(self, z: torch.Tensor) -> torch.Tensor:
        return self.decoder(z)

    def loss(self, x: torch.Tensor) -> tuple[torch.Tensor, dict[str, float]]:
        recon = self.decode(self.encode(x))
        mse = F.mse_loss(recon, x)
        return mse, {"mse": float(mse.detach())}


class VariationalAutoencoder(Autoencoder):
    kind = "vae"

    def __init__(self, dim: int, latent: int, hidden: int = 64, beta: float = 0.05) -> None:
        super().__init__(dim, latent * 2, hidden)
        self.decoder = _MLP([latent, hidden, dim])
        self.latent = latent
        self.beta = beta

    def encode(self, x: torch.Tensor) -> torch.Tensor:
        return self.encoder(x)[:, : self.latent]  # the posterior mean is the stored code

    def loss(self, x: torch.Tensor) -> tuple[torch.Tensor, dict[str, float]]:
        h = self.encoder(x)
        mu, logvar = h[:, : self.latent], h[:, self.latent:].clamp(-8, 8)
        z = mu + torch.randn_like(mu) * torch.exp(0.5 * logvar)
        recon = self.decoder(z)
        mse = F.mse_loss(recon, x)
        kl = -0.5 * torch.mean(torch.sum(1 + logvar - mu.pow(2) - logvar.exp(), dim=1))
        return mse + self.beta * kl / x.shape[1], {"mse": float(mse.detach()), "kl": float(kl.detach())}

    def sample(self, n: int, generator: torch.Generator | None = None) -> torch.Tensor:
        z = torch.randn(n, self.latent, generator=generator)
        return self.decoder(z)


class VQAutoencoder(Autoencoder):
    """VQ-VAE (van den Oord et al., 2017) with a straight-through estimator and commitment loss."""

    kind = "vq"

    def __init__(self, dim: int, latent: int, hidden: int = 64, codebook: int = 64, beta: float = 0.25) -> None:
        super().__init__(dim, latent, hidden)
        self.codebook = nn.Embedding(codebook, latent)
        nn.init.uniform_(self.codebook.weight, -1.0 / codebook, 1.0 / codebook)
        self.beta = beta

    def quantise(self, z: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        d = torch.cdist(z, self.codebook.weight)
        idx = d.argmin(dim=1)
        return self.codebook(idx), idx

    def codes(self, x: torch.Tensor) -> torch.Tensor:
        return self.quantise(self.encoder(x))[1]

    def decode_codes(self, idx: torch.Tensor) -> torch.Tensor:
        return self.decoder(self.codebook(idx))

    def loss(self, x: torch.Tensor) -> tuple[torch.Tensor, dict[str, float]]:
        z = self.encoder(x)
        q, _ = self.quantise(z)
        recon = self.decoder(z + (q - z).detach())
        mse = F.mse_loss(recon, x)
        vq = F.mse_loss(q, z.detach()) + self.beta * F.mse_loss(z, q.detach())
        return mse + vq, {"mse": float(mse.detach()), "vq": float(vq.detach())}


@dataclass
class NeuralCompressionResult:
    kind: str
    n: int
    dim: int
    latent: int
    original_bytes: int
    compressed_bytes: int
    decoder_bytes: int
    relative_rmse: float
    retrieval_recall_at_10: float | None
    losses: list[float] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
    model_state: bytes = b""

    @property
    def ratio(self) -> float:
        return self.original_bytes / max(1, self.compressed_bytes + self.decoder_bytes)


def recall_at_k(original: np.ndarray, approx: np.ndarray, k: int = 10, queries: int = 200, seed: int = 0) -> float:
    """Share of each query's true k nearest neighbours (in the original space) found among its k nearest neighbours
    in the compressed space."""
    n = len(original)
    if n <= k + 1:
        return 1.0
    rng = np.random.default_rng(seed)
    q = rng.choice(n, min(queries, n), replace=False)

    def knn(space: np.ndarray) -> np.ndarray:
        d = np.sum(space[q] ** 2, axis=1)[:, None] + np.sum(space ** 2, axis=1)[None, :] - 2 * space[q] @ space.T
        d[np.arange(len(q)), q] = np.inf
        return np.argpartition(d, k, axis=1)[:, :k]

    truth, found = knn(original), knn(approx)
    return float(np.mean([len(set(a) & set(b)) / k for a, b in zip(truth, found)]))


def train_neural_compressor(x: np.ndarray, kind: str = "vae", latent: int = 8, epochs: int = 80,
                            codebook: int = 64, seed: int = 0, batch_size: int = 128,
                            lr: float = 3e-3) -> NeuralCompressionResult:
    """Train on standardised data and report reconstruction error in units of each column's standard deviation."""
    x = np.asarray(x, dtype=np.float32)
    finite = np.where(np.isfinite(x), x, np.nanmedian(np.where(np.isfinite(x), x, np.nan), axis=0))
    finite = np.nan_to_num(finite)
    mean, std = finite.mean(axis=0), finite.std(axis=0)
    std[std == 0] = 1.0
    z = (finite - mean) / std
    n, dim = z.shape
    latent = max(1, min(latent, dim))
    torch.manual_seed(seed)
    hidden = max(16, min(128, dim * 4))
    model: Autoencoder
    if kind == "vq":
        model = VQAutoencoder(dim, latent, hidden, codebook)
    elif kind == "vae":
        model = VariationalAutoencoder(dim, latent, hidden)
    else:
        model = Autoencoder(dim, latent, hidden)
    data = torch.tensor(z)
    optimiser = torch.optim.Adam(model.parameters(), lr=lr)
    generator = torch.Generator().manual_seed(seed)
    losses = []
    for _ in range(epochs):
        order = torch.randperm(n, generator=generator)
        total = 0.0
        for start in range(0, n, batch_size):
            batch = data[order[start:start + batch_size]]
            loss, _ = model.loss(batch)
            optimiser.zero_grad()
            loss.backward()
            optimiser.step()
            total += float(loss.detach()) * len(batch)
        losses.append(total / n)
    model.eval()
    with torch.no_grad():
        if isinstance(model, VQAutoencoder):
            codes = model.codes(data)
            recon = model.decode_codes(codes).numpy()
            code_bytes = int(math.ceil(n * math.log2(max(2, codebook)) / 8))
            used = int(len(torch.unique(codes)))
        else:
            codes_f = model.encode(data)
            recon = model.decode(codes_f.half().float()).numpy()  # codes stored as float16
            code_bytes = n * latent * 2
            used = None
    decoder_params = sum(p.numel() for p in model.decoder.parameters())
    if isinstance(model, VQAutoencoder):
        decoder_params += model.codebook.weight.numel()
    rel_rmse = float(np.sqrt(np.mean((recon - z) ** 2)))
    recall = recall_at_k(z, recon) if dim >= 4 else None
    buffer = io.BytesIO()
    torch.save({"state": model.state_dict(), "kind": kind, "dim": dim, "latent": latent, "hidden": hidden,
                "codebook": codebook, "mean": mean, "std": std}, buffer)
    return NeuralCompressionResult(
        kind=kind, n=n, dim=dim, latent=latent, original_bytes=n * dim * 4, compressed_bytes=code_bytes,
        decoder_bytes=decoder_params * 4, relative_rmse=rel_rmse, retrieval_recall_at_10=recall, losses=losses,
        details={"codebook_used": used, "hidden": hidden, "epochs": epochs}, model_state=buffer.getvalue())


# ------------------------------------------------------------------------------------------------ product quantisation

def kmeans(x: np.ndarray, k: int, iterations: int = 25, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """Lloyd's algorithm with k-means++ initialisation. Returns (centroids, assignments)."""
    rng = np.random.default_rng(seed)
    n = len(x)
    k = min(k, n)
    centroids = np.empty((k, x.shape[1]), dtype=np.float32)
    centroids[0] = x[rng.integers(n)]
    d2 = np.sum((x - centroids[0]) ** 2, axis=1)
    for i in range(1, k):
        total = d2.sum()
        probs = d2 / total if total > 0 else np.full(n, 1.0 / n)
        centroids[i] = x[rng.choice(n, p=probs)]
        d2 = np.minimum(d2, np.sum((x - centroids[i]) ** 2, axis=1))
    assign = np.zeros(n, dtype=np.int64)
    for _ in range(iterations):
        dist = np.sum(x ** 2, axis=1)[:, None] + np.sum(centroids ** 2, axis=1)[None, :] - 2 * x @ centroids.T
        new = dist.argmin(axis=1)
        if np.array_equal(new, assign) and _ > 0:
            break
        assign = new
        for c in range(k):
            members = x[assign == c]
            centroids[c] = members.mean(axis=0) if len(members) else x[rng.integers(n)]
    return centroids, assign


class ProductQuantiser:
    """Split vectors into ``m`` subspaces and replace each piece by the index of its nearest centroid (Jégou et
    al., 2011). Search uses asymmetric distances: exact query against quantised database."""

    def __init__(self, subspaces: int = 8, centroids: int = 32, seed: int = 0) -> None:
        self.m = subspaces
        self.k = centroids
        self.seed = seed
        self.codebooks: list[np.ndarray] = []
        self.dim = 0

    def fit(self, x: np.ndarray) -> ProductQuantiser:
        x = np.asarray(x, dtype=np.float32)
        self.dim = x.shape[1]
        while self.dim % self.m:
            self.m -= 1
        sub = self.dim // self.m
        self.codebooks = [kmeans(x[:, i * sub:(i + 1) * sub], self.k, seed=self.seed + i)[0] for i in range(self.m)]
        return self

    def encode(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float32)
        sub = self.dim // self.m
        codes = np.empty((len(x), self.m), dtype=np.uint8 if self.k <= 256 else np.uint16)
        for i, book in enumerate(self.codebooks):
            piece = x[:, i * sub:(i + 1) * sub]
            d = np.sum(piece ** 2, axis=1)[:, None] + np.sum(book ** 2, axis=1)[None, :] - 2 * piece @ book.T
            codes[:, i] = d.argmin(axis=1)
        return codes

    def decode(self, codes: np.ndarray) -> np.ndarray:
        return np.concatenate([self.codebooks[i][codes[:, i]] for i in range(self.m)], axis=1)

    def distance_table(self, query: np.ndarray) -> np.ndarray:
        sub = self.dim // self.m
        return np.stack([np.sum((self.codebooks[i] - query[i * sub:(i + 1) * sub]) ** 2, axis=1)
                         for i in range(self.m)])

    def search(self, query: np.ndarray, codes: np.ndarray, k: int = 10) -> tuple[np.ndarray, np.ndarray]:
        table = self.distance_table(np.asarray(query, dtype=np.float32))
        dist = table[np.arange(self.m)[None, :], codes.astype(np.int64)].sum(axis=1)
        top = np.argpartition(dist, min(k, len(dist) - 1))[:k]
        top = top[np.argsort(dist[top])]
        return top, dist[top]

    def code_bytes(self, n: int) -> int:
        return n * self.m * (1 if self.k <= 256 else 2)

    def codebook_bytes(self) -> int:
        return sum(b.size * 4 for b in self.codebooks)

    def state(self) -> dict[str, Any]:
        return {"m": self.m, "k": self.k, "dim": self.dim, "codebooks": [b.tolist() for b in self.codebooks]}

    @classmethod
    def from_state(cls, state: dict[str, Any]) -> ProductQuantiser:
        pq = cls(state["m"], state["k"])
        pq.dim = state["dim"]
        pq.codebooks = [np.asarray(b, dtype=np.float32) for b in state["codebooks"]]
        return pq


def evaluate_product_quantisation(x: np.ndarray, subspaces: int = 8, centroids: int = 32, seed: int = 0,
                                  queries: int = 100) -> dict[str, Any]:
    x = np.asarray(x, dtype=np.float32)
    if len(x) < max(centroids, 16):
        return {}
    pq = ProductQuantiser(subspaces, centroids, seed).fit(x)
    codes = pq.encode(x)
    recon = pq.decode(codes)
    rng = np.random.default_rng(seed)
    q = rng.choice(len(x), min(queries, len(x)), replace=False)
    hits = []
    for i in q:
        exact = np.argsort(np.sum((x - x[i]) ** 2, axis=1))[1:11]
        found, _ = pq.search(x[i], codes, 11)
        found = [j for j in found if j != i][:10]
        hits.append(len(set(exact) & set(found)) / 10)
    return {"subspaces": pq.m, "centroids": pq.k, "recall_at_10": float(np.mean(hits)),
            "relative_rmse": float(np.sqrt(np.mean((recon - x) ** 2)) / (np.std(x) or 1.0)),
            "original_bytes": int(x.size * 4), "compressed_bytes": pq.code_bytes(len(x)) + pq.codebook_bytes(),
            "ratio": float(x.size * 4 / (pq.code_bytes(len(x)) + pq.codebook_bytes()))}
