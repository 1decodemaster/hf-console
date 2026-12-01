"""Rich styles derived from theme.json — same tokens the web UI uses."""

from __future__ import annotations

from common.theme import load_theme


def rich_theme() -> dict[str, str]:
    t = load_theme()["colors"]
    return {
        "accent": t["accent"],
        "accent.strong": t["accent_strong"],
        "success": t["success"],
        "warning": t["warning"],
        "danger": t["danger"],
        "info": t["info"],
        "muted": t["text_muted"],
        "border": t["border"],
        "chart.0": t["chart"][0],
        "chart.1": t["chart"][1],
        "chart.2": t["chart"][2],
        "chart.3": t["chart"][3],
    }


def accent() -> str:
    return load_theme()["colors"]["accent"]


def chart_color(i: int) -> str:
    colors = load_theme()["colors"]["chart"]
    return colors[i % len(colors)]
