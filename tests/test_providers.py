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


# ---- OpenAI-style services: OpenAI, Kimi, DeepSeek and anything compatible ----


class FakeOpenAIClient:
    """Stands in for the openai SDK client so no network or key is needed."""

    def __init__(self, replies):
        self.calls: list[dict] = []
        self._replies = iter(replies)
        outer = self

        class Completions:
            def create(self, **kwargs):
                outer.calls.append(kwargs)
                reply = next(outer._replies)
                if isinstance(reply, Exception):
                    raise reply
                return reply

        class Chat:
            completions = Completions()

        self.chat = Chat()


def reply(text: str, tokens=(11, 7)):
    from types import SimpleNamespace as NS

    return NS(choices=[NS(message=NS(content=text))], usage=NS(prompt_tokens=tokens[0], completion_tokens=tokens[1]))


def make(preset: str, client, **kwargs):
    return providers.OpenAIProvider(preset, client=client, **kwargs)


def test_presets_name_the_real_models_and_where_the_key_goes():
    assert providers.PRESETS["kimi"].model == "kimi-k2.6" and providers.PRESETS["kimi"].base_url == "https://api.moonshot.ai/v1"
    assert providers.PRESETS["deepseek"].model == "deepseek-v4-pro" and providers.PRESETS["deepseek"].base_url == "https://api.deepseek.com"
    assert providers.PRESETS["kimi"].key_envs == ("MOONSHOT_API_KEY", "KIMI_API_KEY") and providers.PRESETS["deepseek"].key_envs == ("DEEPSEEK_API_KEY",)
    assert {"kimi", "deepseek", "openai-compatible"} <= set(providers.PROVIDER_NAMES)


def test_compatible_services_use_max_tokens_with_room_to_think_and_openai_uses_its_own_name():
    client = FakeOpenAIClient([reply('{"a":1}')])
    out = make("deepseek", client).complete("sys", "user", 1000)
    call = client.calls[0]
    assert out.text == '{"a":1}' and call["model"] == "deepseek-v4-pro" and call["max_tokens"] == 4000 and "max_completion_tokens" not in call
    assert call["response_format"] == {"type": "json_object"} and call["messages"][0] == {"role": "system", "content": "sys"}
    plain = FakeOpenAIClient([reply("{}")])
    make("openai", plain).complete("s", "u", 1000)
    assert plain.calls[0]["max_completion_tokens"] == 1000 and "max_tokens" not in plain.calls[0]


def test_extra_request_fields_are_passed_through_for_switching_off_thinking():
    client = FakeOpenAIClient([reply("{}")])
    make("kimi", client, extra_body={"thinking": {"type": "disabled"}}).complete("s", "u")
    assert client.calls[0]["extra_body"] == {"thinking": {"type": "disabled"}}


def test_a_service_that_rejects_json_mode_is_retried_without_it():
    import openai

    rejection = openai.BadRequestError("response_format is not supported", response=_response(400), body=None)
    client = FakeOpenAIClient([rejection, reply("{}")])
    assert make("deepseek", client).complete("s", "u").text == "{}"
    assert "response_format" in client.calls[0] and "response_format" not in client.calls[1]


def _response(status: int):
    # The SDK has used httpx and, in newer versions, httpx2. Build the response with whichever it uses.
    try:
        import httpx2 as http
    except ImportError:
        import httpx as http
    return http.Response(status, request=http.Request("POST", "https://x.test"))


def test_errors_are_sorted_into_retry_and_stop():
    import openai

    for error, expected in [
        (openai.RateLimitError("slow down", response=_response(429), body=None), ProviderError),
        (openai.AuthenticationError("bad key", response=_response(401), body=None), FatalProviderError),
        (openai.NotFoundError("no such model", response=_response(404), body=None), FatalProviderError),
    ]:
        with pytest.raises(expected):
            make("kimi", FakeOpenAIClient([error])).complete("s", "u")


