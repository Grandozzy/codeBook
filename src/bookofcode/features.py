"""Group files into features (chapters) and follow calls from entry points to find flows (sections)."""

from __future__ import annotations

import re
from collections import Counter, deque
from dataclasses import dataclass, field

from .extract.common import humanise, slugify
from .models import FileInfo, Unit

# (regex with a named group `feature`, area). The first match wins. Projects can add their own in bookofcode.toml.
DEFAULT_RULES: list[tuple[str, str]] = [
    (r"^apps/(?P<app>[^/]+)/(?:src/)?(?:features|modules)/(?P<feature>[^/]+)/", "{app}"),
    (r"^(?:src/)?(?:features|modules|domains)/(?P<feature>[^/]+)/", "web"),
    (r"^(?:src/)?server/services/(?P<feature>[^/]+)/", "server"),
    (r"^(?:src/)?server/(?:trpc/)?(?:procedures|routers|handlers|controllers)/(?P<feature>[^/]+)/", "server"),
    (r"^(?:src/)?(?:services|handlers|controllers|routers|workers|jobs)/(?P<feature>[^/]+)/", "server"),
    (r"^(?:src/)?(?:routes|pages|screens)/(?P<feature>[^/.]+)", "web"),
    (r"^apps/(?P<app>[^/]+)/(?:app|src/app)/(?P<feature>[^/.]+)", "{app}"),
    (r"^packages/(?P<feature>[^/]+)/", "shared"),
    (r"^(?P<feature>prisma|migrations|db)/", "data"),
]

AREA_ORDER = ["web", "server", "mobile", "shared", "data", "app", "config"]
KIND_RANK = {"route": 0, "component": 1, "hook": 2, "procedure": 3, "function": 4, "method": 5, "declaration": 6, "class": 7}
BEHAVIOUR = {"route", "component", "hook", "procedure", "function", "method", "declaration"}
SHAPES = {"type", "constant", "model", "sql", "chunk"}


@dataclass
class Flow:
    title: str
    entry: str  # unit id
    unit_ids: list[str] = field(default_factory=list)


@dataclass
class Chapter:
    slug: str
    title: str
    areas: list[str] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    flows: list[Flow] = field(default_factory=list)
    supporting: list[str] = field(default_factory=list)  # unit ids not reachable from any entry
    shapes: list[str] = field(default_factory=list)  # types, constants, schema models, sql
    tests: list[str] = field(default_factory=list)  # test unit ids
    summary: str = ""
    part: str = "Product features"
    loc: int = 0


@dataclass
class Book:
    title: str
    chapters: list[Chapter]
    parts: list[str]


def feature_key(slug: str) -> str:
    """Plural and singular folders are the same feature ('standalone-room' and 'standalone-rooms')."""
    return re.sub(r"(?<=[a-z])s$", "", slug)


def title_case(slug: str) -> str:
    text = slug.replace("-", " ").replace("_", " ").strip()
    return text[:1].upper() + text[1:]


def unit_title(unit: Unit) -> str:
    text = humanise(unit.name.split(".")[-1])
    if unit.kind == "hook" and text.startswith("use "):
        text = text[4:] + " (hook)"
    return text[:1].upper() + text[1:]


def _generic_feature(path: str) -> tuple[str, str]:
    parts = path.split("/")
    if len(parts) == 1:
        return "project-root", "config"
    top = parts[0]
    if top == "apps" and len(parts) >= 3:
        app = parts[1]
        inner = parts[3] if len(parts) > 4 and parts[2] in {"src", "app"} else None
        return (slugify(f"{app}-{inner}") if inner else slugify(f"{app}-app")), app
    if top in {"src", "lib", "app", "source", "backend", "frontend"} and len(parts) > 2:
        return slugify(parts[1]), "app"
    if top in {"scripts", ".github", "docker", "docs", "design"}:
        return slugify(top), "config"
    return slugify(top), "app"


def classify(path: str, rules: list[tuple[str, str]]) -> tuple[str, str]:
    for pattern, area in rules:
        match = re.match(pattern, path)
        if match:
            groups = match.groupdict()
            feature = groups.get("feature") or "project-root"
            return slugify(feature), area.format(**{k: v for k, v in groups.items() if v})
    return _generic_feature(path)


