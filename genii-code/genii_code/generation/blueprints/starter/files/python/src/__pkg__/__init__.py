"""@{title}."""

__version__ = "0.1.0"


def about() -> str:
    """Name and version, used by the smoke test."""
    return f"@{dist} {__version__}"
