"""Write the book: Markdown and static HTML from the same views. The HTML opens from disk with no server."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..scan import Scan
from ..schemas import ChapterDoc, UnitDoc
from .markdown import write_markdown
from .views import chapter_view, search_entries, stable_anchor

HERE = Path(__file__).parent


def build_views(scan: Scan, docs: dict[str, UnitDoc], chapter_docs: dict[str, ChapterDoc] | None = None) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
    chapters = [chapter_view(c, scan, docs, chapter_docs) for c in scan.book.chapters]
    toc = [{"name": part, "chapters": [c for c in chapters if c["part"] == part]} for part in scan.book.parts]
    totals = {"UNDER": 0, "BEST": 0, "OVER": 0, "ungraded": 0}
    for c in chapters:
        for key in totals:
            totals[key] += c["tally"][key]
    totals["graded"] = totals["UNDER"] + totals["BEST"] + totals["OVER"]  # type: ignore[assignment]
    return chapters, toc, totals


def render_book(scan: Scan, docs: dict[str, UnitDoc], out: Path, chapter_docs: dict[str, ChapterDoc] | None = None, live: bool = False, token: str = "", changes: list[dict[str, str]] | None = None, units: dict | None = None) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    chapters, toc, totals = build_views(scan, docs, chapter_docs)
    env = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
    common = {"book_title": scan.title, "toc": toc, "stats": scan.stats(), "live": live, "totals": totals, "token": token, "has_changes": bool(changes)}
    assets = out / "assets"
    assets.mkdir(exist_ok=True)
    for name in ("book.css", "book.js"):
        shutil.copy(HERE / "static" / name, assets / name)
    (assets / "index.js").write_text("window.BOOK_INDEX=" + json.dumps(search_entries(chapters), ensure_ascii=False) + ";", "utf-8")
    (out / "index.html").write_text(env.get_template("index.html").render(page_title="Contents", current="", **common), "utf-8")
    flat = [c for part in toc for c in part["chapters"]]
    for position, chapter in enumerate(flat):
        html = env.get_template("chapter.html").render(
            page_title=chapter["title"], current=chapter["slug"], c=chapter,
            prev=flat[position - 1] if position else None, next=flat[position + 1] if position + 1 < len(flat) else None, **common,
        )
        (out / f"{chapter['slug']}.html").write_text(html, "utf-8")
    if changes:
        rows = []
        for change in changes:
            unit = scan.units.get(change["unit"])
            rows.append({**change, "name": unit.name if unit else change["unit"], "href": f"{unit.feature}.html#{stable_anchor(unit.id)}" if unit else "", "chapter": unit.feature if unit else ""})
        (out / "changes.html").write_text(env.get_template("changes.html").render(page_title="Changes since last run", current="", rows=rows, **common), "utf-8")
    write_markdown(scan, chapters, toc, totals, out / "markdown")
    return out
