"""Grade the calibration set with a real AI and report how many it got right. Costs a few cents."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from bookofcode.ai.base import FatalProviderError
from bookofcode.ai.client import AIClient
from bookofcode.ai.providers import make_provider
from bookofcode.ai.stages import grade_prompt, validate_grade
from bookofcode.config import Config
from bookofcode.scan import run_scan
from bookofcode.schemas import Grade

EXPECT = {"under": "UNDER", "over": "OVER", "best": "BEST"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", default="claude-cli")
    parser.add_argument("--model", default="")
    parser.add_argument("--repeat", type=int, default=1, help="grade each case this many times to see how stable it is")
    args = parser.parse_args()
    here = Path(__file__).resolve().parent.parent / "calibration"
    try:
        provider = make_provider(args.provider, args.model)
    except FatalProviderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    client = AIClient(provider, None)  # type: ignore[arg-type]
    scan = run_scan(here, Config())
    right = total = 0
    for unit in sorted((u for u in scan.units.values() if u.kind == "function"), key=lambda u: u.path):
        expected = EXPECT[Path(unit.path).name.split("_")[0]]
        for _ in range(args.repeat):
            system, user = grade_prompt(unit, scan.units, {}, None)
            grade, _c = client.ask_json("grade", system, user, Grade, 2200, fresh=True)
            grade, _flags = validate_grade(unit, grade)
            ok = grade.grade == expected
            right += ok
            total += 1
            print(f"{'OK ' if ok else 'BAD'} {Path(unit.path).name:<32} expected {expected:<5} got {grade.grade:<5} ({grade.confidence}) {grade.reason[:110]}")
    print(f"\n{right} of {total} correct · spent about ${client.spend.cost_usd:.2f}")
    return 0 if right >= total * 0.8 else 1


if __name__ == "__main__":
    raise SystemExit(main())
