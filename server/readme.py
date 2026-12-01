"""README rendering: markdown → sanitized HTML with Hub-style image URLs.

- Frontmatter (`--- … ---`) is stripped and parsed separately (license, tags…).
- Relative image/link targets are rewritten to absolute
  https://huggingface.co/<repo>/resolve/main/<path> so a locally stored README
  renders like the model page on the Hub.
- Raw HTML is escaped (markdown-it `html=False`); links/images are restricted to
  http(s) — anything else (javascript:, data:, file:) is neutralized.
"""

from __future__ import annotations

import re
from urllib.parse import quote

from markdown_it import MarkdownIt

HF_BASE = "https://huggingface.co"

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.DOTALL)
_SAFE_SCHEME_RE = re.compile(r"^(https?:)?//", re.IGNORECASE)


def split_frontmatter(text: str) -> tuple[dict, str]:
    """Return (meta, body) where meta holds simple `key: value` pairs."""
    meta: dict = {}
    m = _FRONTMATTER_RE.match(text)
    body = text
    if m:
        body = text[m.end():]
        for line in m.group(1).splitlines():
            if ":" not in line:
                continue
            key, _, value = line.partition(":")
            value = value.strip().strip("'\"")
            if value:
                meta[key.strip()] = value
    return meta, body


def _absolutize(url: str, repo_id: str) -> str:
    if not url:
        return "#"
    url = url.strip()
    if url.startswith(("http://", "https://", "data:image/", "mailto:")):
        return url
    if _SAFE_SCHEME_RE.match(url):
        return url
    if url.startswith("#"):
        return url
    # normalize relative path (./, ../) within the repo
    parts: list[str] = []
    for seg in url.split("/"):
        seg = quote(seg)
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return f"{HF_BASE}/{repo_id}/resolve/main/" + "/".join(parts)


def render(text: str, repo_id: str) -> tuple[str, dict]:
    """Render markdown → (html, meta). Safe-by-default (no raw HTML passthrough)."""
    meta, body = split_frontmatter(text)
    md = MarkdownIt("gfm-like", {"html": False, "linkify": False, "breaks": False})
    env = {}
    tokens = md.parse(body, env)

    for token in tokens:
        if token.type == "inline":
            for child in token.children or []:
                if child.type == "image":
                    child.attrSet("src", _absolutize(child.attrGet("src") or "", repo_id))
                    child.attrSet("loading", "lazy")
                elif child.type == "link_open":
                    href = child.attrGet("href") or ""
                    child.attrSet(
                        "href",
                        href if _SAFE_SCHEME_RE.match(href) or href.startswith(("#", "mailto:")) else _absolutize(href, repo_id),
                    )
                    child.attrSet("target", "_blank")
                    child.attrSet("rel", "noopener noreferrer")

    # render the SAME (mutated) tokens — md.render() would re-parse and lose edits
    html = md.renderer.render(tokens, md.options, env)
    return html, meta
