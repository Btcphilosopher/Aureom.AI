"""Language models. All of GENII CODE works without one; a model adds work the blueprints do not cover."""

from __future__ import annotations

from genii_code.config import Settings
from genii_code.llm.base import ModelError, Provider

__all__ = ["ModelError", "Provider", "describe", "get_provider"]


def get_provider(settings: Settings) -> Provider | None:
    """The configured provider, or None when there is none. `auto` picks one that has credentials."""
    choice = settings.provider
    if choice == "none":
        return None
    if choice in ("claude", "auto"):
        try:
            from genii_code.llm import claude

            if choice == "claude" or claude.available():
                return claude.Claude(settings.model)
        except ImportError as exc:
            if choice == "claude":
                raise ModelError("Install the Anthropic SDK: pip install 'genii-code[claude]'") from exc
    if choice in ("gemini", "auto"):
        try:
            from genii_code.llm import gemini

            if choice == "gemini" or (gemini.available() and settings.model):
                return gemini.Gemini(settings.model)
        except ImportError as exc:
            if choice == "gemini":
                raise ModelError("Install the Google SDK: pip install 'genii-code[gemini]'") from exc
    if choice not in ("auto", "claude", "gemini"):
        raise ModelError(f"Unknown provider: {choice}. Use auto, none, claude or gemini.")
    return None


def describe(settings: Settings) -> dict:
    try:
        provider = get_provider(settings)
    except ModelError as exc:
        return {"provider": settings.provider, "model": settings.model, "available": False, "detail": str(exc)}
    if provider is None:
        return {"provider": None, "model": None, "available": False, "detail": "No model is configured. Requests are handled by rules and built-in blueprints."}
    return {"provider": provider.name, "model": provider.model, "available": True, "detail": ""}
