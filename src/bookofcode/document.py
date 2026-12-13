"""Stages 5 and 6: write pseudocode and grade, for the units worth it, in parallel, resumable and capped by a budget."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from .ai.base import BudgetExceeded, Cancelled, FatalProviderError, ProviderError, estimate_tokens, price_for
from .ai.client import AIClient
from .ai.stages import (
    ChapterAI,
    challenge_prompt,
    chapter_prompt,
    coverage_misses,
    grade_prompt,
    pseudocode_prompt,
    purpose_of,
    validate_grade,
)
from .config import AIConfig
from .features import BEHAVIOUR
from .models import Unit
from .outline import template
from .scan import Scan
from .schemas import Challenge, ChapterDoc, Grade, Pseudocode, UnitDoc

Event = dict[str, object]


def source_hash(unit: Unit) -> str:
    return hashlib.sha1(f"{unit.signature}\0{unit.source}".encode()).hexdigest()[:16]


class Store:
    """The documentation so far, on disk. Written as it goes, so a stopped run resumes without repeating work."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.docs: dict[str, UnitDoc] = {}
        self.hashes: dict[str, str] = {}
        self.chapters: dict[str, ChapterDoc] = {}
        self._lock = threading.Lock()
        self._load()

    def _load(self) -> None:
        path = self.folder / "docs.json"
        if path.exists():
            try:
                raw = json.loads(path.read_text("utf-8"))
                self.docs = {k: UnitDoc.model_validate(v["doc"]) for k, v in raw.items()}
                self.hashes = {k: v["hash"] for k, v in raw.items()}
            except (ValueError, KeyError):
                self.docs, self.hashes = {}, {}
        chapters = self.folder / "chapters.json"
        if chapters.exists():
            try:
                self.chapters = {k: ChapterDoc.model_validate(v) for k, v in json.loads(chapters.read_text("utf-8")).items()}
            except ValueError:
                self.chapters = {}

    def current(self, unit: Unit) -> UnitDoc | None:
        """The stored doc, only if the code has not changed since."""
        doc = self.docs.get(unit.id)
        return doc if doc and self.hashes.get(unit.id) == source_hash(unit) else None

    def put(self, unit: Unit, doc: UnitDoc) -> None:
        with self._lock:
            self.docs[unit.id] = doc
            self.hashes[unit.id] = source_hash(unit)

    def save(self) -> None:
        with self._lock:
            payload = {k: {"hash": self.hashes.get(k, ""), "doc": v.model_dump()} for k, v in self.docs.items()}
            chapters = {k: v.model_dump() for k, v in self.chapters.items()}
        for name, data in (("docs.json", payload), ("chapters.json", chapters)):
            tmp = self.folder / f"{name}.tmp"
            tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
            tmp.replace(self.folder / name)


@dataclass
class Estimate:
    pseudocode_calls: int = 0
    grade_calls: int = 0
    chapter_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    skipped_trivial: int = 0
    already_done: int = 0
    billed: bool = True

    @property
    def calls(self) -> int:
        return self.pseudocode_calls + self.grade_calls + self.chapter_calls


@dataclass
class Result:
    documented: int = 0
    graded: int = 0
    failed: int = 0
    chapters: int = 0
    stopped_for: str = ""  # "", "budget", "cancelled", "provider"
    errors: list[str] = field(default_factory=list)


def is_documentable(unit: Unit, scan: Scan) -> bool:
    return unit.kind in BEHAVIOUR and not unit.trivial and not unit.container and not unit.is_test and not scan.files[unit.path].is_data


def wants_grade(unit: Unit, config: AIConfig) -> bool:
    if not config.grade:
        return False
    m = unit.metrics
    return m.loc >= config.min_loc_to_grade or m.cyclomatic >= 3 or m.calls >= 4


