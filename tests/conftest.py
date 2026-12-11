from __future__ import annotations

import json
from pathlib import Path

import pytest

TS_PROJECT = {
    "tsconfig.json": json.dumps({"compilerOptions": {"baseUrl": ".", "paths": {"~/*": ["./src/*"]}}}),
    "package.json": json.dumps({"name": "demo"}),
    "src/features/matches/README.md": "# Matches\n\nExecutives matched to a client's project.\n",
    "src/features/matches/lib/score.ts": (
        "/** Scores one executive for a project, 0 to 1. */\n"
        "export function scoreMatch(skills: string[], needs: string[]): number {\n"
        "  if (needs.length === 0) return 0;\n"
        "  let hits = 0;\n"
        "  for (const need of needs) {\n"
        "    if (skills.includes(need) && need.length > 2) hits += 1;\n"
        "  }\n"
        "  return hits / needs.length;\n"
        "}\n"
        "export const MIN_SCORE = 0.5;\n"
        "export type Row = { name: string; score: number };\n"
    ),
    "src/features/matches/hooks.ts": (
        "import { scoreMatch, MIN_SCORE } from './lib/score';\n"
        "import { fetchExecutives } from '~/server/services/matches/fetch';\n"
        "export function useMatches(skills: string[], needs: string[]) {\n"
        "  const rows = fetchExecutives(needs).map((e) => ({ name: e.name, score: scoreMatch(skills, e.needs) }));\n"
        "  return rows.filter((r) => r.score >= MIN_SCORE);\n"
        "}\n"
    ),
    "src/features/matches/components/MatchesPage.tsx": (
        "import { useMatches } from '../hooks';\n"
        "export function MatchesPage() {\n"
        "  const rows = useMatches([], []);\n"
        "  return <ul>{rows.map((r) => <Row key={r.name} row={r} />)}</ul>;\n"
        "}\n"
        "function Row({ row }: { row: { name: string } }) { return <li>{row.name}</li>; }\n"
    ),
    "src/server/services/matches/fetch.ts": (
        "export function fetchExecutives(needs: string[]) {\n"
        "  return needs.map((n) => ({ name: n, needs: [n] }));\n"
        "}\n"
    ),
    "src/server/trpc/procedures/matches/getMatches.ts": (
        "import { fetchExecutives } from '~/server/services/matches/fetch';\n"
        "export const getMatches = baseProcedure.input(z.object({})).query(async ({ input }) => {\n"
        "  const user = await requireAuth();\n"
        "  return fetchExecutives([]);\n"
        "});\n"
    ),
    "src/__tests__/score.test.ts": (
        "import { scoreMatch } from '~/features/matches/lib/score';\n"
        "describe('scoreMatch', () => {\n  it('is zero with no needs', () => {});\n  it('counts hits', () => {});\n});\n"
    ),
    "package-lock.json": "{}",
    ".env": "SECRET=1",
}


@pytest.fixture
def ts_project(tmp_path: Path) -> Path:
    for rel, text in TS_PROJECT.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, "utf-8")
    (tmp_path / ".gitignore").write_text("ignored/\n", "utf-8")
    (tmp_path / "ignored").mkdir()
    (tmp_path / "ignored" / "x.ts").write_text("export const x = 1;", "utf-8")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0")
    return tmp_path
