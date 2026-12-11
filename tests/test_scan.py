from pathlib import Path

from bookofcode.config import Config
from bookofcode.discover import discover
from bookofcode.scan import run_scan


def test_discovery_skips_secrets_locks_binaries_and_ignored(ts_project: Path):
    found = discover(ts_project)
    assert "src/features/matches/hooks.ts" in found.files
    for hidden in (".env", "package-lock.json", "logo.png", "ignored/x.ts"):
        assert hidden not in found.files


def test_imports_calls_and_tests_are_linked(ts_project: Path):
    scan = run_scan(ts_project, Config())
    hook = scan.units["src/features/matches/hooks.ts::useMatches"]
    assert "src/features/matches/lib/score.ts::scoreMatch" in hook.resolved_calls  # relative import
    assert "src/server/services/matches/fetch.ts::fetchExecutives" in hook.resolved_calls  # tsconfig alias
    score = scan.units["src/features/matches/lib/score.ts::scoreMatch"]
    assert hook.id in score.callers and score.tested_by == ["src/__tests__/score.test.ts"]
    page = scan.units["src/features/matches/components/MatchesPage.tsx::MatchesPage"]
    assert hook.id in page.resolved_calls


def test_feature_chapter_joins_web_and_server_and_builds_flows(ts_project: Path):
    scan = run_scan(ts_project, Config())
    chapter = next(c for c in scan.book.chapters if c.slug == "matches")
    assert set(chapter.areas) == {"web", "server"} and chapter.summary.startswith("Matches.")
    titles = [f.title for f in chapter.flows]
    assert "Matches page" in titles and "Get matches" in titles
    page_flow = next(f for f in chapter.flows if f.title == "Matches page")
    assert [scan.units[i].name for i in page_flow.unit_ids][:2] == ["MatchesPage", "useMatches"]  # the entry, then what it uses
    assert chapter.tests  # the score test belongs to this chapter


def test_plural_and_singular_folders_are_one_chapter(tmp_path: Path):
    for rel in ("src/features/room/a.ts", "src/server/services/rooms/b.ts"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("export function f() { return 1; }\n", "utf-8")
    scan = run_scan(tmp_path, Config())
    assert [c.slug for c in scan.book.chapters if "room" in c.slug] == ["room"]


def test_user_alias_and_rules(tmp_path: Path):
    for rel in ("lib/billing/a.ts", "src/features/payments/b.ts"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("export function f() { return 1; }\n", "utf-8")
    config = Config(rules=[(r"^lib/(?P<feature>[^/]+)/", "server")], aliases={"billing": "payments"})
    scan = run_scan(tmp_path, config)
    chapter = next(c for c in scan.book.chapters if c.slug == "payments")
    assert set(chapter.areas) == {"server", "web"}