class Documenter:
    def __init__(self, scan: Scan, config: AIConfig, client: AIClient | None, store: Store, second: AIClient | None = None, progress: Callable[[Event], None] | None = None, challenger: AIClient | None = None) -> None:
        self.scan, self.config, self.client, self.second, self.store = scan, config, client, second, store
        self.challenger = challenger
        self.progress = progress or (lambda _e: None)
        self.cancel = threading.Event()
        self._purposes: dict[str, str] = {}
        self._done = 0
        self._total = 0
        self._lock = threading.Lock()

    def _chapter_done(self, slug: str) -> bool:
        """A chapter written without grades is out of date once grading is switched on."""
        existing = self.store.chapters.get(slug)
        return existing is not None and (existing.graded or not self.config.grade)

    # ---- planning ----
    def targets(self, only: set[str] | None = None) -> list[Unit]:
        units = [u for u in self.scan.units.values() if is_documentable(u, self.scan) and (only is None or u.id in only)]
        return sorted(units, key=lambda u: (u.path, u.start_line))

    def estimate(self, model: str, prices: dict[str, tuple[float, float]] | None = None, billed: bool = True, only: set[str] | None = None, chapters: set[str] | None = None) -> Estimate:
        est = Estimate(billed=billed)
        price_in, price_out = price_for(model, prices)
        for unit in self.targets(only):
            if self.store.current(unit) and self.store.current(unit).pseudocode and (not wants_grade(unit, self.config) or self.store.current(unit).grade):  # type: ignore[union-attr]
                est.already_done += 1
                continue
            current = self.store.current(unit)
            if current is None or current.pseudocode is None:  # pseudocode already written is never asked for again
                system, user = pseudocode_prompt(unit)
                est.pseudocode_calls += 1
                est.input_tokens += estimate_tokens(system + user)
                est.output_tokens += min(900, 140 + unit.metrics.loc * 3)
            if wants_grade(unit, self.config):
                gsystem, guser = grade_prompt(unit, self.scan.units, {}, None)
                est.grade_calls += 1
                est.input_tokens += estimate_tokens(gsystem + guser) + 250
                est.output_tokens += 650
                # about a third of grades are not BEST and get a challenge pass
                est.input_tokens += estimate_tokens(gsystem + guser) // 3
                est.output_tokens += 90
        for chapter in self.scan.book.chapters:
            if chapter.flows and not self._chapter_done(chapter.slug) and (chapters is None or chapter.slug in chapters):
                est.chapter_calls += 1
                est.input_tokens += 400 + 60 * len(chapter.flows)
                est.output_tokens += 450
        est.skipped_trivial = sum(1 for u in self.scan.units.values() if not is_documentable(u, self.scan))
        est.cost_usd = est.input_tokens / 1e6 * price_in + est.output_tokens / 1e6 * price_out if billed else 0.0
        return est

    # ---- running ----
    def _emit(self, stage: str, unit: str = "") -> None:
        with self._lock:
            spend = self.client.spend if self.client else None
            self.progress({
                "stage": stage, "done": self._done, "total": self._total, "unit": unit,
                "cost": round(spend.cost_usd, 4) if spend else 0.0, "calls": spend.calls if spend else 0, "cache_hits": spend.cache_hits if spend else 0,
            })

    def _document(self, unit: Unit, result: Result) -> None:
        assert self.client is not None
        if self.cancel.is_set():
            return
        existing = self.store.current(unit)
        doc = existing or UnitDoc(unit_id=unit.id, origin="ai", provider=self.client.provider.name)
        try:
            if doc.pseudocode is None:
                system, user = pseudocode_prompt(unit)
                pseudo, _ = self.client.ask_json("pseudocode", system, user, Pseudocode, 1800)
                missing = coverage_misses(unit, pseudo)
                if missing:
                    again = f"{user}\n\nYour first version left out: {', '.join(missing)}. Write it again so every call and decision in the facts appears."
                    pseudo2, _ = self.client.ask_json("pseudocode:coverage", system, again, Pseudocode, 1800)
                    pseudo, missing = pseudo2, coverage_misses(unit, pseudo2)
                if missing:
                    doc.flags.append("The pseudocode may leave out: " + ", ".join(missing) + ".")
                doc.pseudocode, doc.origin = pseudo, "ai"
                result.documented += 1
            self._purposes[unit.id] = doc.pseudocode.purpose if doc.pseudocode else ""
            if wants_grade(unit, self.config) and doc.grade is None:
                gsystem, guser = grade_prompt(unit, self.scan.units, self._purposes, doc.pseudocode)
                grade, _ = self.client.ask_json("grade", gsystem, guser, Grade, 2200)
                grade, flags = validate_grade(unit, grade)
                if flags:
                    again = f"{guser}\n\nPlease answer again. {' '.join(flags)} Every evidence item needs the line numbers AND a quote copied exactly from those lines. Only claim what the quoted code actually shows; if you cannot quote it, it is not there."
                    regrade, _ = self.client.ask_json("grade:citations", gsystem, again, Grade, 2200)
                    grade, flags = validate_grade(unit, regrade)
                doc.flags.extend(flags)
                if grade.grade != "BEST" and self.config.verify_findings:
                    # A finding is only as good as its reasoning. Ask for the opposite case before showing it.
                    csystem, cuser = challenge_prompt(unit, grade)
                    verdict, _ = (self.challenger or self.client).ask_json("challenge", csystem, cuser, Challenge, 800)
                    if not verdict.holds:
                        doc.flags.append(f"Disputed on review: {verdict.reason}")
                        grade = grade.model_copy(update={"confidence": "low"})
                if grade.confidence == "low":
                    doc.flags.append("The AI reported low confidence in this grade.")
                doc.grade = grade
                result.graded += 1
                if self.second is not None:
                    other, _ = self.second.ask_json("grade", gsystem, guser, Grade, 2200)
                    doc.second_opinion, _flags = validate_grade(unit, other)
                    if doc.second_opinion.grade != grade.grade:
                        doc.flags.append(f"A second opinion ({self.second.provider.name}) graded this {doc.second_opinion.grade.lower()}.")
            self.store.put(unit, doc)
        except Cancelled:
            pass  # stopped on purpose; whatever finished before is already stored
        except BudgetExceeded:
            result.stopped_for = "budget"
            self.cancel.set()
        except FatalProviderError as error:
            result.stopped_for = "provider"
            result.errors.append(str(error))
            self.cancel.set()
        except ProviderError as error:
            result.failed += 1
            result.errors.append(f"{unit.name}: {error}")
        finally:
            with self._lock:
                self._done += 1
            self._emit("units", unit.name)

    def run(self, workers: int = 0, only: set[str] | None = None, chapters: set[str] | None = None) -> Result:
        if self.client is None:
            raise FatalProviderError("No AI provider is set. Use --provider, or run `bookofcode book` for the free version.")
        result = Result()
        todo = self.targets(only)
        for unit in self.scan.units.values():
            simple = unit.trivial or unit.container or unit.is_test or unit.kind not in BEHAVIOUR
            if simple and self.store.docs.get(unit.id) is None:
                self.store.put(unit, UnitDoc(unit_id=unit.id, pseudocode=template(unit), origin="template"))
        self._total = len(todo)
        self._emit("start")
        workers = workers or self.config.concurrency or self.client.provider.default_concurrency
        pool = ThreadPoolExecutor(max_workers=max(1, workers))
        clients = [c for c in (self.client, self.second, self.challenger) if c is not None]
        for c in clients:
            c.should_stop = self.cancel.is_set
        try:
            futures = []
            for index, unit in enumerate(todo):
                futures.append(pool.submit(self._document, unit, result))
                if index % 40 == 39:
                    self.store.save()
            for future in futures:
                future.result()
        except KeyboardInterrupt:
            # Ctrl-C: stop asking for more, let the requests already in flight finish, keep everything done so far.
            self.cancel.set()
            result.stopped_for = "interrupted"
            self._emit("stopping")
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            for c in clients:
                c.should_stop = lambda: False  # later single re-grades from the live app must still work
        self.store.save()
        if not self.cancel.is_set():
            self._chapters(result, chapters)
            self.store.save()
        elif not result.stopped_for:
            result.stopped_for = "cancelled"
        self._emit("done")
        return result

    def regrade(self, unit_id: str, client: AIClient | None = None) -> UnitDoc:
        """Grade one unit again, ignoring the cache. With another client this is a second opinion on the same code."""
        unit = self.scan.units[unit_id]
        active = client or self.client
        if active is None:
            raise FatalProviderError("No AI provider is set.")
        doc = self.store.docs.get(unit_id) or UnitDoc(unit_id=unit_id, pseudocode=None, origin="ai", provider=active.provider.name)
        system, user = grade_prompt(unit, self.scan.units, self._purposes, doc.pseudocode)
        grade, _ = active.ask_json("grade", system, user, Grade, 2200, fresh=True)
        grade, flags = validate_grade(unit, grade)
        if client is not None and client is not self.client and doc.grade is not None:
            doc.second_opinion = grade
            doc.flags = [f for f in doc.flags if "second opinion" not in f]
            if grade.grade != doc.grade.grade:
                doc.flags.append(f"A second opinion ({active.provider.name}) graded this {grade.grade.lower()}.")
        else:
            doc.grade, doc.flags = grade, [f for f in doc.flags if "citations" not in f and "tied to" not in f] + flags
        self.store.put(unit, doc)
        self.store.save()
        return doc

    def _chapters(self, result: Result, only: set[str] | None = None) -> None:
        assert self.client is not None
        chapters = [c for c in self.scan.book.chapters if c.flows and not self._chapter_done(c.slug) and (only is None or c.slug in only)]
        self._done, self._total = 0, len(chapters)
        for chapter in chapters:
            if self.cancel.is_set():
                break
            flows = []
            for flow in chapter.flows:
                entry = self.scan.units[flow.entry]
                doc = self.store.docs.get(entry.id)
                grades = ", ".join(sorted({self.store.docs[i].grade.grade for i in flow.unit_ids if i in self.store.docs and self.store.docs[i].grade})) or "ungraded"  # type: ignore[union-attr]
                flows.append((entry.id, entry.name, purpose_of(entry, doc.pseudocode.purpose if doc and doc.pseudocode else None), grades))
            system, user = chapter_prompt(chapter.title, flows, chapter.summary, self.config.grade)
            try:
                answer, _ = self.client.ask_json("chapter", system, user, ChapterAI, 1200)
                self.store.chapters[chapter.slug] = answer.to_doc(self.config.grade)
                result.chapters += 1
            except BudgetExceeded:
                result.stopped_for = "budget"
                break
            except (ProviderError, FatalProviderError) as error:
                result.errors.append(f"chapter {chapter.title}: {error}")
            self._done += 1
            self._emit("chapters", chapter.title)
