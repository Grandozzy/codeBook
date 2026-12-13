"""The command line: bookofcode scan | book | run | estimate | serve | export | publish."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import __version__
from .ai.base import FatalProviderError
from .ai.cache import Cache
from .ai.client import AIClient
from .ai.providers import PROVIDER_NAMES, default_challenge_model, make_provider
from .config import Config, load
from .document import Documenter, Store
from .extract.common import slugify
from .prompts import VERSION as PROMPT_VERSION
from .render import render_book
from .scan import run_scan


def state_dir(root: Path, override: str | None = None) -> Path:
    """Where the cache and progress live. Never inside the project being read."""
    if override:
        return Path(override).expanduser().resolve()
    import hashlib

    digest = hashlib.sha1(str(root).encode()).hexdigest()[:8]
    return Path.home() / ".cache" / "bookofcode" / f"{root.name}-{digest}"


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("path", nargs="?", default=".", help="the project to read (default: current folder)")
    parser.add_argument("--config", type=Path, help="path to bookofcode.toml")
    parser.add_argument("--title", help="book title (default: the folder name)")
    parser.add_argument("--state", help="where to keep the cache and progress (default: ~/.cache/bookofcode/<project>)")


def _scan(args: argparse.Namespace):
    root = Path(args.path).resolve()
    config = load(root, args.config)
    if args.title:
        config.title = args.title
    scan = run_scan(root, config, progress=lambda m: print(f"  {m}", file=sys.stderr))
    return root, config, scan


def cmd_scan(args: argparse.Namespace) -> int:
    _, _, scan = _scan(args)
    stats = scan.stats()
    print(f"\n{scan.title}: read in {scan.seconds:.1f}s")
    for key, value in stats.items():
        print(f"  {key.replace('_', ' '):<18} {value:,}")
    print("  skipped:")
    for reason, count in sorted(scan.skipped.items(), key=lambda kv: -kv[1]):
        print(f"    {count:>6,}  {reason}")
    if args.chapters:
        print("\nChapters:")
        for c in scan.book.chapters:
            print(f"  [{c.part[:8]:<8}] {c.title:<34} {', '.join(c.areas):<18} {len(c.files):>3} files {len(c.flows):>3} flows")
    return 0


def _ai_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--provider", choices=PROVIDER_NAMES, help="which AI to use. You bring the key (anthropic, openai, kimi, deepseek, google, or any openai-compatible service); claude-cli uses your Claude login")
    parser.add_argument("--model", help="model name for the provider")
    parser.add_argument("--budget", type=float, help="stop before spending more than this many US dollars")
    parser.add_argument("--workers", type=int, default=0, help="parallel requests (default depends on the provider)")
    parser.add_argument("--second-opinion", choices=PROVIDER_NAMES, help="grade a second time with another provider and flag disagreements")
    parser.add_argument("--no-thinking", action="store_true", help="for kimi and deepseek: switch off the model's thinking before it answers (much cheaper; run `bookofcode calibrate --no-thinking` first to check it still grades well)")
    parser.add_argument("--no-grade", action="store_true", help="write the plain-language pseudocode and chapters but skip the engineering grades (cheaper; run again without this flag to add grades later)")
    parser.add_argument("--feature", action="append", default=[], help="only document this chapter (its folder name, e.g. client-matches); repeat for several")
    parser.add_argument("--out", default="book", help="output folder (default: ./book)")


def _scope(scan, args: argparse.Namespace) -> tuple[set[str] | None, set[str] | None]:
    """Which units and chapters a run is limited to, or (None, None) for the whole project."""
    if not args.feature:
        return None, None
    wanted = {slugify(f) for f in args.feature}
    chapters = [c for c in scan.book.chapters if c.slug in wanted]
    missing = wanted - {c.slug for c in chapters}
    if missing:
        raise SystemExit(f"error: no chapter named {', '.join(sorted(missing))}. Run `bookofcode scan --chapters` to see the names.")
    return {u.id for c in chapters for p in c.files for u in scan.files[p].units}, {c.slug for c in chapters}


def _apply_thinking(config: Config, args: argparse.Namespace) -> None:
    if not getattr(args, "no_thinking", False):
        return
    if config.ai.provider in THINKING_BY_DEFAULT:
        config.ai.extra_body = {**config.ai.extra_body, "thinking": {"type": "disabled"}}
    else:
        print("note: --no-thinking only applies to --provider kimi and deepseek, so it was ignored.", file=sys.stderr)


def _apply_ai(config: Config, args: argparse.Namespace) -> None:
    if args.provider:
        config.ai.provider = args.provider
    if args.model:
        config.ai.model = args.model
    if args.budget is not None:
        config.ai.budget_usd = args.budget
    if args.second_opinion:
        config.ai.second_opinion = args.second_opinion
    _apply_thinking(config, args)
    if getattr(args, "no_grade", False):
        config.ai.grade = False
        config.ai.second_opinion = ""


THINKING_BY_DEFAULT = ("kimi", "deepseek")  # these models think before answering unless told not to, and the thinking is billed as output


def _thinks(config: Config) -> bool:
    return config.ai.provider in THINKING_BY_DEFAULT and "thinking" not in config.ai.extra_body


def _prices(config: Config) -> dict[str, tuple[float, float]] | None:
    return {name: (float(v[0]), float(v[1])) for name, v in config.ai.pricing.items()} or None


def _client(config: Config, root: Path, provider_name: str, state: str | None = None) -> AIClient:
    provider = make_provider(provider_name, config.ai.model if provider_name == config.ai.provider else "", config.ai.command, config.ai.extra_body or None, config.ai.base_url)
    cache = Cache(state_dir(root, state) / "cache.db")
    return AIClient(provider, cache, config.ai.budget_usd, _prices(config), PROMPT_VERSION)  # type: ignore[arg-type]


def _challenger(config: Config, root: Path, client: AIClient, state: str | None) -> AIClient | None:
    """A stronger model to challenge findings, from the same provider. None means the grader checks its own work."""
    if not config.ai.verify_findings:
        return None
    name = config.ai.challenge_provider or config.ai.provider
    model = config.ai.challenge_model or (default_challenge_model(name) if name == config.ai.provider else "")
    if name == config.ai.provider and (not model or model == client.provider.model):
        return None
    try:
        provider = make_provider(name, model, config.ai.command, config.ai.extra_body or None, config.ai.base_url)
    except FatalProviderError as error:
        print(f"note: findings will not be challenged by a separate model ({error})", file=sys.stderr)
        return None
    return AIClient(provider, Cache(state_dir(root, state) / "cache.db"), config.ai.budget_usd, _prices(config), PROMPT_VERSION)  # type: ignore[arg-type]


def _print_estimate(est, provider_name: str, model: str, thinks: bool = False) -> None:
    print(f"\nPlan for {provider_name} ({model}):")
    print(f"  pseudocode requests   {est.pseudocode_calls:>7,}")
    print(f"  grading requests      {est.grade_calls:>7,}")
    print(f"  chapter requests      {est.chapter_calls:>7,}")
    print(f"  already done (cached) {est.already_done:>7,}")
    print(f"  trivial, no AI needed {est.skipped_trivial:>7,}")
    print(f"  tokens in / out       {est.input_tokens:>9,} / {est.output_tokens:,}")
    if est.billed:
        print(f"  estimated cost        about ${est.cost_usd:,.2f}")
        if thinks:
            print(f"  note: {model} thinks before it answers and the thinking is billed as output, so the real cost is often several times this guess.")
            print("        Keep a --budget. Add --no-thinking to switch the thinking off (cheaper; check it grades well first with `bookofcode calibrate --no-thinking`).")
    else:
        print("  estimated cost        no per-token bill (login mode); your plan's limits apply, so expect it to be slow")


def cmd_estimate(args: argparse.Namespace) -> int:
    root, config, scan = _scan(args)
    _apply_ai(config, args)
    if config.ai.provider == "none":
        print("Choose a provider with --provider to see an estimate.", file=sys.stderr)
        return 2
    try:
        client = _client(config, root, config.ai.provider, args.state)
    except FatalProviderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    documenter = Documenter(scan, config.ai, client, Store(state_dir(root, args.state)))
    only, chapters = _scope(scan, args)
    _print_estimate(documenter.estimate(client.provider.model, billed=client.provider.billed, only=only, chapters=chapters), client.provider.name, client.provider.model, _thinks(config))
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    root, config, scan = _scan(args)
    _apply_ai(config, args)
    out = Path(args.out)
    if config.ai.provider == "none":
        print("No provider chosen, so this is the free version. Use --provider to add pseudocode and grades.", file=sys.stderr)
        render_book(scan, {}, out)
        print(f"Book written to {out}/index.html")
        return 0
    try:
        client = _client(config, root, config.ai.provider, args.state)
        second = _client(config, root, config.ai.second_opinion, args.state) if config.ai.second_opinion else None
    except FatalProviderError as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    store = Store(state_dir(root, args.state))
    challenger = _challenger(config, root, client, args.state) if config.ai.grade else None
    documenter = Documenter(scan, config.ai, client, store, second, progress=lambda e: _progress(e), challenger=challenger)
    only, chapters = _scope(scan, args)
    est = documenter.estimate(client.provider.model, billed=client.provider.billed, only=only, chapters=chapters)
    _print_estimate(est, client.provider.name, client.provider.model, _thinks(config))
    if not args.yes:
        print("\nYour code is sent to the provider above. Press Enter to continue, or Ctrl-C to stop (use --yes to skip this).")
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            print("Stopped. Nothing was sent.")
            return 1
    try:
        result = documenter.run(args.workers, only, chapters)
    except KeyboardInterrupt:
        # A second Ctrl-C while waiting for the last requests: save and leave now.
        store.save()
        print("\nStopped now. Everything finished so far is saved; run the same command again to carry on.", file=sys.stderr)
        os._exit(130)
    print()
    spend = client.spend
    if challenger:
        print(f"Findings were challenged by {challenger.provider.model}: about ${challenger.spend.cost_usd:,.2f} more.")
    print(f"Documented {result.documented:,} · graded {result.graded:,} · chapters {result.chapters:,} · failed {result.failed:,}")
    print(f"AI calls {spend.calls:,} · from cache {spend.cache_hits:,} · spent about ${spend.cost_usd:,.2f}")
    if result.stopped_for == "interrupted":
        print("Stopped. Everything finished so far is saved; run the same command again to carry on, and nothing already done is paid for twice.")
    elif result.stopped_for:
        print(f"Stopped early ({result.stopped_for}). Run the same command again to continue where it left off.")
    for problem in result.errors[:5]:
        print(f"  ! {problem}", file=sys.stderr)
    render_book(scan, store.docs, out, store.chapters)
    print(f"Book written to {out}/index.html")
    return {"provider": 2, "interrupted": 130}.get(result.stopped_for, 0)


def _progress(event: dict) -> None:
    if event["stage"] == "stopping":
        print("\n  Stopping: no new requests will start. Waiting for the ones already sent to come back (press Ctrl-C again to stop right now).", file=sys.stderr, flush=True)
    if event["stage"] in {"units", "chapters"} and event["total"]:
        print(f"\r  {event['stage']} {event['done']}/{event['total']} · ${event['cost']:.2f} · {str(event['unit'])[:40]:<40}", end="", file=sys.stderr, flush=True)


def cmd_serve(args: argparse.Namespace) -> int:
    from .server import serve

    root = Path(args.path).resolve()
    config = load(root, args.config)
    if args.title:
        config.title = args.title
    serve(root, config, Path(args.out).resolve(), state_dir(root, args.state), args.port, not args.no_open)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """Write the finished book from what was already generated, without calling any AI. A static folder you can open or host."""
    root, _config, scan = _scan(args)
    store = Store(state_dir(root, args.state))
    out = Path(args.out)
    render_book(scan, store.docs, out, store.chapters)
    graded = sum(1 for d in store.docs.values() if d.grade)
    print(f"\nBook written to {out}/index.html ({graded:,} graded pieces). It is plain files: open it, zip it, or host it.")
    return 0


def cmd_publish(args: argparse.Namespace) -> int:
    import shutil
    import subprocess

    out = Path(args.out)
    if not (out / "index.html").exists():
        print(f"error: {out}/index.html not found. Run `bookofcode export` first.", file=sys.stderr)
        return 2
    if args.target == "surge":
        if not args.i_understand_this_is_public:
            print(
                "Publishing to surge.sh makes the book PUBLIC: anyone with the address can read the pseudocode and critique of your code.\n"
                "If the code is private, use a private host instead (for example a password-protected site). To go ahead, add --i-understand-this-is-public.",
                file=sys.stderr,
            )
            return 2
        if not args.domain:
            print("error: give --domain, for example --domain my-book.surge.sh", file=sys.stderr)
            return 2
        if shutil.which("surge") is None:
            print("error: the `surge` command is not installed. Run `npm install -g surge` once, then try again.", file=sys.stderr)
            return 2
        return subprocess.run(["surge", str(out), args.domain]).returncode
    print(f"Upload the folder {out}/ to any static host (it is plain HTML). Keep it private if the code is private.")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from . import calibrate

    config = load(Path("."), args.config) if args.config else Config()
    config.ai.provider = args.provider
    _apply_thinking(config, args)
    return calibrate.run(args.provider, args.model or "", args.repeat, config.ai.base_url, config.ai.extra_body or None)


def cmd_book(args: argparse.Namespace) -> int:
    root, _, scan = _scan(args)
    out = Path(args.out)
    render_book(scan, {}, out)
    print(f"\nBook written to {out}/index.html (and {out}/markdown/). No AI was used.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="bookofcode", description="Read any codebase as a book, with an advisory engineering grade for each piece.")
    parser.add_argument("--version", action="version", version=f"bookofcode {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    scan = sub.add_parser("scan", help="read the project and print what was found (free, no AI)")
    _common(scan)
    scan.add_argument("--chapters", action="store_true", help="list the chapters")
    scan.set_defaults(func=cmd_scan)

    book = sub.add_parser("book", help="write the book from the code alone (free, no AI)")
    _common(book)
    book.add_argument("--out", default="book", help="output folder (default: ./book)")
    book.set_defaults(func=cmd_book)

    serve = sub.add_parser("serve", help="open the live local app (run, watch, stop, re-grade)")
    _common(serve)
    serve.add_argument("--out", default="book", help="where the book is written (default: ./book)")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--no-open", action="store_true", help="do not open a browser")
    serve.set_defaults(func=cmd_serve)

    export = sub.add_parser("export", help="write the finished book as plain files, from what was already generated")
    _common(export)
    export.add_argument("--out", default="book")
    export.set_defaults(func=cmd_export)

    publish = sub.add_parser("publish", help="put the exported book online (refuses to make private code public by accident)")
    publish.add_argument("--out", default="book")
    publish.add_argument("--target", choices=["surge", "other"], default="other")
    publish.add_argument("--domain", help="for surge: the address, for example my-book.surge.sh")
    publish.add_argument("--i-understand-this-is-public", action="store_true")
    publish.set_defaults(func=cmd_publish)

    calibrate = sub.add_parser("calibrate", help="test an AI against six cases with known answers (a few cents; run it with your own key first)")
    calibrate.add_argument("--provider", required=True, choices=PROVIDER_NAMES)
    calibrate.add_argument("--model", help="model name for the provider")
    calibrate.add_argument("--repeat", type=int, default=1, help="grade each case this many times to check it is stable")
    calibrate.add_argument("--no-thinking", action="store_true", help="for kimi and deepseek: test with the thinking switched off")
    calibrate.add_argument("--config", type=Path, help="bookofcode.toml, for base_url and extra_body")
    calibrate.set_defaults(func=cmd_calibrate)

    est = sub.add_parser("estimate", help="show what a run would cost, without sending anything")
    _common(est)
    _ai_options(est)
    est.set_defaults(func=cmd_estimate)

    run = sub.add_parser("run", help="write the book with AI pseudocode and grades (add --no-grade for pseudocode only)")
    _common(run)
    _ai_options(run)
    run.add_argument("--yes", action="store_true", help="do not ask before sending code to the provider")
    run.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
