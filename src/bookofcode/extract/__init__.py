"""Turn one file into a FileInfo, choosing the reader by extension."""

from __future__ import annotations

import re
from pathlib import Path

from ..discover import is_test_path, language_of
from ..models import FileInfo
from . import others, python_lang, typescript
from .common import sha

DATA_NAME = re.compile(r"(translations?|messages|locales?|i18n|strings|fixtures?)", re.I)


def looks_like_data(path: str, text: str, loc: int) -> bool:
    """Big tables of strings (translations and the like) are summarised, not graded."""
    if loc < 300:
        return False
    quoted = sum(len(m.group(0)) for m in re.finditer(r"\"[^\"\n]{12,}\"|'[^'\n]{12,}'|`[^`\n]{12,}`", text))
    ratio = quoted / max(len(text), 1)
    return ratio > 0.45 or (DATA_NAME.search(Path(path).stem) is not None and ratio > 0.25)


def read_file(root: Path, rel: str) -> FileInfo | None:
    try:
        text = (root / rel).read_text("utf-8", errors="replace")
    except OSError:
        return None
    language = language_of(rel) or "text"
    is_test = is_test_path(rel)
    if language in {"typescript", "tsx", "javascript"}:
        info = typescript.extract(rel, text, language, is_test)
    elif language == "python":
        info = python_lang.extract(rel, text, is_test)
    elif language == "prisma":
        info = others.extract_prisma(rel, text)
    elif language == "sql":
        info = others.extract_sql(rel, text)
    elif language == "markdown":
        info = others.extract_markdown(rel, text)
    elif language == "config":
        info = others.extract_config(rel, text)
    else:
        info = others.extract_text(rel, text, language)
    info.is_test = is_test
    if language in {"typescript", "tsx", "javascript", "python"} and looks_like_data(rel, text, info.loc):
        info.is_data = True
        for unit in info.units:
            unit.trivial = True
    for unit in info.units:
        unit.is_test = is_test or unit.is_test
    if not info.text_hash:
        info.text_hash = sha(text)
    return info
