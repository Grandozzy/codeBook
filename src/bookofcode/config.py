"""bookofcode.toml, all optional. Everything works with no configuration at all."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class AIConfig:
    provider: str = "none"  # none | anthropic | openai | google | claude-cli | command
    model: str = ""
    command: str = ""  # for provider = "command": a shell command that reads the prompt on stdin and prints the answer
    concurrency: int = 0  # 0 = pick by provider
    budget_usd: float = 0.0  # 0 = no cap
    second_opinion: str = ""  # a second provider name, to flag disagreement
    grade: bool = True  # False writes the pseudocode and chapters but no engineering grades (cheaper; grades can be added later)
    grade_tests: bool = False
    min_loc_to_grade: int = 6
    challenge_provider: str = ""  # a different provider to challenge findings, if you have a stronger model elsewhere
    base_url: str = ""  # for openai-compatible services
    extra_body: dict = field(default_factory=dict)  # extra request fields for OpenAI-style services, e.g. to switch off thinking
    pricing: dict = field(default_factory=dict)  # {"model-name": [input_usd_per_million, output_usd_per_million]}
    challenge_model: str = ""  # a stronger model checks each finding; empty picks a sensible one for the provider
    verify_findings: bool = True  # have a second pass try to refute every UNDER or OVER before it is shown


@dataclass
class Config:
    title: str = ""
    exclude: list[str] = field(default_factory=list)
    rules: list[tuple[str, str]] = field(default_factory=list)
    aliases: dict[str, str] = field(default_factory=dict)
    ai: AIConfig = field(default_factory=AIConfig)


def load(root: Path, explicit: Path | None = None) -> Config:
    path = explicit or root / "bookofcode.toml"
    config = Config()
    if not path.exists():
        return config
    data = tomllib.loads(path.read_text("utf-8"))
    project = data.get("project", {})
    config.title = project.get("title", "")
    config.exclude = list(project.get("exclude", []))
    features = data.get("features", {})
    config.aliases = dict(features.get("alias", {}))
    config.rules = [(r["pattern"], r.get("area", "app")) for r in features.get("rule", [])]
    ai = data.get("ai", {})
    config.ai = AIConfig(**{k: v for k, v in ai.items() if k in AIConfig.__dataclass_fields__})
    return config
