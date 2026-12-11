"""Stages 1 to 4 of the pipeline: discover, read, link and group. Free, exact, and fast; no AI is involved."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config
from .discover import discover
from .extract import read_file
from .features import Book, build_book
from .graph import link
from .models import FileInfo, Unit


@dataclass
class Scan:
    root: Path
    title: str
    files: dict[str, FileInfo]
    units: dict[str, Unit]
    book: Book
    skipped: dict[str, int] = field(default_factory=dict)
    seconds: float = 0.0

    def stats(self) -> dict[str, int]:
        languages: dict[str, int] = {}
        for info in self.files.values():
            languages[info.language] = languages.get(info.language, 0) + 1
        return {
            "files": len(self.files),
            "units": len(self.units),
            "loc": sum(f.loc for f in self.files.values()),
            "chapters": len(self.book.chapters),
            "parse_errors": sum(1 for f in self.files.values() if f.parse_error),
            **{f"files_{k}": v for k, v in sorted(languages.items())},
        }


def run_scan(root: Path, config: Config, progress: Callable[[str], None] | None = None) -> Scan:
    started = time.time()
    root = root.resolve()
    say = progress or (lambda _m: None)
    found = discover(root, config.exclude)
    say(f"Found {len(found.files)} files")
    files: dict[str, FileInfo] = {}
    for index, rel in enumerate(found.files, 1):
        info = read_file(root, rel)
        if info is not None:
            files[rel] = info
        if index % 500 == 0:
            say(f"Read {index} of {len(found.files)} files")

    def reader(rel: str) -> str | None:
        try:
            return (root / rel).read_text("utf-8", errors="replace")
        except OSError:
            return None

    units = link(files, reader)
    say(f"Linked {len(units)} units")
    title = config.title or root.name
    book = build_book(files, units, title, config.rules, config.aliases)
    say(f"Grouped into {len(book.chapters)} chapters")
    return Scan(root=root, title=title, files=files, units=units, book=book, skipped=found.skipped, seconds=time.time() - started)
