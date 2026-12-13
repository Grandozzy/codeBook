"""The AI stages: pseudocode, grade, chapter opening. Each builds a prompt from exact facts and validates what comes back."""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from ..models import Unit
from ..outline import outline
from ..prompts import load
from ..schemas import ChapterDoc, Grade, Pseudocode, Rollup

MAX_SHOWN_LINES = 320
NOISE = {
    "map", "filter", "forEach", "reduce", "find", "some", "every", "includes", "push", "pop", "join", "split", "slice", "splice", "concat", "keys",
    "values", "entries", "length", "toString", "trim", "replace", "String", "Number", "Boolean", "Array", "Object", "Promise", "Date", "Math", "JSON",
    "parse", "stringify", "then", "catch", "finally", "log", "error", "warn", "isArray", "from", "assign", "freeze", "has", "get", "set", "add",
    "delete", "toLowerCase", "toUpperCase", "padStart", "startsWith", "endsWith", "sort", "flat", "flatMap", "all", "resolve", "reject", "Error",
    "print", "len", "str", "int", "list", "dict", "isinstance", "range", "enumerate", "append", "extend", "format", "strip", "lower", "upper",
}


def numbered_source(unit: Unit, limit: int = MAX_SHOWN_LINES) -> str:
    lines = unit.source.splitlines()
    numbered = [f"{unit.start_line + i:>5} | {line}" for i, line in enumerate(lines)]
    if len(numbered) <= limit:
        return "\n".join(numbered)
    head, tail = numbered[: int(limit * 0.7)], numbered[-int(limit * 0.3) :]
    return "\n".join([*head, f"      | … {len(numbered) - len(head) - len(tail)} lines not shown …", *tail])


def _facts(unit: Unit) -> str:
    from collections import Counter

    branches = Counter(b.kind for b in unit.branches)
    lines = [
        f"kind: {unit.kind}", f"file: {unit.path} (lines {unit.start_line}-{unit.end_line})", f"signature: {unit.signature}",
        f"inputs: {', '.join(unit.params) or 'none'}",
        f"measured: {unit.metrics.loc} lines, complexity {unit.metrics.cyclomatic}, nesting {unit.metrics.max_nesting}",
        f"calls (all, exact): {', '.join(unit.calls) or 'none'}",
    ]
    if unit.renders:
        lines.append(f"shows components: {', '.join(unit.renders)}")
    if branches:
        lines.append("decisions: " + ", ".join(f"{n} {k}" for k, n in branches.most_common()))
    if unit.doc:
        lines.append(f"comment above it: {unit.doc}")
    return "\n".join(lines)


def pseudocode_prompt(unit: Unit) -> tuple[str, str]:
    return load("pseudocode"), f"FACTS (read from the code by a parser, exact):\n{_facts(unit)}\n\nSOURCE:\n{numbered_source(unit)}"


def _context(unit: Unit, units: dict[str, Unit], purposes: dict[str, str]) -> str:
    parts = []
    callees = [units[c] for c in unit.resolved_calls if c in units][:8]
    if callees:
        parts.append("Functions it calls (for context):\n" + "\n".join(f"- {c.name}: {purposes.get(c.id) or c.doc or c.signature}" for c in callees))
    callers = [units[c] for c in unit.callers if c in units and not units[c].is_test]
    parts.append(f"Called from {len(callers)} place(s) in the project" + (": " + ", ".join(c.name for c in callers[:6]) if callers else " (an entry point or unused)") + ".")
    parts.append("Covered by a test file: " + ("yes" if unit.tested_by else "not found") + ".")
    return "\n".join(parts)


def grade_prompt(unit: Unit, units: dict[str, Unit], purposes: dict[str, str], pseudo: Pseudocode | None) -> tuple[str, str]:
    steps = f"\n\nWHAT IT DOES (summary):\n{pseudo.as_text()}" if pseudo else ""
    return load("grade"), f"FACTS (exact):\n{_facts(unit)}\n\nCONTEXT:\n{_context(unit, units, purposes)}{steps}\n\nSOURCE (line numbers are real file lines):\n{numbered_source(unit, 600)}"


