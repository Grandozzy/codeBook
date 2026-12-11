"""Link the pieces: resolve imports to files, calls to units, and find who calls whom."""

from __future__ import annotations

import json
import posixpath
import re
from functools import lru_cache
from pathlib import PurePosixPath

from .models import FileInfo, Unit

TS_EXT = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".json")
TS_INDEX = ("/index.ts", "/index.tsx", "/index.js", "/index.jsx", "/index.mjs")


def _strip_json_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"(^|[^:\"'])//.*$", r"\1", text, flags=re.M)


class Resolver:
    """Resolves module specifiers to repo-relative file paths. Understands relative paths, tsconfig `paths`, workspace packages and Python modules."""

    def __init__(self, files: dict[str, FileInfo], root_reader=None) -> None:
        self.files = files
        self.paths = set(files)
        self._read = root_reader or (lambda rel: None)
        self.packages = self._workspace_packages()

    # ---- workspace packages (package.json name + exports) ----
    def _workspace_packages(self) -> dict[str, tuple[str, dict[str, str] | str | None]]:
        found: dict[str, tuple[str, dict[str, str] | str | None]] = {}
        for rel in self.paths:
            if not rel.endswith("package.json") or rel.count("/") > 2:
                continue
            raw = self._read(rel)
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except ValueError:
                continue
            name = data.get("name")
            if not name:
                continue
            base = str(PurePosixPath(rel).parent)
            exports = data.get("exports")
            main = data.get("main") or data.get("module")
            found[name] = (base, exports if exports else main)
        return found

    def _package(self, spec: str) -> str | None:
        for name, (base, exports) in self.packages.items():
            if spec != name and not spec.startswith(name + "/"):
                continue
            sub = "." + spec[len(name):]
            target: str | None = None
            if isinstance(exports, dict):
                entry = exports.get(sub)
                if isinstance(entry, dict):
                    entry = entry.get("import") or entry.get("default") or next(iter(entry.values()), None)
                if isinstance(entry, str):
                    target = entry
            elif isinstance(exports, str) and sub == ".":
                target = exports
            if target is None:
                for guess in (f"src{sub[1:]}", "src/index", "index"):
                    hit = self._file(f"{base}/{guess}".replace("//", "/"))
                    if hit:
                        return hit
                continue
            return self._file(str(PurePosixPath(base) / target.lstrip("./")))
        return None

    # ---- tsconfig paths ----
    @lru_cache(maxsize=256)  # noqa: B019
    def _tsconfig(self, directory: str) -> tuple[str, dict[str, list[str]]] | None:
        rel = f"{directory}/tsconfig.json" if directory else "tsconfig.json"
        if rel not in self.paths:
            return None
        raw = self._read(rel)
        if not raw:
            return None
        try:
            options = json.loads(_strip_json_comments(raw)).get("compilerOptions", {})
        except ValueError:
            return None
        base = options.get("baseUrl", ".")
        return str(PurePosixPath(directory) / base) if directory else base, options.get("paths") or {}

    def _alias(self, importer: str, spec: str) -> str | None:
        directory = str(PurePosixPath(importer).parent)
        while True:
            conf = self._tsconfig("" if directory == "." else directory)
            if conf and conf[1]:
                base, paths = conf
                for pattern, targets in paths.items():
                    star = pattern.endswith("*")
                    prefix = pattern[:-1] if star else pattern
                    if (star and spec.startswith(prefix)) or spec == pattern:
                        rest = spec[len(prefix):] if star else ""
                        for target in targets:
                            candidate = str(PurePosixPath(base) / (target[:-1] + rest if target.endswith("*") else target))
                            hit = self._file(PurePosixPath(candidate).as_posix().lstrip("./") if candidate.startswith("./") else candidate)
                            if hit:
                                return hit
            if directory in {"", "."}:
                return None
            directory = str(PurePosixPath(directory).parent)
            directory = "" if directory == "." else directory

    def _file(self, base: str) -> str | None:
        base = posixpath.normpath(base)
        if base.startswith("./"):
            base = base[2:]
        for ext in TS_EXT:
            if base + ext in self.paths and not (ext == "" and base.endswith("/")):
                return base + ext
        for index in TS_INDEX:
            if base + index in self.paths:
                return base + index
        return None

    def resolve(self, importer: str, spec: str, language: str) -> str | None:
        if language == "python":
            return self._python(importer, spec)
        if spec.startswith("."):
            return self._file(posixpath.normpath(posixpath.join(posixpath.dirname(importer), spec)))
        return self._alias(importer, spec) or self._package(spec)

    def _python(self, importer: str, spec: str) -> str | None:
        dots = len(spec) - len(spec.lstrip("."))
        name = spec.lstrip(".")
        if dots:
            base = PurePosixPath(importer).parent
            for _ in range(dots - 1):
                base = base.parent
            candidates = [posixpath.normpath(str(base / name.replace(".", "/")))] if name else [str(base)]
        else:
            module = name.replace(".", "/")
            candidates = [module, f"src/{module}"]
        for cand in candidates:
            for suffix in (".py", "/__init__.py"):
                path = (cand + suffix).lstrip("/")
                if path in self.paths:
                    return path
        return None


