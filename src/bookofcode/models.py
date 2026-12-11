"""The data every stage passes along. Plain dataclasses so they serialise to JSON without ceremony."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class Import:
    module: str
    names: list[str] = field(default_factory=list)
    default: str | None = None
    namespace: str | None = None
    line: int = 0
    kind: str = "static"  # static | reexport | dynamic | require
    resolved: str | None = None  # repo-relative path once resolved


@dataclass
class Branch:
    kind: str  # if | else | switch | case | loop | ternary | try | catch | throw | logical | return
    line: int


@dataclass
class Metrics:
    loc: int = 0
    cyclomatic: int = 1
    max_nesting: int = 0
    params: int = 0
    calls: int = 0
    branches: int = 0


@dataclass
class Unit:
    id: str  # "path::Qualified.name"
    path: str
    kind: str  # function | component | hook | class | method | procedure | route | type | constant | sql | model | chunk | test
    name: str
    start_line: int
    end_line: int
    source: str
    signature: str = ""
    exported: bool = False
    params: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    renders: list[str] = field(default_factory=list)
    branches: list[Branch] = field(default_factory=list)
    metrics: Metrics = field(default_factory=Metrics)
    doc: str = ""
    container: bool = False  # a class, grouping its methods; not documented on its own
    trivial: bool = False  # documented from a template, never sent to the AI
    is_test: bool = False
    spec: list[str] = field(default_factory=list)  # test titles, for test units
    # filled in later
    resolved_calls: list[str] = field(default_factory=list)  # unit ids this unit calls
    callers: list[str] = field(default_factory=list)  # unit ids that call this unit
    tested_by: list[str] = field(default_factory=list)  # test file paths
    feature: str = ""
    area: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class FileInfo:
    path: str
    language: str  # typescript | tsx | javascript | python | sql | prisma | markdown | config | text
    loc: int
    size: int
    text_hash: str
    imports: list[Import] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)
    units: list[Unit] = field(default_factory=list)
    is_test: bool = False
    is_data: bool = False  # translation tables and the like: summarised, never graded
    is_barrel: bool = False  # only re-exports
    parse_error: bool = False
    summary: str = ""  # for markdown and config files
    feature: str = ""
    area: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