def challenge_prompt(unit: Unit, grade: Grade) -> tuple[str, str]:
    quotes = "\n".join(f"  - lines {e.lines}: {e.quote!r}: {e.note}" for e in grade.evidence) or "  (none)"
    finding = f"GRADE: {grade.grade}\nREASON: {grade.reason}\nEVIDENCE:\n{quotes}\nSUGGESTION: {grade.suggestion}"
    return load("challenge"), f"THE COLLEAGUE'S FINDING:\n{finding}\n\nTHE CODE (line numbers are real file lines):\n{numbered_source(unit, 600)}"


def coverage_misses(unit: Unit, pseudo: Pseudocode) -> list[str]:
    """What the code does that the pseudocode left out. The parser's own list is the reference."""
    text = pseudo.as_text().lower()
    missing: list[str] = []
    for call in unit.calls:
        name = re.split(r"[.]", call)[-1]
        if len(name) < 3 or name in NOISE:
            continue
        if name.lower() not in text:
            missing.append(f"call `{call}`")
    kinds = {b.kind for b in unit.branches}
    needs = {"loop": ("for each", "while", "each ", "loop", "repeat"), "try": ("try", "on error", "catch"), "throw": ("throw", "raise", "fail"), "if": ("if ", "when ", "unless", "only if", "otherwise", "else")}
    for kind, words in needs.items():
        if kind in kinds and not any(w in text for w in words):
            missing.append(f"a {kind}")
    return missing[:8]


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def quote_is_real(unit: Unit, lines: list[int], quote: str) -> bool:
    """The quoted code must appear, ignoring whitespace, in the lines the AI pointed to."""
    if not quote.strip() or not lines:
        return False
    source = unit.source.splitlines()
    first = max(min(lines) - unit.start_line, 0)
    last = max(lines) - unit.start_line + 1
    window = _squash("\n".join(source[first:last]))
    return _squash(quote) in window


def validate_grade(unit: Unit, grade: Grade) -> tuple[Grade, list[str]]:
    """Evidence must be real: cited lines inside the code, and a quote that is actually there. Anything else is dropped, and a grade left without evidence is marked low confidence."""
    flags: list[str] = []
    kept = []
    for item in grade.evidence:
        lines = [n for n in item.lines if unit.start_line <= n <= unit.end_line]
        if item.lines and len(lines) != len(item.lines):
            flags.append("A cited line number was outside the code and was dropped.")
            continue
        if not quote_is_real(unit, lines, item.quote):
            flags.append("A claim was dropped because the code it quoted was not found on the lines cited.")
            continue
        kept.append(item.model_copy(update={"lines": lines}))
    grade = grade.model_copy(update={"evidence": kept})
    if grade.grade != "BEST" and not any(e.lines for e in kept):
        flags.append("This grade could not be tied to specific lines, so treat it as low confidence.")
        grade = grade.model_copy(update={"confidence": "low"})
    return grade, flags


class ChapterAI(BaseModel):
    summary: str
    strengths: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    flow_titles: dict[str, str] = Field(default_factory=dict)

    def to_doc(self, graded: bool = True) -> ChapterDoc:
        # Without grades there is nothing to base strengths or concerns on, so never keep any the model offers anyway.
        strengths, concerns = (self.strengths[:3], self.concerns[:3]) if graded else ([], [])
        return ChapterDoc(summary=self.summary, rollup=Rollup(summary=self.summary, strengths=strengths, concerns=concerns), flow_titles=self.flow_titles, graded=graded)


def chapter_prompt(title: str, flows: list[tuple[str, str, str, str]], readme: str, graded: bool = True) -> tuple[str, str]:
    """`flows` is (entry id, entry name, purpose, grade summary)."""
    body = [f"FEATURE: {title}"]
    if readme:
        body.append(f"Its README says: {readme}")
    body.append("ENTRY POINTS:")
    for entry_id, name, purpose, grades in flows[:40]:
        body.append(f"- id={entry_id} · {name} · {purpose} · {grades}")
    if not graded:
        body.append('No engineering grades were requested for this book. Leave "strengths" and "concerns" empty.')
    return load("chapter"), "\n".join(body)


def purpose_of(unit: Unit, doc_purpose: str | None) -> str:
    return doc_purpose or unit.doc or outline(unit).purpose
