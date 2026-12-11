"""Turn the scan and the documentation into plain dictionaries a template (or the Markdown writer) can print."""

from __future__ import annotations

import re
from typing import Any

from ..extract.common import slugify
from ..features import Chapter
from ..models import Unit
from ..outline import outline, template
from ..scan import Scan
from ..schemas import GRADE_LABEL, UnitDoc

GRADE_CLASS = {"UNDER": "under", "BEST": "best", "OVER": "over"}
ORIGIN_LABEL = {"ai": "Pseudocode", "outline": "Outline of facts (no AI)", "template": "Summary"}


def stable_anchor(unit_id: str) -> str:
    import hashlib

    return slugify(unit_id.split("::")[-1])[:48] + "-" + hashlib.sha1(unit_id.encode()).hexdigest()[:6]


def href(unit: Unit, relative: bool = True) -> str:
    return f"{unit.feature}.html#{stable_anchor(unit.id)}"


def _metrics_text(unit: Unit) -> str:
    m = unit.metrics
    return f"{m.loc} lines · complexity {m.cyclomatic} · nesting {m.max_nesting} · {m.params} inputs · {m.calls} calls"


def _evidence(unit: Unit, grade) -> list[dict[str, Any]]:
    lines = unit.source.splitlines()
    out = []
    for item in grade.evidence:
        text = ""
        if item.lines:
            start = max(item.lines[0] - unit.start_line, 0)
            end = max((item.lines[-1] if len(item.lines) > 1 else item.lines[0]) - unit.start_line + 1, start + 1)
            text = "\n".join(lines[start:end])[:400]
        out.append({"lines": item.lines, "note": item.note, "code": text, "quote": item.quote})
    return out


def unit_view(unit: Unit, doc: UnitDoc | None, scan: Scan) -> dict[str, Any]:
    if doc and doc.pseudocode:
        pseudo = doc.pseudocode
        origin = doc.origin
    else:
        pseudo = template(unit) if unit.trivial or unit.kind in {"type", "constant", "model", "sql", "chunk", "test"} else outline(unit)
        origin = "template" if unit.trivial or unit.kind in {"type", "constant", "model", "sql", "chunk", "test"} else "outline"
    grade = doc.grade if doc else None
    flags = list(doc.flags) if doc else []
    if scan.files[unit.path].parse_error:
        flags.append("Read with recovery: the code reader could not fully understand this file, so facts here may be incomplete.")
    view: dict[str, Any] = {
        "id": unit.id,
        "anchor": stable_anchor(unit.id),
        "name": unit.name,
        "kind": unit.kind,
        "path": unit.path,
        "lines": f"{unit.start_line}-{unit.end_line}",
        "signature": unit.signature,
        "exported": unit.exported,
        "purpose": pseudo.purpose,
        "pseudocode": pseudo.as_text(),
        "notes": pseudo.notes,
        "origin": origin,
        "origin_label": ORIGIN_LABEL[origin],
        "metrics": _metrics_text(unit),
        "high_complexity": unit.metrics.cyclomatic >= 15 or unit.metrics.max_nesting >= 5,
        "calls": [{"name": scan.units[c].name, "href": href(scan.units[c])} for c in unit.resolved_calls if c in scan.units][:20],
        "callers": [{"name": scan.units[c].name, "href": href(scan.units[c])} for c in unit.callers if c in scan.units and not scan.units[c].is_test][:20],
        "tested_by": unit.tested_by[:6],
        "flags": flags,
        "grade": None,
        "second": None,
        "area": unit.area,
    }
    if grade:
        view["grade"] = {
            "code": grade.grade,
            "label": GRADE_LABEL[grade.grade],
            "cls": GRADE_CLASS[grade.grade],
            "intent": grade.intent,
            "alternatives": [a.model_dump() for a in grade.alternatives],
            "chosen": grade.chosen,
            "checked": grade.checked,
            "reason": grade.reason,
            "evidence": _evidence(unit, grade),
            "suggestion": grade.suggestion,
            "recommendations": grade.recommendations,
            "confidence": grade.confidence,
        }
    if doc and doc.second_opinion:
        view["second"] = {"label": GRADE_LABEL[doc.second_opinion.grade], "agrees": doc.second_opinion.grade == (grade.grade if grade else None), "reason": doc.second_opinion.reason}
    return view


def chapter_view(chapter: Chapter, scan: Scan, docs: dict[str, UnitDoc], chapter_docs: dict[str, Any] | None = None) -> dict[str, Any]:
    chapter_docs = chapter_docs or {}
    cdoc = chapter_docs.get(chapter.slug)
    titles = cdoc.flow_titles if cdoc else {}

    def views(ids: list[str]) -> list[dict[str, Any]]:
        return [unit_view(scan.units[i], docs.get(i), scan) for i in ids if i in scan.units]

    flows = []
    for flow in chapter.flows:
        flows.append({"title": titles.get(flow.entry, flow.title), "entry": flow.entry, "units": views(flow.unit_ids)})
    tally = {"UNDER": 0, "BEST": 0, "OVER": 0, "ungraded": 0}
    for ids in [*(f.unit_ids for f in chapter.flows), chapter.supporting]:
        for i in ids:
            d = docs.get(i)
            tally[d.grade.grade if d and d.grade else "ungraded"] += 1
    return {
        "slug": chapter.slug,
        "title": chapter.title,
        "areas": chapter.areas,
        "summary": (cdoc.summary if cdoc and cdoc.summary else chapter.summary),
        "rollup": cdoc.rollup.model_dump() if cdoc and cdoc.rollup else None,
        "files": len(chapter.files),
        "loc": chapter.loc,
        "flows": flows,
        "supporting": views(chapter.supporting),
        "shapes": views(chapter.shapes),
        "tests": views(chapter.tests),
        "tally": tally,
        "part": chapter.part,
        "file_list": sorted(chapter.files),
    }


def search_entries(chapters: list[dict[str, Any]]) -> list[dict[str, str]]:
    entries = []
    for chapter in chapters:
        entries.append({"t": chapter["title"], "u": f"{chapter['slug']}.html", "k": "chapter", "c": chapter["title"], "g": "", "s": chapter["summary"][:140]})
        groups = [*(f["units"] for f in chapter["flows"]), chapter["supporting"], chapter["shapes"]]
        for group in groups:
            for unit in group:
                entries.append({
                    "t": unit["name"], "u": f"{chapter['slug']}.html#{unit['anchor']}", "k": unit["kind"], "c": chapter["title"],
                    "g": unit["grade"]["code"] if unit["grade"] else "", "s": re.sub(r"\s+", " ", unit["purpose"])[:140],
                })
    return entries
