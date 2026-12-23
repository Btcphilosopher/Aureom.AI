"""Logistic regression with a Gaussian prior, fitted with JAX.

Used where a decision has to be learned from few outcomes: which strategy to try, and how far evidence can be trusted.
The result is a posterior, a mean and a covariance, so that what is not known yet is visible as uncertainty.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Posterior:
    mean: np.ndarray
    covariance: np.ndarray

    def probability(self, features: np.ndarray) -> np.ndarray:
        """Predicted probabilities. Uncertain weights pull them towards one half."""
        features = np.atleast_2d(features)
        centre = features @ self.mean
        spread = np.einsum("ij,jk,ik->i", features, self.covariance, features)
        return sigmoid(centre / np.sqrt(1 + np.pi * spread / 8))

    def sample(self, generator: np.random.Generator) -> np.ndarray:
        return generator.multivariate_normal(self.mean, self.covariance, method="eigh")


def sigmoid(x: np.ndarray | float) -> np.ndarray:
    return 1 / (1 + np.exp(-np.clip(x, -30, 30)))


def fit(
    features: np.ndarray, outcomes: np.ndarray, prior_mean: np.ndarray, prior_variance: float | np.ndarray = 1.0,
    weights: np.ndarray | None = None,
) -> Posterior:  # fmt: skip
    """The Laplace approximation of the posterior: Newton's method to the mode, then the curvature there."""
    import jax
    import jax.numpy as jnp

    if len(features) == 0:
        variance = np.broadcast_to(prior_variance, prior_mean.shape)
        return Posterior(prior_mean, np.diag(variance))
    x, y = jnp.asarray(features, jnp.float32), jnp.asarray(outcomes, jnp.float32)
    mean = jnp.asarray(prior_mean, jnp.float32)
    precision = 1 / jnp.broadcast_to(jnp.asarray(prior_variance, jnp.float32), mean.shape)
    importance = jnp.ones(len(y)) if weights is None else jnp.asarray(weights, jnp.float32)

    def loss(w: jax.Array) -> jax.Array:
        logits = x @ w
        likelihood = importance * (jnp.logaddexp(0.0, logits) - y * logits)
        return likelihood.sum() + 0.5 * (precision * (w - mean) ** 2).sum()

    gradient, hessian = jax.grad(loss), jax.hessian(loss)

    @jax.jit
    def newton(w: jax.Array) -> jax.Array:
        step = jnp.linalg.solve(hessian(w), gradient(w))
        sizes = 0.5 ** jnp.arange(12)
        trials = w - sizes[:, None] * step
        # The longest step that does not make things worse; far from the mode a full step can overshoot.
        values = jax.vmap(loss)(trials)
        return jnp.where(values.min() < loss(w), trials[jnp.argmin(values)], w)

    w = mean
    for _ in range(50):
        following = newton(w)
        if float(jnp.abs(following - w).max()) < 1e-5:
            break
        w = following
    covariance = np.linalg.inv(np.asarray(hessian(w), dtype=float))
    return Posterior(np.asarray(w, dtype=float), (covariance + covariance.T) / 2)
