"""One place every AI call goes through: cache first, then the budget, then the provider with retries, then validation."""

from __future__ import annotations

import json
import random
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from .base import (
    BudgetExceeded,
    Cancelled,
    Completion,
    FatalProviderError,
    Provider,
    ProviderError,
    cost_of,
    estimate_tokens,
)
from .cache import Cache

T = TypeVar("T", bound=BaseModel)


@dataclass
class Spend:
    calls: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    failures: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


def extract_json(text: str) -> object:
    """Pull one JSON value out of an answer that may be wrapped in a code fence or a sentence."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.S)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start != -1 and end > start:
            return json.loads(cleaned[start : end + 1])
        raise


class AIClient:
    def __init__(self, provider: Provider, cache: Cache | None, budget_usd: float = 0.0, prices: dict[str, tuple[float, float]] | None = None, version: str = "1", sleep=time.sleep) -> None:
        self.provider = provider
        self.cache = cache
        self.budget = budget_usd
        self.prices = prices
        self.version = version
        self.spend = Spend()
        self.should_stop: Callable[[], bool] = lambda: False  # set during a run so Stop and Ctrl-C start no new requests
        self._sleep = sleep

    def _record(self, completion: Completion) -> None:
        with self.spend.lock:
            if completion.cached:
                self.spend.cache_hits += 1
                return
            self.spend.calls += 1
            self.spend.input_tokens += completion.usage.input_tokens
            self.spend.output_tokens += completion.usage.output_tokens
            self.spend.cost_usd += cost_of(completion.usage, completion.model, self.prices)

    def _check_budget(self, system: str, user: str, max_tokens: int) -> None:
        if not self.budget:
            return
        planned = cost_of(type("U", (), {"input_tokens": estimate_tokens(system + user), "output_tokens": max_tokens // 2, "cost_usd": None})(), self.provider.model, self.prices)  # type: ignore[arg-type]
        with self.spend.lock:
            if self.spend.cost_usd + planned > self.budget:
                raise BudgetExceeded(f"The budget of ${self.budget:.2f} would be passed (spent ${self.spend.cost_usd:.2f}).")

    def ask(self, stage: str, system: str, user: str, max_tokens: int = 2000, fresh: bool = False) -> Completion:
        key = Cache.key(stage, self.version, self.provider.name, self.provider.model, system, user) if self.cache else ""
        if self.cache and not fresh:
            hit = self.cache.get(key)
            if hit is not None:
                self._record(hit)
                return hit
        self._check_budget(system, user, max_tokens)
        if self.should_stop():
            raise Cancelled("stopped")
        delay = 2.0
        last: Exception | None = None
        for attempt in range(4):
            try:
                completion = self.provider.complete(system, user, max_tokens)
            except ProviderError as error:
                last = error
                with self.spend.lock:
                    self.spend.failures += 1
                if attempt == 3:
                    break
                self._sleep(delay + random.random())
                delay *= 2
                if self.should_stop():
                    raise Cancelled("stopped") from None
                continue
            if self.cache:
                self.cache.put(key, completion)
            self._record(completion)
            return completion
        raise FatalProviderError(f"The AI service kept failing: {last}")

    def _forget(self, stage: str, system: str, user: str) -> None:
        if self.cache:
            self.cache.delete(Cache.key(stage, self.version, self.provider.name, self.provider.model, system, user))

    def ask_json(self, stage: str, system: str, user: str, model_cls: type[T], max_tokens: int = 2000, fresh: bool = False) -> tuple[T, Completion]:
        """Ask for JSON that fits `model_cls`. One repair attempt, telling the AI what was wrong, then give up."""
        completion = self.ask(stage, system, user, max_tokens, fresh)
        try:
            return model_cls.model_validate(extract_json(completion.text)), completion
        except (ValueError, ValidationError) as error:
            self._forget(stage, system, user)  # a broken answer must not be served from the cache next time
            repair = f"{user}\n\nYour previous answer could not be used ({str(error)[:300]}). Answer again with ONLY the JSON object, matching the schema exactly."
            second = self.ask(stage + ":repair", system, repair, max_tokens, fresh)
            try:
                return model_cls.model_validate(extract_json(second.text)), second
            except (ValueError, ValidationError) as final:
                self._forget(stage + ":repair", system, repair)
                raise ProviderError(f"The AI returned an answer that did not fit the schema: {str(final)[:200]}") from final
