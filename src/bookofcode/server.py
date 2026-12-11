"""The live local app: run the book, watch it work, stop it, re-grade a piece, compare providers. Local only, with a token."""

from __future__ import annotations

import json
import mimetypes
import queue
import secrets
import shutil
import threading
import webbrowser
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from .ai.base import FatalProviderError, ProviderError
from .ai.cache import Cache
from .ai.client import AIClient
from .ai.providers import default_challenge_model, make_provider
from .config import Config
from .document import Documenter, Store
from .history import changes, snapshot
from .prompts import VERSION as PROMPT_VERSION
from .render import HERE, render_book
from .scan import Scan, run_scan

PROVIDERS = [
    ("claude-cli", "Claude login (no key, slower)"),
    ("anthropic", "Anthropic API (your key)"),
    ("openai", "OpenAI API (your key)"),
    ("kimi", "Kimi K2.6, Moonshot (your key)"),
    ("deepseek", "DeepSeek V4 Pro (your key)"),
    ("openai-compatible", "Other OpenAI-style service (your key + address)"),
    ("google", "Google Gemini API (key)"),
    ("command", "Another command (set in bookofcode.toml)"),
]


class App:
    def __init__(self, root: Path, config: Config, out: Path, state: Path) -> None:
        self.root, self.config, self.out, self.state = root, config, out, state
        self.token = secrets.token_urlsafe(24)
        self.scan: Scan = run_scan(root, config)
        self.store = Store(state)
        self.documenter: Documenter | None = None
        self.clients: dict[str, AIClient] = {}
        self.thread: threading.Thread | None = None
        self.lock = threading.Lock()
        self.listeners: list[queue.Queue[dict]] = []
        self.last: dict = {"stage": "idle", "done": 0, "total": 0, "cost": 0.0, "calls": 0, "cache_hits": 0, "unit": ""}
        self.messages: list[str] = []
        self.render()

    # ---- book ----
    def render(self) -> None:
        render_book(self.scan, self.store.docs, self.out, self.store.chapters, live=True, token=self.token, changes=changes(self.state, self.store.docs), units=self.scan.units)
        shutil.copy(HERE / "static" / "live.js", self.out / "assets" / "live.js")
        (self.out / "live.html").write_text(self._panel(), "utf-8")

    def _panel(self) -> str:
        page = (HERE / "templates" / "live.html").read_text("utf-8")
        chapters = "".join(f'<label><input type="checkbox" name="feature" value="{c.slug}"> {c.title}</label>' for c in self.scan.book.chapters if c.flows)
        providers = "".join(f'<option value="{value}">{label}</option>' for value, label in PROVIDERS)
        return page.replace("{{TOKEN}}", self.token).replace("{{CHAPTERS}}", chapters).replace("{{PROVIDERS}}", providers).replace("{{TITLE}}", self.scan.title)

    # ---- events ----
    def emit(self, event: dict) -> None:
        self.last = event
        for listener in list(self.listeners):
            listener.put(event)

    def say(self, message: str) -> None:
        self.messages = [*self.messages[-40:], message]
        self.emit({**self.last, "message": message})

    def client(self, provider: str, model: str, budget: float) -> AIClient:
        key = f"{provider}:{model}:{budget}"
        if key not in self.clients:
            self.config.ai.command = self.config.ai.command
            instance = make_provider(provider, model, self.config.ai.command, self.config.ai.extra_body or None, self.config.ai.base_url)
            prices = {n: (float(v[0]), float(v[1])) for n, v in self.config.ai.pricing.items()} or None
            self.clients[key] = AIClient(instance, Cache(self.state / "cache.db"), budget, prices, PROMPT_VERSION)  # type: ignore[arg-type]
        return self.clients[key]

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    # ---- actions ----
    def start(self, body: dict) -> dict:
        with self.lock:
            if self.running():
                return {"error": "A run is already going. Stop it first."}
            try:
                client = self.client(body.get("provider", "claude-cli"), body.get("model", ""), float(body.get("budget") or 0))
            except FatalProviderError as error:
                return {"error": str(error)}
            features = {str(f) for f in body.get("features", [])}
            chapters = [c for c in self.scan.book.chapters if c.slug in features] if features else None
            only = {u.id for c in chapters for p in c.files for u in self.scan.files[p].units} if chapters else None
            slugs = {c.slug for c in chapters} if chapters else None
            challenger = None
            model = self.config.ai.challenge_model or default_challenge_model(body.get("provider", "claude-cli"))
            if self.config.ai.verify_findings and model and model != client.provider.model:
                try:
                    challenger = self.client(body.get("provider", "claude-cli"), model, 0.0)
                except FatalProviderError:
                    challenger = None
            documenter = Documenter(self.scan, self.config.ai, client, self.store, progress=self.emit, challenger=challenger)
            self.documenter = documenter
            self.messages = []

            def work() -> None:
                try:
                    result = documenter.run(int(body.get("workers") or 0), only, slugs)
                    snapshot(self.state, self.store.docs)
                    self.render()
                    note = f"Finished: {result.documented} documented, {result.graded} graded, ${client.spend.cost_usd:.2f}."
                    if result.stopped_for:
                        note += f" Stopped early ({result.stopped_for})."
                    self.say(note)
                    for problem in result.errors[:3]:
                        self.say(problem)
                except Exception as error:  # the app must survive a failed run
                    self.say(f"The run failed: {error}")

            self.thread = threading.Thread(target=work, daemon=True)
            self.thread.start()
            return {"started": True}

    def estimate(self, body: dict) -> dict:
        try:
            client = self.client(body.get("provider", "claude-cli"), body.get("model", ""), 0.0)
        except FatalProviderError as error:
            return {"error": str(error)}
        documenter = Documenter(self.scan, self.config.ai, client, self.store)
        features = {str(f) for f in body.get("features", [])}
        chapters = [c for c in self.scan.book.chapters if c.slug in features] if features else None
        only = {u.id for c in chapters for p in c.files for u in self.scan.files[p].units} if chapters else None
        est = documenter.estimate(client.provider.model, billed=client.provider.billed, only=only, chapters={c.slug for c in chapters} if chapters else None)
        return {**asdict(est), "calls": est.calls, "provider": client.provider.name, "model": client.provider.model}

    def cancel(self) -> dict:
        if self.documenter:
            self.documenter.cancel.set()
        return {"cancelled": True}

    def regrade(self, body: dict) -> dict:
        unit_id = str(body.get("unit", ""))
        if unit_id not in self.scan.units:
            return {"error": "Unknown piece of code."}
        provider = body.get("provider") or "claude-cli"
        try:
            client = self.client(provider, body.get("model", ""), 0.0)
            documenter = self.documenter or Documenter(self.scan, self.config.ai, client, self.store)
            doc = documenter.regrade(unit_id, client if body.get("second") else None) if self.documenter else Documenter(self.scan, self.config.ai, client, self.store).regrade(unit_id)
        except (FatalProviderError, ProviderError) as error:
            return {"error": str(error)}
        self.render()
        return {"grade": doc.grade.grade if doc.grade else None}

    def status(self) -> dict:
        spend = None
        if self.documenter and self.documenter.client:
            s = self.documenter.client.spend
            spend = {"calls": s.calls, "cache_hits": s.cache_hits, "cost": round(s.cost_usd, 4), "failures": s.failures}
        graded = [d.grade.grade for d in self.store.docs.values() if d.grade]
        return {"running": self.running(), "event": self.last, "spend": spend, "messages": self.messages[-12:], "stats": self.scan.stats(),
                "grades": {g: graded.count(g) for g in ("UNDER", "BEST", "OVER")}}


