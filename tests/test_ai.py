from __future__ import annotations

import json
import re

import pytest

from bookofcode.ai.base import FatalProviderError, ProviderError
from bookofcode.ai.cache import Cache
from bookofcode.ai.client import AIClient, extract_json
from bookofcode.ai.providers import FakeProvider
from bookofcode.config import AIConfig, Config
from bookofcode.document import Documenter, Store
from bookofcode.render import render_book
from bookofcode.scan import run_scan
from bookofcode.schemas import Pseudocode


def fake_answer(system: str, user: str, *, skip_calls: bool = False, grade: str = "BEST", cite: int | None = None, dispute_all: bool = False) -> str:
    if "second reviewer" in system:
        return json.dumps({"holds": not dispute_all, "reason": "The language allows this." if dispute_all else "Agreed."})
    if "plain-language pseudocode" in system:
        calls = re.search(r"calls \(all, exact\): (.*)", user).group(1)
        names = [] if skip_calls or calls == "none" else [c.strip() for c in calls.split(",")]
        steps = [{"indent": 0, "text": f"CALL `{n}`"} for n in names] or [{"indent": 0, "text": "RETURN a value"}]
        return json.dumps({"purpose": "Does a thing.", "steps": steps, "notes": []})
    if "senior engineer" in system:
        start = int(re.search(r"\(lines (\d+)-(\d+)\)", user).group(1))
        line = cite if cite is not None else start
        shown = re.search(rf"^\s*{line} \| (.*)$", user, re.M)
        quote = shown.group(1).strip()[:40] if shown else "nothing"
        evidence = [] if grade == "BEST" else [{"lines": [line, line], "quote": quote, "note": "see here"}]
        return json.dumps({
            "intent": "Do the thing.", "alternatives": [{"approach": "loop", "cost": "O(n)", "tradeoff": "simple"}], "chosen": "loop",
            "grade": grade, "reason": "Because.", "evidence": evidence, "suggestion": "No change needed." if grade == "BEST" else "Do better.",
            "recommendations": [], "confidence": "high",
        })
    return json.dumps({"summary": "A feature.", "strengths": ["simple"], "concerns": [], "flow_titles": {}})


def make(scan, tmp_path, answer=fake_answer, budget=0.0, cfg=None):
    provider = FakeProvider(answer)
    client = AIClient(provider, Cache(tmp_path / "cache.db"), budget, sleep=lambda _s: None)
    return provider, client, Documenter(scan, cfg or AIConfig(provider="fake"), client, Store(tmp_path / "store"))


@pytest.fixture
def scan(ts_project):
    return run_scan(ts_project, Config())


def test_extract_json_handles_fences_and_sentences():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('Sure! {"a": 2} hope that helps') == {"a": 2}
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_second_run_makes_no_ai_calls(scan, tmp_path):
    provider, client, doc = make(scan, tmp_path)
    first = doc.run(workers=1)
    assert first.documented > 0 and first.graded > 0 and provider.calls > 0
    # a brand new client and a fresh store: only the cache is shared
    provider2 = FakeProvider(fake_answer)
    client2 = AIClient(provider2, Cache(tmp_path / "cache.db"), 0.0, sleep=lambda _s: None)
    doc2 = Documenter(scan, AIConfig(provider="fake"), client2, Store(tmp_path / "fresh-store"))
    doc2.run(workers=1)
    assert provider2.calls == 0 and client2.spend.cache_hits > 0


def test_resume_skips_units_already_done(scan, tmp_path):
    provider, _client, doc = make(scan, tmp_path)
    doc.run(workers=1)
    # same store, no cache: nothing should be asked again, because the code has not changed
    client = AIClient(FakeProvider(fake_answer), None, 0.0)
    again = Documenter(scan, AIConfig(provider="fake"), client, doc.store)
    result = again.run(workers=1)
    assert result.documented == 0 and result.graded == 0 and client.provider.calls <= len(scan.book.chapters)  # type: ignore[attr-defined]


def test_budget_stops_cleanly_and_can_resume(scan, tmp_path):
    cfg = AIConfig(provider="fake")
    _p, client, doc = make(scan, tmp_path, budget=0.0000001, cfg=cfg)
    result = doc.run(workers=1)
    assert result.stopped_for == "budget"
    done = len(doc.store.docs)
    # raise the cap and go again: it continues, it does not start over
    provider2, client2, doc2 = make(scan, tmp_path, budget=0.0, cfg=cfg)
    result2 = doc2.run(workers=1)
    assert not result2.stopped_for and len(doc2.store.docs) >= done


