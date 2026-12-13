"""What the AI is asked to return, and what the book stores per unit. Validated, so a malformed answer is caught, not shown."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

GradeName = Literal["UNDER", "BEST", "OVER"]
GRADE_LABEL = {"UNDER": "Under-engineered", "BEST": "Best-engineered", "OVER": "Over-engineered"}


class PseudoStep(BaseModel):
    indent: int = Field(0, ge=0, le=8)
    text: str


class Pseudocode(BaseModel):
    purpose: str
    steps: list[PseudoStep]
    notes: list[str] = Field(default_factory=list)

    def as_text(self) -> str:
        return "\n".join(f"{'  ' * step.indent}{step.text}" for step in self.steps)


class Alternative(BaseModel):
    approach: str
    cost: str = ""
    tradeoff: str = ""


class Evidence(BaseModel):
    lines: list[int] = Field(default_factory=list)
    quote: str = ""  # code copied from those lines, checked against the real source
    note: str = ""


class Grade(BaseModel):
    intent: str
    alternatives: list[Alternative] = Field(default_factory=list)
    chosen: str = ""
    checked: list[str] = Field(default_factory=list)  # what was examined before grading, so a BEST is a claim with a basis
    grade: GradeName
    reason: str
    evidence: list[Evidence] = Field(default_factory=list)
    suggestion: str = ""
    recommendations: list[str] = Field(default_factory=list)
    confidence: Literal["low", "medium", "high"] = "medium"


class Challenge(BaseModel):
    holds: bool
    reason: str = ""


class Rollup(BaseModel):
    summary: str
    strengths: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)


class UnitDoc(BaseModel):
    unit_id: str
    pseudocode: Pseudocode | None = None
    grade: Grade | None = None
    origin: Literal["outline", "template", "ai"] = "outline"
    provider: str = ""
    flags: list[str] = Field(default_factory=list)  # coverage misses, invalid citations, low confidence
    second_opinion: Grade | None = None


class FlowDoc(BaseModel):
    title: str = ""
    summary: str = ""


class ChapterDoc(BaseModel):
    summary: str = ""
    rollup: Rollup | None = None
    flow_titles: dict[str, str] = Field(default_factory=dict)  # entry unit id -> better title
    graded: bool = True  # False when written without grades, so it is rewritten if grades are added later
