"""The contract every AI backend meets, plus cost estimates and the shared error types."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # None: not known (login mode), the client estimates from the price table


@dataclass
class Completion:
    text: str
    usage: Usage
    model: str
    provider: str
    cached: bool = False


class ProviderError(Exception):
    """A call failed in a way worth retrying (rate limit, timeout, overload)."""


class Cancelled(Exception):
    """The run was stopped; no new request is started."""


class FatalProviderError(Exception):
    """A call failed in a way retrying cannot fix (no key, no such model, not logged in)."""


class BudgetExceeded(Exception):
    pass


class Provider(Protocol):
    name: str
    model: str
    default_concurrency: int
    billed: bool  # False for login mode: no per-token bill

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion: ...


# Approximate list prices in US dollars per million tokens: (input, output). They differ by provider and change, so treat
# estimates as a guide and set the real figures under [ai.pricing] in bookofcode.toml.
PRICES: dict[str, tuple[float, float]] = {
    "claude-haiku": (1.0, 5.0),
    "claude-sonnet": (3.0, 15.0),
    "claude-opus": (5.0, 25.0),
    "claude-fable": (5.0, 25.0),
    "gpt-4o-mini": (0.15, 0.6),
    "gpt-4o": (2.5, 10.0),
    "gpt-5": (1.25, 10.0),
    "kimi-k2": (0.95, 4.0),
    "deepseek-v4-pro": (1.32, 3.96),
    "gemini-2.5-flash": (0.3, 2.5),
    "gemini-2.5-pro": (1.25, 10.0),
}


def price_for(model: str, overrides: dict[str, tuple[float, float]] | None = None) -> tuple[float, float]:
    table = {**PRICES, **(overrides or {})}
    lowered = model.lower()
    for prefix in sorted(table, key=len, reverse=True):
        if lowered.startswith(prefix) or prefix in lowered:
            return table[prefix]
    return (3.0, 15.0)


def estimate_tokens(text: str) -> int:
    """About four characters to a token for code. Good enough to plan a budget; the real count replaces it after a call."""
    return max(1, len(text) // 4)


def cost_of(usage: Usage, model: str, overrides: dict[str, tuple[float, float]] | None = None) -> float:
    if usage.cost_usd is not None:
        return usage.cost_usd
    price_in, price_out = price_for(model, overrides)
    return usage.input_tokens / 1e6 * price_in + usage.output_tokens / 1e6 * price_out