def test_retries_then_succeeds_and_gives_up_on_fatal(tmp_path):
    attempts = {"n": 0}

    class Flaky(FakeProvider):
        def complete(self, system, user, max_tokens=2000):
            attempts["n"] += 1
            if attempts["n"] < 3:
                raise ProviderError("rate limited")
            return super().complete(system, user, max_tokens)

    client = AIClient(Flaky(lambda s, u: '{"purpose": "x", "steps": [{"indent": 0, "text": "RETURN"}]}'), None, sleep=lambda _s: None)
    answer, _ = client.ask_json("t", "s", "u", Pseudocode)
    assert answer.purpose == "x" and attempts["n"] == 3

    class Dead(FakeProvider):
        def complete(self, *a, **k):
            raise ProviderError("down")

    with pytest.raises(FatalProviderError):
        AIClient(Dead(lambda s, u: ""), None, sleep=lambda _s: None).ask("t", "s", "u")


def test_malformed_answer_is_repaired_once(tmp_path):
    replies = iter(["not json at all", '{"purpose": "ok", "steps": [{"indent": 0, "text": "RETURN"}]}'])
    client = AIClient(FakeProvider(lambda s, u: next(replies)), None, sleep=lambda _s: None)
    answer, _ = client.ask_json("t", "s", "u", Pseudocode)
    assert answer.purpose == "ok"


def test_pseudocode_must_mention_every_call_or_is_flagged(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, answer=lambda s, u: fake_answer(s, u, skip_calls=True))
    doc.run(workers=1)
    hook = doc.store.docs["src/features/matches/hooks.ts::useMatches"]
    assert any("may leave out" in f for f in hook.flags)

    # asked again with the misses named, a good answer clears it
    seen = {"again": 0}

    def answer(system, user):
        if "left out" in user:
            seen["again"] += 1
            return fake_answer(system, user)
        return fake_answer(system, user, skip_calls=True)

    scan2 = scan
    _p2, _c2, doc2 = make(scan2, tmp_path / "b", answer=answer)
    doc2.run(workers=1)
    assert seen["again"] > 0
    assert not any("may leave out" in f for f in doc2.store.docs["src/features/matches/hooks.ts::useMatches"].flags)


def test_citations_outside_the_code_are_rejected(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, answer=lambda s, u: fake_answer(s, u, grade="UNDER", cite=9999))
    doc.run(workers=1)
    graded = [d for d in doc.store.docs.values() if d.grade]
    assert graded and all(d.grade.confidence == "low" for d in graded)
    assert all(any("could not be tied" in f for f in d.flags) for d in graded)


def test_a_quote_that_is_not_on_the_cited_lines_is_dropped(scan, tmp_path):
    """A claim with real line numbers but invented support: the AI said a call was made twice, and the code shows it is not."""

    def answer(system, user):
        data = json.loads(fake_answer(system, user, grade="UNDER")) if "senior engineer" in system else None
        if data is None:
            return fake_answer(system, user)
        data["evidence"] = [{"lines": data["evidence"][0]["lines"], "quote": "this code does not exist anywhere", "note": "called twice"}]
        return json.dumps(data)

    _p, _c, doc = make(scan, tmp_path, answer=answer)
    doc.run(workers=1)
    graded = [d for d in doc.store.docs.values() if d.grade]
    assert graded and all(not d.grade.evidence and d.grade.confidence == "low" for d in graded)
    assert all(any("was not found" in f for f in d.flags) for d in graded)


def test_quotes_match_ignoring_whitespace_only(scan):
    from bookofcode.ai.stages import quote_is_real

    unit = scan.units["src/features/matches/lib/score.ts::scoreMatch"]
    line = unit.start_line + 1  # the `if (needs.length === 0) return 0;` line
    assert quote_is_real(unit, [line], "if (needs.length===0)   return 0")
    assert not quote_is_real(unit, [line], "hits += 1")  # real code, but not on that line
    assert not quote_is_real(unit, [line], "")
    assert not quote_is_real(unit, [], "return 0")


def test_valid_citations_are_kept(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, answer=lambda s, u: fake_answer(s, u, grade="OVER"))
    doc.run(workers=1)
    graded = [d for d in doc.store.docs.values() if d.grade]
    assert graded and all(d.grade.evidence and d.grade.confidence == "high" for d in graded)