def link(files: dict[str, FileInfo], read=None) -> dict[str, Unit]:
    """Resolve imports and calls. Returns every unit by id, with `resolved_calls`, `callers` and `tested_by` filled in."""
    resolver = Resolver(files, read)
    units: dict[str, Unit] = {u.id: u for f in files.values() for u in f.units}
    by_file: dict[str, dict[str, Unit]] = {path: {u.name: u for u in info.units} for path, info in files.items()}

    for path, info in files.items():
        for imp in info.imports:
            imp.resolved = resolver.resolve(path, imp.module, info.language)

    def find_export(target: str, name: str, seen: set[str] | None = None, depth: int = 0) -> Unit | None:
        seen = seen or set()
        if target in seen or depth > 5 or target not in files:
            return None
        seen.add(target)
        direct = by_file.get(target, {}).get(name)
        if direct is not None:
            return direct
        for imp in files[target].imports:
            if imp.kind == "reexport" and imp.resolved and (not imp.names or name in imp.names):
                hit = find_export(imp.resolved, name, seen, depth + 1)
                if hit is not None:
                    return hit
        return None

    for path, info in files.items():
        local = by_file[path]
        named: dict[str, tuple[str, str]] = {}  # local name -> (target file, exported name)
        default: dict[str, str] = {}
        namespaces: dict[str, str] = {}
        for imp in info.imports:
            if not imp.resolved or imp.kind in {"reexport"}:
                continue
            for n in imp.names:
                named[n] = (imp.resolved, n)
            if imp.default:
                default[imp.default] = imp.resolved
            if imp.namespace:
                namespaces[imp.namespace] = imp.resolved
        for unit in info.units:
            resolved: list[str] = []
            seen: set[str] = set()
            for call in [*unit.calls, *unit.renders]:
                head = re.split(r"[.]", call)[0]
                tail = call.split(".")[-1]
                target: Unit | None = None
                if head in named:
                    file, exported = named[head]
                    target = find_export(file, exported)
                elif head in default:
                    candidates = [u for u in files[default[head]].units if u.exported and not u.container]
                    target = next((u for u in candidates if u.name == "default"), candidates[0] if len(candidates) == 1 else None)
                elif head in namespaces and "." in call:
                    target = find_export(namespaces[head], call.split(".")[1])
                elif head == "this" and "." in unit.name:
                    target = local.get(f"{unit.name.rsplit('.', 1)[0]}.{tail}")
                else:
                    target = local.get(head) or local.get(call)
                if target is not None and target.id != unit.id and target.id not in seen:
                    seen.add(target.id)
                    resolved.append(target.id)
            unit.resolved_calls = resolved

    for unit in units.values():
        for callee in unit.resolved_calls:
            if callee in units:
                units[callee].callers.append(unit.id)

    # tests: a test file that imports a file covers its exported units, or the named ones
    for path, info in files.items():
        if not info.is_test:
            continue
        for imp in info.imports:
            if not imp.resolved or imp.resolved not in files:
                continue
            target_units = files[imp.resolved].units
            wanted = set(imp.names) | ({imp.default} if imp.default else set())
            for unit in target_units:
                covered = (not wanted and unit.exported) or unit.name in wanted or unit.name.split(".")[0] in wanted
                if covered and path not in unit.tested_by:
                    unit.tested_by.append(path)
    return units
