"""Prisma schemas, SQL, Markdown, config files and plain text: simple readers with no grammar needed."""

from __future__ import annotations

import json
import re
import tomllib

from ..models import FileInfo, Metrics, Unit
from .common import clean_comment, collapse, sha


def _info(path: str, text: str, language: str) -> FileInfo:
    return FileInfo(path=path, language=language, loc=text.count("\n") + 1, size=len(text.encode("utf-8", "replace")), text_hash=sha(text))


def extract_prisma(path: str, text: str) -> FileInfo:
    info = _info(path, text, "prisma")
    block = re.compile(r"^(model|enum|type|view)\s+(\w+)\s*\{", re.M)
    names = {m.group(2) for m in block.finditer(text)}
    for match in block.finditer(text):
        kind, name = match.group(1), match.group(2)
        start = match.start()
        end = text.find("\n}", match.end())
        end = len(text) if end == -1 else end + 2
        body = text[start:end]
        fields: list[str] = []
        relations: list[str] = []
        for line in body.splitlines()[1:-1]:
            stripped = line.strip()
            if not stripped or stripped.startswith("//") or stripped.startswith("@@"):
                continue
            parts = stripped.split()
            if len(parts) >= 2:
                fields.append(f"{parts[0]}: {parts[1]}")
                target = re.sub(r"[\[\]?]", "", parts[1])
                if target in names and target != name:
                    relations.append(target)
        start_line = text.count("\n", 0, start) + 1
        end_line = text.count("\n", 0, end) + 1
        unit = Unit(
            id=f"{path}::{name}", path=path, kind="model" if kind in {"model", "view", "type"} else "enum", name=name,
            start_line=start_line, end_line=end_line, source=body, signature=f"{kind} {name}", exported=True,
            params=fields, calls=sorted(set(relations)), metrics=Metrics(loc=end_line - start_line + 1, params=len(fields), calls=len(set(relations))),
            trivial=True, spec=[],
        )
        info.units.append(unit)
    return info


_SQL_KIND = re.compile(r"^\s*(create(?:\s+or\s+replace)?|alter|drop|insert|update|delete|comment\s+on)\s+(unique\s+)?(table|index|type|view|function|trigger|extension|schema|sequence|policy|column|enum)?\s*(?:if\s+(?:not\s+)?exists\s+)?(?:only\s+)?\"?([\w.]+)\"?", re.I)


def _split_sql(text: str) -> list[tuple[int, str]]:
    statements: list[tuple[int, str]] = []
    current: list[str] = []
    line_start = 1
    in_string = False
    in_dollar = False
    line = 1
    i = 0
    buf_start_line = 1
    while i < len(text):
        ch = text[i]
        if ch == "\n":
            line += 1
        if text.startswith("$$", i):
            in_dollar = not in_dollar
        elif ch == "'" and not in_dollar:
            in_string = not in_string
        current.append(ch)
        if ch == ";" and not in_string and not in_dollar:
            chunk = "".join(current).strip()
            if chunk:
                statements.append((buf_start_line, chunk))
            current = []
            buf_start_line = line
        i += 1
    tail = "".join(current).strip()
    if tail:
        statements.append((buf_start_line, tail))
    _ = line_start
    return statements


def extract_sql(path: str, text: str) -> FileInfo:
    info = _info(path, text, "sql")
    for index, (line, statement) in enumerate(_split_sql(text)):
        body = re.sub(r"--.*", "", statement).strip()
        if not body:
            continue
        match = _SQL_KIND.match(body)
        verb = (match.group(1).lower().split()[0] if match else "statement")
        noun = ((match.group(3) or "") if match else "").lower()
        target = match.group(4) if match else f"statement {index + 1}"
        name = f"{verb} {noun} {target}".replace("  ", " ").strip()
        loc = statement.count("\n") + 1
        info.units.append(Unit(
            id=f"{path}::{index + 1}:{name}", path=path, kind="sql", name=name, start_line=line, end_line=line + loc - 1,
            source=statement, signature=collapse(body.splitlines()[0], 160), exported=True, metrics=Metrics(loc=loc), trivial=True,
        ))
    return info


def extract_markdown(path: str, text: str) -> FileInfo:
    info = _info(path, text, "markdown")
    headings = [m.group(2).strip() for m in re.finditer(r"^(#{1,3})\s+(.+)$", text, re.M)]
    first_para = next((p.strip() for p in re.split(r"\n\s*\n", text) if p.strip() and not p.strip().startswith("#")), "")
    info.summary = collapse(f"{headings[0] + '. ' if headings else ''}{clean_comment(first_para)}", 600)
    info.exports = headings[:20]
    return info


def extract_config(path: str, text: str) -> FileInfo:
    info = _info(path, text, "config")
    keys: list[str] = []
    try:
        if path.endswith(".json"):
            data = json.loads(text)
            keys = list(data.keys())[:25] if isinstance(data, dict) else []
        elif path.endswith(".toml"):
            keys = list(tomllib.loads(text).keys())[:25]
        else:
            keys = [m.group(1) for m in re.finditer(r"^([A-Za-z_][\w-]*):", text, re.M)][:25]
    except (ValueError, tomllib.TOMLDecodeError):
        info.parse_error = True
    info.summary = collapse(f"Configuration. Top-level keys: {', '.join(keys)}" if keys else "Configuration file.", 300)
    info.exports = keys
    return info


def extract_text(path: str, text: str, language: str = "text", chunk_lines: int = 120) -> FileInfo:
    info = _info(path, text, language)
    lines = text.splitlines()
    for number, start in enumerate(range(0, len(lines), chunk_lines)):
        part = lines[start : start + chunk_lines]
        name = f"{path.rsplit('/', 1)[-1]} part {number + 1}"
        info.units.append(Unit(
            id=f"{path}::{name}", path=path, kind="chunk", name=name, start_line=start + 1, end_line=start + len(part),
            source="\n".join(part), signature=collapse(part[0] if part else "", 120), metrics=Metrics(loc=len(part)),
            trivial=language == "text" and path.endswith((".css", ".scss", ".html")),
        ))
    return info