def test_second_opinion_disagreement_is_flagged(scan, tmp_path):
    first = FakeProvider(lambda s, u: fake_answer(s, u, grade="BEST"))
    second = FakeProvider(lambda s, u: fake_answer(s, u, grade="OVER"), model="fake-2")
    second.name = "fake-b"
    store = Store(tmp_path / "store")
    doc = Documenter(scan, AIConfig(provider="fake"), AIClient(first, None), store, AIClient(second, None))
    doc.run(workers=1)
    flagged = [d for d in store.docs.values() if d.grade and d.second_opinion]
    assert flagged and all(any("second opinion" in f for f in d.flags) for d in flagged)


def test_estimate_asks_nothing_and_counts_work(scan, tmp_path):
    provider, _c, doc = make(scan, tmp_path)
    est = doc.estimate("claude-haiku-4-5")
    assert provider.calls == 0 and est.pseudocode_calls > 0 and est.cost_usd > 0 and est.skipped_trivial > 0


def test_trivial_units_never_reach_the_ai(scan, tmp_path):
    seen: list[str] = []

    def answer(system, user):
        seen.append(user)
        return fake_answer(system, user)

    _p, _c, doc = make(scan, tmp_path, answer=answer)
    doc.run(workers=1)
    assert not any("MIN_SCORE =" in u and "kind: constant" in u for u in seen)
    assert doc.store.docs["src/features/matches/lib/score.ts::Row"].origin == "template"


def test_book_shows_grades_pseudocode_and_markdown(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, answer=lambda s, u: fake_answer(s, u, grade="OVER"))
    doc.run(workers=1)
    out = tmp_path / "book"
    render_book(scan, doc.store.docs, out, doc.store.chapters)
    html = (out / "matches.html").read_text()
    assert "Over-engineered" in html and "CALL" in html and "advisory" in html and "A feature." in html
    assert "http://" not in html.replace("http://www.w3.org", "") and "https://" not in html  # opens offline, no external files
    md = (out / "markdown" / "matches.md").read_text()
    assert "**Over-engineered**" in md and "```text" in md
    assert "window.BOOK_INDEX" in (out / "assets" / "index.js").read_text()


def test_book_without_ai_is_honest_about_it(scan, tmp_path):
    out = tmp_path / "book"
    render_book(scan, {}, out)
    html = (out / "matches.html").read_text()
    assert "Outline of facts (no AI)" in html and "Over-engineered" not in html


def test_a_finding_that_fails_the_challenge_is_marked_disputed_and_low_confidence(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, answer=lambda s, u: fake_answer(s, u, grade="UNDER", dispute_all=True))
    doc.run(workers=1)
    graded = [d for d in doc.store.docs.values() if d.grade]
    assert graded and all(d.grade.confidence == "low" for d in graded)
    assert all(any(f.startswith("Disputed on review: The language allows this.") for f in d.flags) for d in graded)


def test_a_finding_that_survives_is_left_alone_and_best_grades_are_never_challenged(scan, tmp_path):
    asked: list[str] = []

    def answer(system, user):
        if "second reviewer" in system:
            asked.append(user)
        return fake_answer(system, user, grade="UNDER")

    _p, _c, doc = make(scan, tmp_path, answer=answer)
    doc.run(workers=1)
    assert asked and not any(f.startswith("Disputed") for d in doc.store.docs.values() for f in d.flags)
    asked.clear()

    def best(system, user):
        if "second reviewer" in system:
            asked.append(user)
        return fake_answer(system, user, grade="BEST")

    _p2, _c2, doc2 = make(scan, tmp_path / "b", answer=best)
    doc2.run(workers=1)
    assert not asked


def test_a_separate_challenger_does_the_challenging_not_the_grader(scan, tmp_path):
    grader = FakeProvider(lambda s, u: fake_answer(s, u, grade="UNDER"), model="small")
    challenger = FakeProvider(lambda s, u: fake_answer(s, u, dispute_all=True), model="large")
    store = Store(tmp_path / "store")
    doc = Documenter(scan, AIConfig(provider="fake"), AIClient(grader, None), store, challenger=AIClient(challenger, None))
    doc.run(workers=1)
    assert challenger.calls > 0
    graded = [d for d in store.docs.values() if d.grade]
    assert graded and all(any(f.startswith("Disputed") for f in d.flags) for d in graded)
    from bookofcode.ai.providers import default_challenge_model

    assert default_challenge_model("claude-cli") == "claude-sonnet-5-5" and default_challenge_model("openai") == ""


# ---- --no-grade: pseudocode and chapters without grades, and grades can be added later ----


