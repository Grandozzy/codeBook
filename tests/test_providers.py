from __future__ import annotations

import json
import subprocess

import pytest

from bookofcode.ai import providers
from bookofcode.ai.base import FatalProviderError, ProviderError, Usage, cost_of, estimate_tokens, price_for


def fake_run(captured: dict, stdout: str, code: int = 0):
    def run(command, **kwargs):
        captured["command"], captured["kwargs"] = command, kwargs
        return subprocess.CompletedProcess(command, code, stdout=stdout, stderr="")

    return run


def test_claude_login_mode_is_clean_and_thinking_is_off(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", lambda _n: "/usr/bin/claude")
    captured: dict = {}
    payload = {"result": '{"ok": true}', "usage": {"input_tokens": 5, "cache_creation_input_tokens": 10, "output_tokens": 7}, "total_cost_usd": 0.01, "is_error": False}
    monkeypatch.setattr(providers.subprocess, "run", fake_run(captured, json.dumps(payload)))
    completion = providers.ClaudeCLIProvider().complete("system text", "user text")
    command = captured["command"]
    assert completion.text == '{"ok": true}' and completion.usage.input_tokens == 15 and completion.usage.cost_usd == 0.01
    # no tools, no saved session, no project settings, and the prompt goes in on stdin, not on the command line
    for flag in ("--tools", "--no-session-persistence", "--disable-slash-commands", "--setting-sources"):
        assert flag in command
    assert "user text" not in command and captured["kwargs"]["input"] == "user text"
    assert captured["kwargs"]["env"]["MAX_THINKING_TOKENS"] == "0"
    assert captured["kwargs"]["cwd"] != "."  # run from an empty temporary folder


def test_claude_login_errors_are_classified(monkeypatch):
    monkeypatch.setattr(providers.shutil, "which", lambda _n: "/usr/bin/claude")
    monkeypatch.setattr(providers.subprocess, "run", fake_run({}, json.dumps({"is_error": True, "result": "Rate limit reached"})))
    with pytest.raises(ProviderError):
        providers.ClaudeCLIProvider().complete("s", "u")
    monkeypatch.setattr(providers.subprocess, "run", fake_run({}, json.dumps({"is_error": True, "result": "Invalid API key"})))
    with pytest.raises(FatalProviderError):
        providers.ClaudeCLIProvider().complete("s", "u")
    monkeypatch.setattr(providers.shutil, "which", lambda _n: None)
    with pytest.raises(FatalProviderError):
        providers.ClaudeCLIProvider()


def test_api_providers_ask_for_a_key_instead_of_crashing(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(FatalProviderError):
        providers.make_provider("anthropic")
    with pytest.raises(FatalProviderError):
        providers.make_provider("nonsense")
    with pytest.raises(FatalProviderError):
        providers.make_provider("command", command="")


def test_command_provider_sends_the_prompt_on_stdin(monkeypatch):
    captured: dict = {}
    monkeypatch.setattr(providers.subprocess, "run", fake_run(captured, "answer"))
    completion = providers.CommandProvider("mytool --json").complete("SYS", "USR")
    assert completion.text == "answer" and "SYS" in captured["kwargs"]["input"] and "USR" in captured["kwargs"]["input"]


def test_prices_and_costs():
    assert price_for("claude-haiku-4-5-20251001") == (1.0, 5.0)
    assert price_for("unknown-model") == (3.0, 15.0)
    assert cost_of(Usage(1_000_000, 1_000_000), "claude-sonnet-5-5") == pytest.approx(18.0)
    assert cost_of(Usage(10, 10, 0.5), "anything") == 0.5  # a reported cost wins
    assert estimate_tokens("x" * 400) == 100
