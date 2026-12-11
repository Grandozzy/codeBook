"""A snapshot of the grades after each run, so the book can show what changed since last time."""

from __future__ import annotations

import json
import time
from pathlib import Path

from .schemas import UnitDoc


def snapshot(folder: Path, docs: dict[str, UnitDoc]) -> None:
    runs = folder / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    grades = {k: d.grade.grade for k, d in docs.items() if d.grade}
    (runs / f"{int(time.time())}.json").write_text(json.dumps(grades), "utf-8")
    for old in sorted(runs.glob("*.json"))[:-12]:
        old.unlink()


def changes(folder: Path, docs: dict[str, UnitDoc]) -> list[dict[str, str]]:
    """Grades that differ from the previous snapshot: [{unit, before, after}]."""
    runs = sorted((folder / "runs").glob("*.json")) if (folder / "runs").exists() else []
    if len(runs) < 2:
        return []
    try:
        before = json.loads(runs[-2].read_text("utf-8"))
        after = json.loads(runs[-1].read_text("utf-8"))
    except ValueError:
        return []
    out = [{"unit": k, "before": before.get(k, "new"), "after": v} for k, v in after.items() if before.get(k) != v]
    out += [{"unit": k, "before": v, "after": "removed"} for k, v in before.items() if k not in after and k not in docs]
    return out
