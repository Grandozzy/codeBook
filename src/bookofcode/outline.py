"""The no-AI documentation of a unit: exact facts from the syntax tree, written as an outline. Always available, always true."""

from __future__ import annotations

from collections import Counter

from .extract.common import humanise
from .models import Unit
from .schemas import Pseudocode, PseudoStep

BRANCH_WORDS = {
    "if": "if", "else": "else", "switch": "switch", "case": "case", "loop": "loop", "ternary": "conditional expression",
    "try": "try", "catch": "catch", "throw": "throw", "logical": "logical test", "return": "return",
}


def _plain(unit: Unit) -> str:
    return humanise(unit.name.split(".")[-1]) or unit.name


def outline(unit: Unit) -> Pseudocode:
    """Facts only: inputs, calls, branches and what is rendered. Labelled as an outline, never as pseudocode."""
    steps: list[PseudoStep] = []
    if unit.params:
        steps.append(PseudoStep(text="TAKES: " + ", ".join(unit.params[:8]) + (" …" if len(unit.params) > 8 else "")))
    for call in unit.calls[:25]:
        steps.append(PseudoStep(text=f"CALLS `{call}`"))
    if len(unit.calls) > 25:
        steps.append(PseudoStep(text=f"… and {len(unit.calls) - 25} more calls"))
    for name in unit.renders[:15]:
        steps.append(PseudoStep(text=f"SHOWS <{name} />"))
    counts = Counter(b.kind for b in unit.branches)
    if counts:
        parts = [f"{n} {BRANCH_WORDS.get(k, k)}" for k, n in counts.most_common()]
        steps.append(PseudoStep(text="DECIDES: " + ", ".join(parts)))
    purpose = unit.doc or f"{unit.kind.capitalize()} “{_plain(unit)}”."
    return Pseudocode(purpose=purpose, steps=steps or [PseudoStep(text="(no calls or decisions)")])


def template(unit: Unit) -> Pseudocode:
    """Trivial units never go to the AI. A sentence from the facts is all they need."""
    if unit.kind == "type":
        return Pseudocode(purpose=f"Shape of data: {unit.signature}", steps=[PseudoStep(text="DEFINES " + unit.signature)])
    if unit.kind == "constant":
        return Pseudocode(purpose=unit.doc or f"A constant named “{unit.name}”.", steps=[PseudoStep(text=f"HOLDS `{unit.name}`")])
    if unit.kind == "model":
        steps = [PseudoStep(text=f"FIELD {f}") for f in unit.params[:40]]
        if unit.calls:
            steps.append(PseudoStep(text="RELATES TO " + ", ".join(unit.calls)))
        return Pseudocode(purpose=f"Stored record “{unit.name}”.", steps=steps or [PseudoStep(text="(no fields)")])
    if unit.kind == "sql":
        return Pseudocode(purpose=f"Database change: {unit.name}.", steps=[PseudoStep(text=unit.signature)])
    if unit.kind == "test":
        steps = [PseudoStep(text=line.strip(), indent=(len(line) - len(line.lstrip())) // 2) for line in unit.spec[:60]]
        return Pseudocode(purpose=f"Specifies how {unit.name.rsplit('.', 2)[0]} behaves.", steps=steps or [PseudoStep(text="(no titled cases found)")])
    if unit.kind == "chunk":
        return Pseudocode(purpose=f"Part of {unit.path}.", steps=[PseudoStep(text=unit.signature or "(blank)")])
    inner = outline(unit)
    inner.purpose = unit.doc or f"Small {unit.kind}: {_plain(unit)}."
    return inner
