"""The built-in blueprints."""

from __future__ import annotations

from genii_code.generation.blueprints.base import Amendment, Blueprint

__all__ = ["Amendment", "Blueprint", "BLUEPRINTS", "by_id", "select"]

#: A blueprint is used only when it clearly fits; below this the request goes to the agents or to a starter.
THRESHOLD = 0.6


def BLUEPRINTS() -> list[Blueprint]:  # noqa: N802 - behaves like a constant, but avoids an import cycle
    from genii_code.generation.blueprints.neural_network_c import NeuralNetworkC
    from genii_code.generation.blueprints.relational_service import RelationalService
    from genii_code.generation.blueprints.signal_monitor import SignalMonitor
    from genii_code.generation.blueprints.starter import Starter

    return [SignalMonitor(), RelationalService(), NeuralNetworkC(), Starter()]


def by_id(name: str | None) -> Blueprint | None:
    return next((b for b in BLUEPRINTS() if b.id == name), None)


def select(parsed) -> tuple[Blueprint | None, float]:
    """The best fitting blueprint for a new project. The starter never competes; it is a fallback."""
    scored = [(b.score(parsed), b) for b in BLUEPRINTS() if b.id != "starter"]
    score, best = max(scored, key=lambda pair: pair[0])
    return (best, score) if score >= THRESHOLD else (None, score)
