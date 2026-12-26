"""Template rendering for source files.

Delimiters were chosen so that templates stay valid-looking source in every target language:
`@{name}` for values and lines starting with `#%` for conditions. `__name__`-style placeholders in
paths (`__pkg__`) are replaced from the same parameters.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from jinja2 import Environment, StrictUndefined

_env = Environment(
    variable_start_string="@{",
    variable_end_string="}",
    block_start_string="<%genii",
    block_end_string="genii%>",
    comment_start_string="<#genii",
    comment_end_string="genii#>",
    undefined=StrictUndefined,
    keep_trailing_newline=True,
    trim_blocks=True,
    lstrip_blocks=True,
    autoescape=False,  # noqa: S701 - output is source code, not HTML
)


#: Jinja's own line statements also swallow the blank lines that follow them, which source code needs.
_CONDITION = re.compile(r"^[ \t]*#%(.*)$", re.M)


def render_text(text: str, params: dict[str, Any]) -> str:
    return _env.from_string(_CONDITION.sub(r"<%genii\1 genii%>", text)).render(**params)


def render_path(path: str, params: dict[str, Any]) -> str:
    for key, value in params.items():
        if isinstance(value, str):
            path = path.replace(f"__{key}__", value)
    return path


def render_tree(root: Path, params: dict[str, Any]) -> dict[str, str]:
    """Render every file below `root`. Files that render to nothing are omitted."""
    files: dict[str, str] = {}
    for source in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = source.relative_to(root).as_posix()
        if "__pycache__" in relative:
            continue
        content = render_text(source.read_text(encoding="utf-8"), params)
        if content.strip():
            files[render_path(relative, params)] = content
    return files
