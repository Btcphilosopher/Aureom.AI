"""Runtime settings, read once from the environment."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _flag(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    return default if value is None else value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    home: Path
    database_url: str
    provider: str = "auto"  # auto | none | claude | gemini
    model: str | None = None
    #: Agent-loop budgets. Every autonomous run is bounded by all three.
    max_agent_turns: int = 40
    max_agent_output_tokens: int = 400_000
    max_repair_rounds: int = 3
    max_job_seconds: int = 3600
    #: Run commands with only rlimits and a clean environment when bubblewrap is unavailable.
    allow_unisolated: bool = False
    #: Optional Maven Central mirror, used only while resolving dependencies.
    maven_mirror: str | None = None
    extra_toolchain_roots: tuple[Path, ...] = field(default_factory=tuple)

    @property
    def projects_dir(self) -> Path:
        return self.home / "projects"

    @classmethod
    def load(cls, home: str | Path | None = None, **overrides) -> Settings:
        root = Path(home or os.environ.get("GENII_HOME") or Path.home() / ".genii-code").expanduser().resolve()
        values: dict = {
            "home": root,
            "database_url": os.environ.get("GENII_DATABASE_URL") or f"sqlite:///{root / 'genii.db'}",
            "provider": os.environ.get("GENII_PROVIDER", "auto").lower(),
            "model": os.environ.get("GENII_MODEL") or None,
            "max_agent_turns": int(os.environ.get("GENII_MAX_AGENT_TURNS", 40)),
            "max_agent_output_tokens": int(os.environ.get("GENII_MAX_AGENT_OUTPUT_TOKENS", 400_000)),
            "max_repair_rounds": int(os.environ.get("GENII_MAX_REPAIR_ROUNDS", 3)),
            "max_job_seconds": int(os.environ.get("GENII_MAX_JOB_SECONDS", 3600)),
            "allow_unisolated": _flag("GENII_ALLOW_UNISOLATED"),
            "maven_mirror": os.environ.get("GENII_MAVEN_MIRROR") or None,
            "extra_toolchain_roots": tuple(
                Path(p) for p in os.environ.get("GENII_TOOLCHAIN_ROOTS", "").split(os.pathsep) if p
            ),
        }
        values.update(overrides)
        settings = cls(**values)
        settings.projects_dir.mkdir(parents=True, exist_ok=True)
        return settings
