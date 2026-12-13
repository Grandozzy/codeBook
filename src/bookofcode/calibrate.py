"""Check an AI against six small cases whose right grade is known. Costs a few cents. Run it with your own key before trusting a model."""

from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path

from .ai.base import FatalProviderError
from .ai.client import AIClient
from .ai.providers import make_provider
from .ai.stages import grade_prompt, validate_grade
from .config import Config
from .scan import run_scan
from .schemas import Grade

CASES = Path(__file__).parent / "calibration"
EXPECT = {"under": "UNDER", "over": "OVER", "best": "BEST"}


def run(provider_name: str, model: str = "", repeat: int = 1, base_url: str = "", extra_body: dict | None = None) -> int:
    """Returns 0 when at least 80% of the grades are right, 1 when not, 2 when the provider cannot be used."""
    try:
        provider = make_provider(provider_name, model, "", extra_body, base_url)
    except FatalProviderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    client = AIClient(provider, None)  # type: ignore[arg-type]
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder) / "calibration"
        shutil.copytree(CASES, work)
        scan = run_scan(work, Config())
    print(f"Grading six known cases with {client.provider.name} ({client.provider.model})...\n")
    right = total = 0
    try:
        for unit in sorted((u for u in scan.units.values() if u.kind == "function"), key=lambda u: u.path):
            expected = EXPECT[Path(unit.path).name.split("_")[0]]
            for _ in range(repeat):
                system, user = grade_prompt(unit, scan.units, {}, None)
                grade, _c = client.ask_json("grade", system, user, Grade, 2200, fresh=True)
                grade, _flags = validate_grade(unit, grade)
                ok = grade.grade == expected
                right += ok
                total += 1
                print(f"{'OK ' if ok else 'BAD'} {Path(unit.path).name:<32} expected {expected:<5} got {grade.grade:<5} ({grade.confidence}) {grade.reason[:100]}")
    except FatalProviderError as error:
        print(f"\nerror: {error}", file=sys.stderr)
        return 2
    spend = client.spend
    print(f"\n{right} of {total} correct · about ${spend.cost_usd:.2f} · {spend.input_tokens:,} tokens in, {spend.output_tokens:,} out")
    if right < total * 0.8:
        print("This model disagrees with the known answers too often to trust its grades. Treat its book as a rough guide, or try another model.")
    return 0 if right >= total * 0.8 else 1
