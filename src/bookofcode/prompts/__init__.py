"""The prompts, versioned. Changing a prompt changes its version, so old cached answers are not reused."""

from __future__ import annotations

from importlib import resources

VERSION = "4"


def load(name: str) -> str:
    return (resources.files(__package__) / f"{name}.md").read_text("utf-8").strip()
