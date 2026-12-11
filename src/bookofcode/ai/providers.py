"""The AI backends. API ones use the official SDKs (installed only if you ask for them); login mode drives a CLI you are already signed in to."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable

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


class OpenAIProvider:
    name = "openai"
    default_concurrency = 8
    billed = True

    def __init__(self, model: str = "gpt-5") -> None:
        self.model = model
        try:
            import openai
        except ImportError as error:
            raise FatalProviderError("Install the OpenAI extra: pip install 'bookofcode[openai]'") from error
        if not os.environ.get("OPENAI_API_KEY"):
            raise FatalProviderError("Set OPENAI_API_KEY (and optionally OPENAI_BASE_URL for OpenRouter or another compatible service).")
        self._openai = openai
        self._client = openai.OpenAI(max_retries=0, timeout=180)

    def complete(self, system: str, user: str, max_tokens: int = 2000) -> Completion:
        try:
            response = self._client.chat.completions.create(
                model=self.model, max_completion_tokens=max_tokens, response_format={"type": "json_object"},
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
        except (self._openai.RateLimitError, self._openai.APITimeoutError, self._openai.APIConnectionError, self._openai.InternalServerError) as error:
            raise ProviderError(str(error)) from error
        except (self._openai.AuthenticationError, self._openai.NotFoundError, self._openai.PermissionDeniedError) as error:
            raise FatalProviderError(str(error)) from error
        usage = response.usage
        return Completion(text=response.choices[0].message.content or "", usage=Usage(usage.prompt_tokens if usage else 0, usage.completion_tokens if usage else 0), model=self.model, provider=self.name)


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


def default_challenge_model(provider: str) -> str:
    return CHALLENGE_DEFAULTS.get(provider.lower(), "")


def make_provider(name: str, model: str = "", command: str = "") -> object:
    name = name.lower()
    if name == "anthropic":
        return AnthropicProvider(model or "claude-sonnet-5-5")
    if name == "openai":
        return OpenAIProvider(model or "gpt-5")
    if name == "google":
        return GoogleProvider(model or "gemini-2.5-pro")
    if name in {"claude-cli", "claude"}:
        return ClaudeCLIProvider(model)
    if name == "command":
        return CommandProvider(command, model)
    raise FatalProviderError(f"Unknown provider '{name}'. Choose anthropic, openai, google, claude-cli or command.")
