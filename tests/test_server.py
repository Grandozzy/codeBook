from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from bookofcode import server as srv
from bookofcode.ai.providers import FakeProvider
from bookofcode.config import Config
from tests.test_ai import fake_answer


@pytest.fixture
def live(ts_project: Path, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(srv, "make_provider", lambda name, model="", command="": FakeProvider(fake_answer))
    app = srv.App(ts_project, Config(), tmp_path / "book", tmp_path / "state")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), srv.handler_for(app, 0))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    yield app, base
    httpd.shutdown()
    httpd.server_close()


def call(base: str, path: str, body: dict | None = None, token: str | None = None, host: str | None = None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Token"] = token
    if host:
        headers["Host"] = host
    request = urllib.request.Request(base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = response.read()
            return response.status, (json.loads(data) if response.headers.get_content_type() == "application/json" else data.decode())
    except urllib.error.HTTPError as error:
        return error.code, None


def wait_idle(app, seconds: float = 20):
    end = time.time() + seconds
    while app.running() and time.time() < end:
        time.sleep(0.05)
    assert not app.running()


def test_commands_need_the_token_and_a_local_host(live):
    app, base = live
    assert call(base, "/api/run", {"provider": "fake"})[0] == 403
    assert call(base, "/api/run", {"provider": "fake"}, token="wrong")[0] == 403
    assert call(base, "/api/status", host="evil.example.com")[0] == 403  # DNS rebinding guard
    assert call(base, "/api/status")[0] == 200


def test_it_only_serves_files_inside_the_book(live, tmp_path):
    app, base = live
    (tmp_path / "secret.txt").write_text("nope")
    assert call(base, "/../secret.txt")[0] in {403, 404}
    assert call(base, "/%2e%2e/secret.txt")[0] in {403, 404}
    assert call(base, "/index.html")[0] == 200 and call(base, "/live.html")[0] == 200


def test_panel_lists_chapters_and_providers_and_carries_the_token(live):
    app, base = live
    status, page = call(base, "/live.html")
    assert status == 200 and app.token in page and 'value="matches"' in page and "claude-cli" in page


def test_a_run_through_the_api_produces_a_graded_book(live):
    app, base = live
    estimate = call(base, "/api/estimate", {"provider": "fake"}, token=app.token)[1]
    assert estimate["calls"] > 0 and "error" not in estimate
    assert call(base, "/api/run", {"provider": "fake", "features": ["matches"]}, token=app.token)[1] == {"started": True}
    wait_idle(app)
    status = call(base, "/api/status")[1]
    assert status["grades"]["BEST"] > 0 and status["spend"]["calls"] > 0
    html = call(base, "/matches.html")[1]
    assert "Best-engineered" in html and "A feature." in html and "Re-grade" in html


def test_only_one_run_at_a_time_and_stop_works(live, monkeypatch):
    app, base = live
    gate = threading.Event()

    class Slow(FakeProvider):
        def complete(self, system, user, max_tokens=2000):
            gate.wait(5)
            return super().complete(system, user, max_tokens)

    monkeypatch.setattr(srv, "make_provider", lambda name, model="", command="": Slow(fake_answer))
    assert call(base, "/api/run", {"provider": "fake", "workers": 1}, token=app.token)[1] == {"started": True}
    assert "already" in call(base, "/api/run", {"provider": "fake"}, token=app.token)[1]["error"]
    assert call(base, "/api/cancel", {}, token=app.token)[1] == {"cancelled": True}
    gate.set()
    wait_idle(app)


def test_regrade_one_unit_and_a_missing_key_is_reported(live, monkeypatch):
    app, base = live
    unit = "src/features/matches/hooks.ts::useMatches"
    assert call(base, "/api/regrade", {"unit": unit, "provider": "fake"}, token=app.token)[1]["grade"] == "BEST"
    assert "Unknown" in call(base, "/api/regrade", {"unit": "nope"}, token=app.token)[1]["error"]

    def boom(name, model="", command=""):
        from bookofcode.ai.base import FatalProviderError

        raise FatalProviderError("Set ANTHROPIC_API_KEY")

    monkeypatch.setattr(srv, "make_provider", boom)
    app.clients.clear()
    assert "ANTHROPIC_API_KEY" in call(base, "/api/run", {"provider": "anthropic"}, token=app.token)[1]["error"]