def test_no_grade_writes_pseudocode_and_chapters_but_never_asks_for_a_grade(scan, tmp_path):
    seen: list[str] = []

    def answer(system, user):
        seen.append(system)
        return fake_answer(system, user, grade="OVER")

    _p, _c, doc = make(scan, tmp_path, answer=answer, cfg=AIConfig(provider="fake", grade=False))
    result = doc.run(workers=1)
    assert result.documented > 0 and result.graded == 0 and result.chapters > 0
    assert not any("senior engineer" in s or "second reviewer" in s for s in seen)
    assert all(d.grade is None for d in doc.store.docs.values()) and any(d.origin == "ai" and d.pseudocode for d in doc.store.docs.values())
    chapter = next(iter(doc.store.chapters.values()))
    assert chapter.graded is False and chapter.rollup and chapter.rollup.strengths == []  # the fake model offered "simple"; it is not kept


def test_no_grade_book_shows_pseudocode_and_no_grades_anywhere(scan, tmp_path):
    _p, _c, doc = make(scan, tmp_path, cfg=AIConfig(provider="fake", grade=False))
    doc.run(workers=1)
    out = tmp_path / "book"
    render_book(scan, doc.store.docs, out, doc.store.chapters)
    html = (out / "matches.html").read_text()
    assert "CALL" in html and "A feature." in html
    assert "advisory" not in html and "Best-engineered" not in html and "Under-engineered" not in html and "Over-engineered" not in html and "Done well" not in html
    assert "advisory" not in (out / "markdown" / "matches.md").read_text()


def test_no_grade_is_cheaper_and_estimates_no_grading(scan, tmp_path):
    _p, _c, graded = make(scan, tmp_path / "a")
    _p, _c, plain = make(scan, tmp_path / "b", cfg=AIConfig(provider="fake", grade=False))
    with_grades, without = graded.estimate("claude-haiku-4-5"), plain.estimate("claude-haiku-4-5")
    assert with_grades.grade_calls > 0 and without.grade_calls == 0
    assert without.pseudocode_calls == with_grades.pseudocode_calls and without.cost_usd < with_grades.cost_usd


def test_grades_can_be_added_later_without_paying_for_the_pseudocode_again(scan, tmp_path):
    seen: list[str] = []

    def answer(system, user):
        seen.append(system)
        return fake_answer(system, user, grade="OVER")

    store = tmp_path / "store"
    first = Documenter(scan, AIConfig(provider="fake", grade=False), AIClient(FakeProvider(answer), None), Store(store))
    first.run(workers=1)
    seen.clear()
    again = Documenter(scan, AIConfig(provider="fake"), AIClient(FakeProvider(answer), None), Store(store))
    est = again.estimate("claude-haiku-4-5")
    assert est.pseudocode_calls == 0 and est.grade_calls > 0 and est.chapter_calls > 0  # chapters are rewritten, they had no grades
    result = again.run(workers=1)
    assert result.documented == 0 and result.graded > 0
    assert not any("plain-language pseudocode" in s for s in seen)
    assert all(c.graded for c in again.store.chapters.values()) and next(iter(again.store.chapters.values())).rollup.strengths == ["simple"]  # type: ignore[union-attr]


def test_grading_then_switching_it_off_keeps_the_grades_and_does_not_rewrite_chapters(scan, tmp_path):
    store = tmp_path / "store"
    graded = Documenter(scan, AIConfig(provider="fake"), AIClient(FakeProvider(fake_answer), None), Store(store))
    graded.run(workers=1)
    plain = Documenter(scan, AIConfig(provider="fake", grade=False), AIClient(FakeProvider(fake_answer), None), Store(store))
    est = plain.estimate("claude-haiku-4-5")
    assert est.pseudocode_calls == 0 and est.grade_calls == 0 and est.chapter_calls == 0
    assert any(d.grade for d in plain.store.docs.values())


def test_the_no_grade_flag_works_from_the_command_line(ts_project, tmp_path, monkeypatch, capsys):
    from bookofcode import cli

    seen: list[str] = []

    def answer(system, user):
        seen.append(system)
        return fake_answer(system, user)

    monkeypatch.setattr(cli, "make_provider", lambda *a, **k: FakeProvider(answer))
    out = tmp_path / "book"
    code = cli.main(["run", str(ts_project), "--provider", "deepseek", "--no-grade", "--yes", "--out", str(out), "--state", str(tmp_path / "state")])
    shown = capsys.readouterr().out
    assert code == 0 and "grading requests            0" in shown and "graded 0" in shown
    assert not any("senior engineer" in s for s in seen) and "advisory" not in (out / "matches.html").read_text()