def handler_for(app: App, port: int) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "bookofcode"

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            pass

        def _host_ok(self) -> bool:
            return (self.headers.get("Host") or "").split(":")[0] in {"127.0.0.1", "localhost"}

        def _json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            path = urlparse(self.path).path
            if path == "/api/status":
                return self._json(app.status())
            if path == "/api/events":
                return self._events()
            rel = "index.html" if path in {"", "/"} else path.lstrip("/")
            target = (app.out / rel).resolve()
            if app.out.resolve() not in target.parents and target != app.out.resolve():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            if not target.is_file():
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(str(target))[0] or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok() or self.headers.get("X-Token") != app.token:
                self.send_error(HTTPStatus.FORBIDDEN)
                return
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._json({"error": "Bad request"}, 400)
            route = {"/api/run": app.start, "/api/estimate": app.estimate, "/api/regrade": app.regrade}.get(urlparse(self.path).path)
            if urlparse(self.path).path == "/api/cancel":
                return self._json(app.cancel())
            if route is None:
                return self._json({"error": "Not found"}, 404)
            self._json(route(body))

        def _events(self) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            listener: queue.Queue[dict] = queue.Queue()
            app.listeners.append(listener)
            try:
                self.wfile.write(f"data: {json.dumps(app.last)}\n\n".encode())
                self.wfile.flush()
                while True:
                    try:
                        event = listener.get(timeout=15)
                        self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
                    except queue.Empty:
                        self.wfile.write(b": keep-alive\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            finally:
                if listener in app.listeners:
                    app.listeners.remove(listener)

    return Handler


def serve(root: Path, config: Config, out: Path, state: Path, port: int = 8765, open_browser: bool = True) -> None:
    app = App(root, config, out, state)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_for(app, port))
    url = f"http://127.0.0.1:{server.server_address[1]}/live.html"
    print(f"\nBook of Code is running at {url}\nOnly this computer can open it. Press Ctrl-C to stop.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
