"""Find the files to read. Uses git's own ignore rules when available, so the list matches what the project tracks."""

from __future__ import annotations

import fnmatch
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pathspec

# extension -> language. Anything not here is read as plain text chunks, or skipped if it looks binary.
LANGUAGES: dict[str, str] = {
    ".ts": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript",
    ".py": "python",
    ".sql": "sql",
    ".prisma": "prisma",
    ".md": "markdown", ".mdx": "markdown",
    ".json": "config", ".yml": "config", ".yaml": "config", ".toml": "config",
    ".sh": "text", ".bash": "text", ".zsh": "text",
    ".css": "text", ".scss": "text", ".html": "text",
}

ALWAYS_SKIP_DIRS = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", ".next", ".output", ".vinxi", ".expo",
    "coverage", ".turbo", ".cache", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".bookofcode", "Pods",
}
ALWAYS_SKIP_FILES = (
    "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "uv.lock", "Cargo.lock", "composer.lock",
    "*.min.js", "*.min.css", "*.map", "*.lock", ".env", ".env.*", "*.pem", "*.key", "*.p12", "*.keystore", "*.jks",
    "*-firebase-adminsdk-*.json", "google-services.json", "GoogleService-Info.plist",
)
MAX_BYTES = 1_500_000
TEST_PATTERNS = ("*.test.*", "*.spec.*", "test_*.py", "*_test.py")
TEST_DIRS = ("__tests__", "tests", "test", "__mocks__")


@dataclass
class Discovered:
    root: Path
    files: list[str] = field(default_factory=list)  # repo-relative, sorted
    skipped: dict[str, int] = field(default_factory=dict)  # reason -> count


def language_of(path: str) -> str | None:
    return LANGUAGES.get(Path(path).suffix.lower())


def is_test_path(path: str) -> bool:
    p = Path(path)
    if any(fnmatch.fnmatch(p.name, pattern) for pattern in TEST_PATTERNS):
        return True
    return any(part in TEST_DIRS for part in p.parts[:-1])


def _git_files(root: Path) -> list[str] | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            capture_output=True, check=True, timeout=60,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return sorted({name for name in out.decode("utf-8", "replace").split("\0") if name})


def _walk_files(root: Path, ignore: pathspec.PathSpec | None) -> list[str]:
    found: list[str] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        if ignore and ignore.match_file(rel):
            continue
        found.append(rel)
    return sorted(found)


def _extra_ignore(root: Path, patterns: list[str]) -> pathspec.PathSpec | None:
    lines = list(patterns)
    for name in (".gitignore", ".bookofcodeignore"):
        file = root / name
        if file.exists():
            lines += file.read_text("utf-8", "replace").splitlines()
    return pathspec.PathSpec.from_lines("gitwildmatch", lines) if lines else None


def discover(root: Path, exclude: list[str] | None = None, include_ext: set[str] | None = None) -> Discovered:
    """List every readable file under `root`, and count what was skipped and why."""
    root = root.resolve()
    result = Discovered(root=root)
    user_ignore = _extra_ignore(root, exclude or [])
    # `.bookofcodeignore` and user patterns apply on top of git's own list
    candidates = _git_files(root)
    if candidates is None:
        candidates = _walk_files(root, user_ignore)
        user_ignore = None

    def skip(reason: str) -> None:
        result.skipped[reason] = result.skipped.get(reason, 0) + 1

    for rel in candidates:
        parts = rel.split("/")
        name = parts[-1]
        if any(part in ALWAYS_SKIP_DIRS for part in parts[:-1]):
            skip("dependency or build folder")
            continue
        if any(fnmatch.fnmatch(name, pattern) for pattern in ALWAYS_SKIP_FILES):
            skip("lockfile, secret or generated file")
            continue
        if user_ignore and user_ignore.match_file(rel):
            skip("ignored by pattern")
            continue
        path = root / rel
        if not path.is_file():
            skip("not a file")
            continue
        ext = path.suffix.lower()
        if include_ext is not None and ext not in include_ext:
            skip("extension not selected")
            continue
        try:
            size = path.stat().st_size
        except OSError:
            skip("unreadable")
            continue
        if size == 0:
            skip("empty")
            continue
        if size > MAX_BYTES:
            skip("too large")
            continue
        if ext not in LANGUAGES:
            try:
                head = path.read_bytes()[:4096]
            except OSError:
                skip("unreadable")
                continue
            if b"\0" in head:
                skip("binary")
                continue
            if ext in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".svg"}:
                skip("image or font")
                continue
        result.files.append(rel)
    return result
