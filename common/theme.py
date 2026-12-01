"""Theme loading — theme.json is the single source of design tokens.

Consumed by:
  - server/main.py  → injected as CSS custom properties into web/index.html
  - cli/theme.py    → mapped to rich styles

Never hardcode colors elsewhere (AGENTS.md §6).
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
THEME_PATH = REPO_ROOT / "theme.json"


@lru_cache(maxsize=1)
def load_theme() -> dict:
    with open(THEME_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def css_variables(theme: dict) -> str:
    """Render the theme as CSS custom properties for injection into index.html."""
    lines = [":root {"]
    for key, value in theme.get("colors", {}).items():
        if isinstance(value, list):
            for i, swatch in enumerate(value):
                lines.append(f"  --c-{key}-{i}: {swatch};")
        else:
            lines.append(f"  --c-{key}: {value};")
    for key, value in theme.get("typography", {}).items():
        lines.append(f"  --font-{key}: {value};")
    for group in ("radius", "spacing"):
        for key, value in theme.get(group, {}).items():
            lines.append(f"  --{group}-{key}: {value};")
    lines.append("}")
    return "\n".join(lines)
