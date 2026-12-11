"""Small helpers shared by the extractors."""

from __future__ import annotations

import hashlib
import re


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


def collapse(text: str, limit: int = 240) -> str:
    one = re.sub(r"\s+", " ", text).strip()
    return one if len(one) <= limit else one[: limit - 1] + "…"


def clean_comment(raw: str) -> str:
    lines = []
    for line in raw.splitlines():
        line = line.strip()
        line = re.sub(r"^(/\*\*?|\*/|\*|//+|#+)\s?", "", line)
        line = re.sub(r"\*/$", "", line).strip()
        if line:
            lines.append(line)
    return collapse(" ".join(lines), 400)


def humanise(name: str) -> str:
    """'useClientMatches' -> 'use client matches'; 'get_project_list' -> 'get project list'."""
    spaced = re.sub(r"[_\-.]+", " ", name)
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", spaced)
    spaced = re.sub(r"(?<=[A-Z])(?=[A-Z][a-z])", " ", spaced)
    return spaced.strip().lower()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "item"
