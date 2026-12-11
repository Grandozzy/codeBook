"""The same book as Markdown files, readable on GitHub and easy to diff."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..scan import Scan


def _unit_md(u: dict[str, Any]) -> list[str]:
    lines = [f"#### `{u['name']}` · {u['kind']}" + (f" · **{u['grade']['label']}**" if u["grade"] else ""), "", f"*{u['path']}:{u['lines']}*" + (f" · `{u['signature']}`" if u["signature"] else ""), "", u["purpose"], ""]
    if u["pseudocode"]:
        lines += [f"**{u['origin_label']}**", "", "```text", u["pseudocode"], "```", ""]
    g = u["grade"]
    if g:
        lines += [f"> **{g['label']}** (advisory, confidence {g['confidence']})", ">", f"> **Why.** {g['reason']}"]
        if g["suggestion"]:
            lines += [">", f"> **Suggestion.** {g['suggestion']}"]
        for i, rec in enumerate(g["recommendations"], 1):
            lines.append(f"> {i}. {rec}")
        lines.append("")
    for flag in u["flags"]:
        lines.append(f"> ⚠ {flag}")
    lines += [f"<sub>{u['metrics']}</sub>", ""]
    return lines


def write_markdown(scan: Scan, chapters: list[dict[str, Any]], toc: list[dict[str, Any]], totals: dict[str, int], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    stats = scan.stats()
    index = [f"# {scan.title}", "", f"{stats['chapters']} chapters · {stats['units']} pieces of code · {stats['files']} files · {stats['loc']:,} lines", ""]
    if totals["graded"]:
        index += [f"Grades: {totals['UNDER']} under-engineered · {totals['BEST']} best-engineered · {totals['OVER']} over-engineered (advisory).", ""]
    for part in toc:
        index += [f"## {part['name']}", ""]
        for c in part["chapters"]:
            index.append(f"- [{c['title']}]({c['slug']}.md) — {', '.join(c['areas'])}, {c['files']} files")
        index.append("")
    (out / "README.md").write_text("\n".join(index), "utf-8")
    for c in chapters:
        body = [f"# {c['title']}", "", f"*{', '.join(c['areas'])} · {c['files']} files · {c['loc']:,} lines*", ""]
        if c["summary"]:
            body += [f"> {c['summary']}", ""]
        for n, flow in enumerate(c["flows"], 1):
            body += [f"## {n}. {flow['title']}", ""]
            for u in flow["units"]:
                body += _unit_md(u)
        for title, group in (("Supporting code", c["supporting"]), ("Shapes, constants and data", c["shapes"]), ("How it is tested", c["tests"])):
            if group:
                body += [f"## {title}", ""]
                for u in group:
                    body += _unit_md(u)
        (out / f"{c['slug']}.md").write_text("\n".join(body), "utf-8")