def test_an_empty_answer_from_a_thinking_model_is_a_retryable_error_not_a_silent_blank():
    with pytest.raises(ProviderError, match="thinking"):
        make("deepseek", FakeOpenAIClient([reply("   ")])).complete("s", "u")


def test_missing_keys_say_which_variable_to_set_and_never_print_a_key(monkeypatch):
    for name in ("MOONSHOT_API_KEY", "KIMI_API_KEY", "DEEPSEEK_API_KEY", "OPENAI_API_KEY", "OPENAI_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(FatalProviderError, match="MOONSHOT_API_KEY"):
        providers.make_provider("kimi")
    with pytest.raises(FatalProviderError, match="DEEPSEEK_API_KEY"):
        providers.make_provider("deepseek")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-123")
    with pytest.raises(FatalProviderError, match="OPENAI_BASE_URL") as info:
        providers.make_provider("openai-compatible", "some-model")
    assert "sk-secret-123" not in str(info.value)
    with pytest.raises(FatalProviderError, match="--model"):
        providers.make_provider("openai-compatible", "")


def test_keys_come_from_the_environment_and_the_address_can_be_overridden(monkeypatch):
    seen: dict = {}

    class Recorder:
        def __init__(self, **kwargs):
            seen.update(kwargs)

    import openai

    monkeypatch.setattr(openai, "OpenAI", Recorder)
    monkeypatch.setenv("KIMI_API_KEY", "k-1")
    monkeypatch.setenv("MOONSHOT_BASE_URL", "https://api.moonshot.cn/v1")
    providers.make_provider("kimi")
    assert seen["api_key"] == "k-1" and seen["base_url"] == "https://api.moonshot.cn/v1" and seen["max_retries"] == 0
    monkeypatch.setenv("DEEPSEEK_API_KEY", "d-1")
    providers.make_provider("deepseek")
    assert seen["api_key"] == "d-1" and seen["base_url"] == "https://api.deepseek.com"


def test_prices_for_these_models_are_known_and_can_be_overridden():
    assert price_for("kimi-k2.6") == (0.95, 4.0) and price_for("deepseek-v4-pro") == (1.32, 3.96)
    assert price_for("deepseek-v4-pro", {"deepseek-v4-pro": (0.5, 1.0)}) == (0.5, 1.0)


# ---- bookofcode calibrate: the self-test ships inside the package ----


def test_the_calibration_cases_ship_inside_the_package():
    from bookofcode import calibrate

    names = sorted(p.name for p in calibrate.CASES.glob("*.ts"))
    assert names == ["best_clamp.ts", "best_group_by.ts", "over_config_layers.ts", "over_strategy_iseven.ts", "under_money_floats.ts", "under_quadratic_dedupe.ts"]


def test_calibrate_scores_a_model_against_the_known_answers(monkeypatch, capsys):
    from bookofcode import calibrate
    class Stub:
        name, model = "fake", "fake-1"

    monkeypatch.setattr(calibrate, "make_provider", lambda *a, **k: Stub())
    monkeypatch.setattr(calibrate.AIClient, "ask_json", lambda self, stage, system, user, cls, mt=0, fresh=False: (_fake_grade(user), None))
    assert calibrate.run("fake") == 0
    assert "6 of 6 correct" in capsys.readouterr().out


def _fake_grade(user: str):
    from bookofcode.schemas import Grade

    kind = next(k for k in ("under", "over", "best") if f"{k}_" in user)
    return Grade.model_construct(grade={"under": "UNDER", "over": "OVER", "best": "BEST"}[kind], confidence="high", reason="r", evidence=[], checked="", intent="", alternatives=[], suggestion="", recommendations=[])


def test_calibrate_reports_a_missing_key_instead_of_crashing(monkeypatch, capsys):
    from bookofcode import calibrate

    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    assert calibrate.run("deepseek") == 2
    assert "DEEPSEEK_API_KEY" in capsys.readouterr().err
