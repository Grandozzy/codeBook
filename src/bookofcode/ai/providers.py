"""The AI backends. API ones use the official SDKs (installed only if you ask for them); login mode drives a CLI you are already signed in to."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass

from .base import Completion, FatalProviderError, ProviderError, Usage, estimate_tokens


class AnthropicProvider:
    name = "anthropic"
    default_concurrency = 8
    billed = True

    def __init__(self, model: str = "claude-sonnet-5-5") -> None:
        self.model = model
        try:
            import anthropic
        except ImportError as error:
            raise FatalProviderError("Install the Anthropic extra: pip install 'bookofcode[anthropic]'") from error
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise FatalProviderError("Set ANTHROPIC_API_KEY to use the Anthropic API, or use --provider claude-cli to use your Claude login.")
        self._anthropic = anthropic
        self._client = anthropic.Anthropic(max_retries=0, timeout=180)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        try:
            response = self._client.messages.create(model=self.model, max_tokens=max_tokens, system=system, messages=[{"role": "user", "content": user}])
        except (self._anthropic.RateLimitError, self._anthropic.APITimeoutError, self._anthropic.APIConnectionError, self._anthropic.InternalServerError) as error:
            raise ProviderError(str(error)) from error
        except (self._anthropic.AuthenticationError, self._anthropic.NotFoundError, self._anthropic.PermissionDeniedError) as error:
            raise FatalProviderError(str(error)) from error
        text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        return Completion(text=text, usage=Usage(response.usage.input_tokens, response.usage.output_tokens), model=self.model, provider=self.name)


@dataclass(frozen=True)
class Preset:
    """An OpenAI-style service: where it lives, which environment variables hold the key, and a sensible default model."""

    label: str
    base_url: str
    key_envs: tuple[str, ...]
    base_env: str
    model: str
    key_help: str


PRESETS: dict[str, Preset] = {
    "openai": Preset("OpenAI", "", ("OPENAI_API_KEY",), "OPENAI_BASE_URL", "gpt-5", "Set OPENAI_API_KEY."),
    "kimi": Preset(
        "Kimi (Moonshot AI)", "https://api.moonshot.ai/v1", ("MOONSHOT_API_KEY", "KIMI_API_KEY"), "MOONSHOT_BASE_URL", "kimi-k2.6",
        "Set MOONSHOT_API_KEY. Keys are regional: a key from platform.moonshot.cn needs MOONSHOT_BASE_URL=https://api.moonshot.cn/v1.",
    ),
    "deepseek": Preset("DeepSeek", "https://api.deepseek.com", ("DEEPSEEK_API_KEY",), "DEEPSEEK_BASE_URL", "deepseek-v4-pro", "Set DEEPSEEK_API_KEY."),
    # any other service that speaks the OpenAI API: OpenRouter, Together, Novita, a local server, ...
    "openai-compatible": Preset("an OpenAI-compatible service", "", ("OPENAI_API_KEY",), "OPENAI_BASE_URL", "", "Set OPENAI_API_KEY and OPENAI_BASE_URL, and pass --model."),
}
# These models spend tokens "thinking" before they answer, and the thinking counts against the limit. Leave room for both.
ROOM_FOR_THINKING = 4


class OpenAIProvider:
    """OpenAI itself, and every service that copies its API. Presets carry the address and key name; you bring the key."""

    default_concurrency = 8
    billed = True

    def __init__(self, preset: str = "openai", model: str = "", base_url: str = "", extra_body: dict | None = None, client=None) -> None:
        spec = PRESETS[preset]
        self.name = preset
        self.model = model or spec.model
        if not self.model:
            raise FatalProviderError(f"Choose a model for {spec.label} with --model.")
        self._extra_body = extra_body or None
        self._compat = preset != "openai"  # compatible services use max_tokens; only OpenAI itself uses max_completion_tokens
        try:
            import openai
        except ImportError as error:
            raise FatalProviderError("The openai package is missing. Reinstall with: pip install --upgrade bookofcode") from error
        self._openai = openai
        if client is not None:
            self._client = client
            return
        key = next((os.environ[name] for name in spec.key_envs if os.environ.get(name)), "")
        if not key:
            raise FatalProviderError(f"No API key for {spec.label}. {spec.key_help} Your key stays on this computer and is sent only to that service.")
        url = base_url or os.environ.get(spec.base_env, "") or spec.base_url
        if preset == "openai-compatible" and not url:
            raise FatalProviderError("Set OPENAI_BASE_URL to the service's address (for example https://openrouter.ai/api/v1).")
        self._client = openai.OpenAI(api_key=key, base_url=url or None, max_retries=0, timeout=300)

    def _call(self, system: str, user: str, max_tokens: int, json_mode: bool):
        limit = max_tokens * ROOM_FOR_THINKING if self._compat else max_tokens
        args: dict = {"model": self.model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        args["max_tokens" if self._compat else "max_completion_tokens"] = limit
        if json_mode:
            args["response_format"] = {"type": "json_object"}
        if self._extra_body:
            args["extra_body"] = self._extra_body
        return self._client.chat.completions.create(**args)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        openai = self._openai
        try:
            try:
                response = self._call(system, user, max_tokens, json_mode=True)
            except openai.BadRequestError as error:
                # Not every service or model accepts JSON mode. The prompts ask for JSON anyway, so try once without it.
                if "response_format" not in str(error) and "json" not in str(error).lower():
                    raise
                response = self._call(system, user, max_tokens, json_mode=False)
        except (openai.RateLimitError, openai.APITimeoutError, openai.APIConnectionError, openai.InternalServerError) as error:
            raise ProviderError(str(error)) from error
        except (openai.AuthenticationError, openai.NotFoundError, openai.PermissionDeniedError, openai.BadRequestError) as error:
            raise FatalProviderError(f"{PRESETS[self.name].label}: {error}") from error
        text = (response.choices[0].message.content or "") if response.choices else ""
        if not text.strip():
            # An answer cut off while still "thinking" arrives empty. Retrying with the same limit would do the same.
            raise ProviderError("The model returned no answer, usually because its thinking used up the token limit.")
        usage = response.usage
        return Completion(text=text, usage=Usage(usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0), model=self.model, provider=self.name)


class GoogleProvider:
    name = "google"
    default_concurrency = 8
    billed = True

    def __init__(self, model: str = "gemini-2.5-pro") -> None:
        self.model = model
        try:
            from google import genai
        except ImportError as error:
            raise FatalProviderError("Install the Google extra: pip install 'bookofcode[google]'") from error
        key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
        if not key:
            raise FatalProviderError("Set GEMINI_API_KEY (or GOOGLE_API_KEY) to use the Google API.")
        self._genai = genai
        self._client = genai.Client(api_key=key)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        from google.genai import types

        try:
            response = self._client.models.generate_content(
                model=self.model, contents=user,
                config=types.GenerateContentConfig(system_instruction=system, max_output_tokens=max_tokens, response_mime_type="application/json"),
            )
        except Exception as error:  # the SDK raises several types; treat as retryable unless clearly an auth problem
            text = str(error).lower()
            if "api key" in text or "permission" in text or "not found" in text:
                raise FatalProviderError(str(error)) from error
            raise ProviderError(str(error)) from error
        meta = getattr(response, "usage_metadata", None)
        return Completion(text=response.text or "", usage=Usage(getattr(meta, "prompt_token_count", 0) or 0, getattr(meta, "candidates_token_count", 0) or 0), model=self.model, provider=self.name)


class ClaudeCLIProvider:
    """Login mode: drives the `claude` command you are already signed in to. No key, no per-token bill, slower and rate-limited."""

    name = "claude-cli"
    default_concurrency = 2
    billed = False

    def __init__(self, model: str = "") -> None:
        self.model = model or "claude-haiku-4-5-20251001"
        if shutil.which("claude") is None:
            raise FatalProviderError("The `claude` command was not found. Install Claude Code and sign in, or use an API provider.")

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        import json

        command = ["claude", "-p", "--output-format", "json", "--system-prompt", system, "--tools", "", "--no-session-persistence", "--disable-slash-commands", "--setting-sources", "", "--model", self.model]
        try:
            # run from an empty folder so no project memory or settings leak into the answer
            with tempfile.TemporaryDirectory() as cwd:
                # Extended thinking is switched off: it made each call about 14 times slower and costlier with no better answer,
                # and this task (read code, answer in JSON) does not need it.
                env = {**os.environ, "MAX_THINKING_TOKENS": "0"}
                done = subprocess.run(command, input=user, capture_output=True, text=True, timeout=300, cwd=cwd, env=env)
        except subprocess.TimeoutExpired as error:
            raise ProviderError("The claude command timed out") from error
        if done.returncode != 0:
            message = (done.stderr or done.stdout).strip()[:300]
            if "login" in message.lower() or "authenticate" in message.lower():
                raise FatalProviderError("Claude is not signed in. Run `claude` once and log in.")
            raise ProviderError(message or "claude failed")
        try:
            payload = json.loads(done.stdout)
        except ValueError as error:
            raise ProviderError("The claude command did not return JSON") from error
        if payload.get("is_error"):
            message = str(payload.get("result", ""))[:300]
            if "limit" in message.lower() or "rate" in message.lower() or "overloaded" in message.lower():
                raise ProviderError(message)
            raise FatalProviderError(message or "claude reported an error")
        usage = payload.get("usage", {})
        tokens_in = usage.get("input_tokens", 0) + usage.get("cache_creation_input_tokens", 0) + usage.get("cache_read_input_tokens", 0)
        return Completion(text=str(payload.get("result", "")), usage=Usage(tokens_in, usage.get("output_tokens", 0), payload.get("total_cost_usd")), model=self.model, provider=self.name)


class CommandProvider:
    """Any other tool: a shell command that reads the whole prompt on stdin and prints the answer on stdout (Codex CLI, Gemini CLI, a local model, a script)."""

    name = "command"
    default_concurrency = 2
    billed = False

    def __init__(self, command: str, model: str = "") -> None:
        if not command:
            raise FatalProviderError("provider = 'command' needs a command in bookofcode.toml, for example command = \"gemini -p\"")
        self.command = command
        self.model = model or command.split()[0]

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        prompt = f"{system}\n\n{user}"
        try:
            done = subprocess.run(self.command, input=prompt, capture_output=True, text=True, timeout=300, shell=True)  # noqa: S602 - the command is the user's own configuration
        except subprocess.TimeoutExpired as error:
            raise ProviderError("The command timed out") from error
        if done.returncode != 0:
            raise ProviderError((done.stderr or done.stdout).strip()[:300] or "command failed")
        return Completion(text=done.stdout, usage=Usage(estimate_tokens(prompt), estimate_tokens(done.stdout)), model=self.model, provider=self.name)


class FakeProvider:
    """For tests and dry runs. Answers from a function you give it."""

    name = "fake"
    default_concurrency = 4
    billed = True

    def __init__(self, answer: Callable[[str, str], str], model: str = "fake-1") -> None:
        self.model = model
        self._answer = answer
        self.calls = 0

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        self.calls += 1
        text = self._answer(system, user)
        return Completion(text=text, usage=Usage(estimate_tokens(system + user), estimate_tokens(text)), model=self.model, provider=self.name)


# The model that tries to refute a finding should be stronger than the one that wrote it: in testing, a small model
# repeated a false claim about the language and a larger one caught it. Providers not listed reuse the grading model.
CHALLENGE_DEFAULTS = {"anthropic": "claude-sonnet-5-5", "claude-cli": "claude-sonnet-5-5", "claude": "claude-sonnet-5-5"}


PROVIDER_NAMES = ["anthropic", "openai", "kimi", "deepseek", "openai-compatible", "google", "claude-cli", "command"]


def default_challenge_model(provider: str) -> str:
    return CHALLENGE_DEFAULTS.get(provider.lower(), "")


def make_provider(name: str, model: str = "", command: str = "", extra_body: dict | None = None, base_url: str = "") -> object:
    name = name.lower()
    if name == "anthropic":
        return AnthropicProvider(model or "claude-sonnet-5-5")
    if name in PRESETS:
        return OpenAIProvider(name, model, base_url, extra_body)
    if name == "google":
        return GoogleProvider(model or "gemini-2.5-pro")
    if name in {"claude-cli", "claude"}:
        return ClaudeCLIProvider(model)
    if name == "command":
        return CommandProvider(command, model)
    raise FatalProviderError(f"Unknown provider '{name}'. Choose one of: anthropic, openai, kimi, deepseek, openai-compatible, google, claude-cli, command.")