def build_book(files: dict[str, FileInfo], units: dict[str, Unit], title: str, extra_rules: list[tuple[str, str]] | None = None, aliases: dict[str, str] | None = None, root_readme: dict[str, str] | None = None) -> Book:
    rules = [*(extra_rules or []), *DEFAULT_RULES]
    aliases = aliases or {}
    assigned: dict[str, tuple[str, str]] = {}
    keys: dict[str, str] = {}  # feature key -> display slug
    for path, info in files.items():
        if info.is_test:
            continue
        slug, area = classify(path, rules)
        slug = aliases.get(slug, slug)
        key = feature_key(slug)
        keys.setdefault(key, slug)
        assigned[path] = (key, area)
    # tests join the feature of the source they exercise most
    for path, info in files.items():
        if not info.is_test:
            continue
        votes = Counter(assigned[imp.resolved][0] for imp in info.imports if imp.resolved in assigned)
        key = votes.most_common(1)[0][0] if votes else "cross-cutting-tests"
        keys.setdefault(key, key)
        assigned[path] = (key, "test")

    chapters: dict[str, Chapter] = {}
    for path, (key, area) in assigned.items():
        info = files[path]
        chapter = chapters.setdefault(key, Chapter(slug=keys[key], title=title_case(keys[key])))
        info.feature, info.area = chapter.slug, area
        chapter.files.append(path)
        chapter.loc += info.loc
        if area not in chapter.areas and area != "test":
            chapter.areas.append(area)
        for unit in info.units:
            unit.feature, unit.area = chapter.slug, area
        base = path.rsplit("/", 1)[-1].lower()
        if info.language == "markdown" and base.startswith("readme") and info.summary and not chapter.summary:
            chapter.summary = info.summary

    for chapter in chapters.values():
        chapter.areas.sort(key=lambda a: AREA_ORDER.index(a) if a in AREA_ORDER else 99)
        _build_flows(chapter, files, units)
        chapter.part = _part_of(chapter)
    ordered = sorted(chapters.values(), key=lambda c: (PART_ORDER.index(c.part), c.title.lower()))
    return Book(title=title, chapters=ordered, parts=[p for p in PART_ORDER if any(c.part == p for c in ordered)])


PART_ORDER = ["Product features", "Shared libraries", "Data model", "Tooling and configuration", "Tests and other"]


def _part_of(chapter: Chapter) -> str:
    areas = set(chapter.areas)
    if not areas:
        return "Tests and other"
    if areas <= {"data"}:
        return "Data model"
    if areas <= {"shared"}:
        return "Shared libraries"
    if areas <= {"config"}:
        return "Tooling and configuration"
    return "Product features"


def _build_flows(chapter: Chapter, files: dict[str, FileInfo], units: dict[str, Unit]) -> None:
    members = [u for path in chapter.files for u in files[path].units]
    chapter.tests = [u.id for u in members if u.is_test]
    live = [u for u in members if not u.is_test]
    chapter.shapes = [u.id for u in live if u.kind in SHAPES]
    behaviour = [u for u in live if u.kind in BEHAVIOUR]
    ids = {u.id for u in behaviour}
    inside_callers = {u.id: [c for c in u.callers if c in ids] for u in behaviour}

    def is_entry(u: Unit) -> bool:
        if not u.exported:
            return False
        if u.kind in {"route", "procedure"}:
            return True
        return not inside_callers[u.id]

    entries = sorted(
        (u for u in behaviour if is_entry(u)),
        key=lambda u: (AREA_ORDER.index(u.area) if u.area in AREA_ORDER else 99, KIND_RANK.get(u.kind, 9), u.path, u.start_line),
    )
    claimed: set[str] = set()
    for entry in entries:
        if entry.id in claimed:
            continue
        order: list[str] = []
        queue = deque([(entry.id, 0)])
        seen = {entry.id}
        while queue:
            current, depth = queue.popleft()
            if current in claimed:
                continue
            order.append(current)
            if depth >= 3:
                continue
            for callee in units[current].resolved_calls:
                if callee in ids and callee not in seen and callee not in claimed:
                    seen.add(callee)
                    queue.append((callee, depth + 1))
        claimed.update(order)
        chapter.flows.append(Flow(title=unit_title(entry), entry=entry.id, unit_ids=order))
    chapter.supporting = [u.id for u in sorted(behaviour, key=lambda u: (u.path, u.start_line)) if u.id not in claimed and not u.container]