# ---- Ctrl-C and thinking models ----


def test_ctrl_c_stops_cleanly_keeps_what_is_done_and_reports_it(scan, tmp_path):
    import _thread
    import threading
    import time

    def slow(system, user):
        time.sleep(0.05)
        return fake_answer(system, user)

    _p, _c, doc = make(scan, tmp_path, answer=slow)
    timer = threading.Timer(0.12, _thread.interrupt_main)
    timer.start()
    result = doc.run(workers=1)  # must return, not raise KeyboardInterrupt
    timer.cancel()
    assert result.stopped_for == "interrupted" and result.chapters == 0
    assert (tmp_path / "store" / "docs.json").exists() and 0 < result.documented < len(doc.targets()) + 1


def test_no_thinking_adds_the_switch_only_for_models_that_think_by_default(tmp_path, capsys):
    from bookofcode import cli
    from bookofcode.config import Config

    for provider, expected in [("deepseek", {"thinking": {"type": "disabled"}}), ("kimi", {"thinking": {"type": "disabled"}}), ("anthropic", {})]:
        config = Config()
        config.ai.provider = provider
        args = cli.argparse.Namespace(no_thinking=True)
        cli._apply_thinking(config, args)
        assert config.ai.extra_body == expected
    assert "only applies" in capsys.readouterr().err
    config = Config()
    config.ai.provider = "deepseek"
    assert cli._thinks(config)
    cli._apply_thinking(config, cli.argparse.Namespace(no_thinking=True))
    assert not cli._thinks(config)


def test_the_estimate_warns_when_the_model_thinks(ts_project, tmp_path, monkeypatch, capsys):
    from bookofcode import cli

    monkeypatch.setattr(cli, "make_provider", lambda *a, **k: FakeProvider(fake_answer))
    base = ["estimate", str(ts_project), "--provider", "deepseek", "--state", str(tmp_path / "s")]
    cli.main(base)
    assert "thinks before it answers" in capsys.readouterr().out
    cli.main([*base, "--no-thinking"])
    assert "thinks before it answers" not in capsys.readouterr().out


def test_after_ctrl_c_no_new_requests_are_started_and_later_regrades_still_work(scan, tmp_path):
    import _thread
    import threading
    import time

    _p, _c, full = make(scan, tmp_path / "full")
    full.run(workers=1)
    full_calls = _p.calls

    def slow(system, user):
        time.sleep(0.05)
        return fake_answer(system, user)

    provider, client, doc = make(scan, tmp_path / "cut", answer=slow)
    threading.Timer(0.12, _thread.interrupt_main).start()
    doc.run(workers=4)
    calls_when_it_returned = provider.calls
    time.sleep(0.3)  # a run that "revives" would keep asking now
    assert provider.calls == calls_when_it_returned < full_calls
    assert client.should_stop() is False  # the stop signal is only for the run


def test_the_first_ctrl_c_tells_the_user_it_is_stopping(scan, tmp_path):
    import _thread
    import threading
    import time

    events: list[str] = []

    def slow(system, user):
        time.sleep(0.05)
        return fake_answer(system, user)

    provider = FakeProvider(slow)
    doc = Documenter(scan, AIConfig(provider="fake"), AIClient(provider, None), Store(tmp_path / "s"), progress=lambda e: events.append(e["stage"]))
    threading.Timer(0.1, _thread.interrupt_main).start()
    doc.run(workers=2)
    assert "stopping" in events


def test_an_unreadable_answer_is_not_kept_so_a_rerun_asks_again(tmp_path):
    from pydantic import BaseModel

    class Thing(BaseModel):
        a: int

    replies = iter(['{"a": 1,, broken', '{"a": 1,, still broken', '{"a": 7}'])
    provider = FakeProvider(lambda s, u: next(replies))
    client = AIClient(provider, Cache(tmp_path / "cache.db"), 0.0, sleep=lambda _s: None)
    with pytest.raises(ProviderError):
        client.ask_json("pseudocode", "sys", "user", Thing)  # first answer and the repair are both unreadable
    assert provider.calls == 2
    # before the fix, both broken answers sat in the cache and this second try failed again without asking anyone
    result, _ = client.ask_json("pseudocode", "sys", "user", Thing)
    assert result.a == 7 and provider.calls == 3
    # and a good answer is cached as before
    again, completion = client.ask_json("pseudocode", "sys", "user", Thing)
    assert again.a == 7 and provider.calls == 3 and completion.cached
