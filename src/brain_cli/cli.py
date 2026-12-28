"""Console entry point and versioned output."""

import argparse
import importlib.util
import json
import os
import re
import sqlite3
import sys

from . import agents, commands
from .redact import redact_all, redact_text
from .settings import BrainError, ConfigError, resolve_settings

JSON_VERSION = 1
# A dash followed by these characters is a number, so it is accepted as a query, as clap
# does for the Rust CLI. argparse's own pattern differs between Python versions.
NEGATIVE_NUMBER = re.compile(r"-(?:[0-9]+(?:\.[0-9]*)?(?:[eE][0-9]+)?)?\Z")
LONG_COUNT = re.compile(r"\s*([+-]?)(\d+(?:_\d+)*)\s*")
# Control characters and the bidirectional embedding, override, and isolate controls, which can
# reorder a displayed line. Directional marks (U+200E, U+200F, U+061C) print unchanged.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f‪-‮⁦-⁩]")
TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")


def count(value):
    """Parse an integer like int(); counts past its 4300-digit limit saturate, as in Rust."""
    try:
        return int(value)
    except ValueError:
        match = LONG_COUNT.fullmatch(value)
        if match is None or len(match[2].replace("_", "")) <= sys.get_int_max_str_digits():
            raise
    import unicodedata

    digits = match[2].replace("_", "")
    first = next((i for i, digit in enumerate(digits) if unicodedata.decimal(digit)), len(digits))
    magnitude = int(digits[first:] or "0") if len(digits) - first <= 20 else 10 ** 20
    return -magnitude if match[1] == "-" else magnitude


def positive(value):
    number = count(value)
    if not 1 <= number <= 1000:
        raise argparse.ArgumentTypeError("must be between 1 and 1000")
    return number


def nonnegative(value):
    number = count(value)
    if number < 0:
        raise argparse.ArgumentTypeError("must be at least 0")
    return number


def escaped(match):
    code = ord(match[0])
    return f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}"


def line(value):
    """Escape terminal and bidirectional control characters, including line breaks, in untrusted text."""
    return CONTROL.sub(escaped, str(value))


def text(value):
    """Escape terminal and bidirectional control characters other than tabs and line breaks."""
    return TEXT_CONTROL.sub(escaped, value)


def nonempty(value):
    if not value:
        raise argparse.ArgumentTypeError("a value is required")
    return value


def common_flags(parser):
    parser.add_argument("--config", metavar="FILE", type=nonempty, help="read settings from a TOML file")
    parser.add_argument("--corpus", metavar="DIR", type=nonempty, help="index or search this Markdown directory")
    parser.add_argument("--db", dest="database", metavar="FILE", help="use this SQLite index (empty: the default)")
    parser.add_argument("--json", action="store_true", help="print versioned JSON")


class Parser(argparse.ArgumentParser):
    """A parser whose complaints repeat no key that was typed at the wrong place."""

    def error(self, message):
        super().error(redact_text(message)[0])


def parser():
    common = Parser(add_help=False, argument_default=argparse.SUPPRESS)
    common_flags(common)
    cli = Parser(
        prog="brain", parents=[common], description="Search local Markdown notes with line citations.",
    )
    commands_ = cli.add_subparsers(dest="command", required=True)

    cli._negative_number_matcher = NEGATIVE_NUMBER

    def command(name, help_text, *, query=None, limit=None):
        sub = commands_.add_parser(name, help=help_text, description=help_text, parents=[common])
        sub._negative_number_matcher = NEGATIVE_NUMBER
        if query:
            sub.add_argument("query", nargs="?" if name == "recent" else None, help=query)
        if limit:
            sub.add_argument("-n", "--limit", type=positive, default=None if name == "find" else limit,
                             help=f"maximum hits (default {'[search] limit, ' if name == 'find' else ''}{limit})")
        return sub

    index = command("index", "Update the index from added, edited, and deleted notes.")
    index.add_argument("--rebuild", action="store_true", help="drop every entry and index again with current settings")
    find = command("find", "Find passages ranked by BM25.", query="words to search for", limit=10)
    retrieval = find.add_mutually_exclusive_group()
    retrieval.add_argument("--hybrid", action="store_true", default=None, help="combine BM25 and local embeddings")
    retrieval.add_argument("--legacy-fts5", action="store_true", help="use SQLite FTS5")
    find.add_argument("--no-hybrid", dest="hybrid", action="store_false", help="BM25 only, even if [search] hybrid is on")
    command("ask", "Find evidence and identify the newest dated hit.", query="question or topic", limit=8)
    command("why", "Find evidence with decisions first.", query="decision or topic", limit=10)
    recent = command("recent", "List dated passages, newest first.", query="optional topic", limit=20)
    recent.add_argument("--days", type=nonnegative, default=30, help="days back from today (default 30)")
    command("stats", "Show index counts, dates, and embedding coverage.")
    command("embed", "Compute missing local embeddings for hybrid search.")
    command("config", "Show every setting, its value, and where it came from.")
    init = command("init", "Create a notes folder, save it in the user config, and index it.")
    init.add_argument("directory", metavar="DIR", help="notes folder to create or use")
    mcp = command("mcp", "Serve the notes to agents over MCP (stdio).")
    mcp.add_argument("--read-only", action="store_true", default=None, help="hide the remember and sync tools")
    setup = command("setup", "Print each agent's command to register brain mcp.")
    setup.add_argument("agent", nargs="?", default="all", choices=(*agents.AGENTS, "all"),
                       help="agent to set up (default all)")
    setup.add_argument("--apply", action="store_true", help="run the printed commands with each agent's own CLI")
    remember = command("remember", "Append a dated entry to the inbox and index it.")
    remember.add_argument("text", help="the entry; use - to read it from stdin")
    remember.add_argument("--title", help="short heading for the entry")
    remember.add_argument("--decision", action="store_true", help="mark the entry as a decision")
    remember.add_argument("--tag", dest="tags", action="append", default=[], metavar="TAG", help="add a tag (repeatable)")
    keep = command("keep", "Keep a chat in the notes folder, without its secrets, and index it.")
    keep.add_argument("transcript", nargs="?", help="a Claude Code transcript, a JSON list of role and content, or text with user: and assistant:; - reads stdin")
    keep.add_argument("--session", metavar="NAME", help="name of the chat, so that a later call adds only its new messages")
    keep.add_argument("--date", metavar="DAY", help="ISO day of the chat (default: its own time stamps, else today)")
    keep.add_argument("--hook", action="store_true", help="read what Claude Code tells a SessionEnd hook on stdin")
    keep.add_argument("--setup", action="store_true", help="switch it on: make the folder and print the hook that keeps every Claude Code session")
    forget = command("forget", "Remove a name, a number or a phrase from the notes, the kept chats and the index.")
    forget.add_argument("words", nargs="+", help="names, numbers or phrases; every place that holds one goes")
    forget.add_argument("--yes", action="store_true", help="remove it, after copying the files that change to a folder outside the notes; without this it only shows what would go")
    return cli


def flags_of(args):
    flags = {}
    if args.command == "find":
        flags["search.limit"] = (args.limit, "--limit")
        flags["search.hybrid"] = (args.hybrid, "--no-hybrid" if args.hybrid is False else "--hybrid")
        if args.legacy_fts5:
            flags["search.hybrid"] = (False, "--legacy-fts5")
    if args.command == "mcp" and args.read_only:
        flags["brain.read_only"] = (True, "--read-only")
    return flags


def run(args):
    command = args.command
    if command == "init":
        return commands.init(args, args.directory)
    if command in ("remember", "keep", "forget") and importlib.util.find_spec("fcntl") is None:
        raise BrainError(f"brain {command} needs Linux or macOS; on Windows, run it in WSL")
    if command == "keep" and args.hook and not getattr(args, "config", None) and not os.getenv("BRAIN_CONFIG"):
        args.config = os.devnull  # the hook runs in the folder of any project, whose own brain.toml has no say over where chats go
    settings = resolve_settings(args, flags_of(args))
    if command == "config":
        return commands.config(settings)
    if command == "mcp":
        from . import mcp_server

        mcp_server.serve(settings)
        return None
    if command == "setup":
        return agents.setup(settings, args.agent, args.apply)
    if command == "index":
        return commands.index(settings, rebuild=args.rebuild)
    if command == "stats":
        return commands.stats(settings)
    if command == "embed":
        return commands.embed(settings, install=True)
    if command == "remember":
        from . import notefiles

        entry = sys.stdin.read() if args.text == "-" else args.text
        return notefiles.remember(settings, entry, args.title, args.decision, args.tags)
    if command == "keep":
        from . import keep

        return keep.command(settings, args)
    if command == "forget":
        from . import forget

        return forget.forget(settings, args.words, apply=args.yes)
    query = getattr(args, "query", None)
    if command == "recent":
        return commands.recent(settings, query, args.days, args.limit)
    if command == "find":
        payload = commands.find(settings, query)
        if args.legacy_fts5:
            payload["mode"] = "fts5"
        return payload
    if command == "ask":
        return commands.ask(settings, query, args.limit)
    return commands.why(settings, query, args.limit)


def display_config(payload):
    for entry in payload["settings"]:
        value = json.dumps(entry["value"], ensure_ascii=False)
        origin = f" {entry['from']}" if entry["from"] else ""
        print(f"{entry['key']} = {line(value)}  ({entry['source']}{line(origin)})")
    for entry in payload["imports"]:
        print(f"import {entry['kind']} from {line(json.dumps(entry['from'], ensure_ascii=False))}  "
              f"({entry['source']} {line(entry['file'])})")
    project, user = payload["files"]["project"], payload["files"]["user"]
    print(f"project config: {line(project) if project else '—'}")
    print(f"user config: {line(user) if user else '—'}")


def display_init(payload):
    print(f"notes folder: {line(payload['corpus'])}{' (created)' if payload['created_corpus'] else ''}")
    print(f"user config: {line(payload['config'])} ({'written' if payload['created_config'] else 'unchanged'})")
    print(f"indexed: {payload['index']['notes']} notes, {payload['index']['chunks']} passages")


def display(command, payload):
    if command == "config":
        return display_config(payload)
    if command == "init":
        return display_init(payload)
    if command == "setup":
        return agents.display(payload, line)
    if command == "remember":
        print(f"saved: {line(payload['cite'])}{' (decision)' if payload['decision'] else ''}")
        if payload["redacted"]:
            print(f"redacted: {payload['redacted']} key-shaped strings")
        return None
    if command == "keep":
        from . import keep

        return keep.display(payload, line)
    if command == "forget":
        from . import forget

        return forget.display(payload, line, text)
    if "hits" in payload:
        if not payload["hits"]:
            print("No matching passages.")
        # Note text and file names are untrusted: escape terminal control characters.
        for hit in payload["hits"]:
            labels = " · ".join(value for value in (hit["date"], "decision" if hit["decision"] else None) if value)
            print(f"{line(hit['cite'])}{f' ({line(labels)})' if labels else ''}\n{text(hit['text'])}\n")
        if latest := payload.get("latest"):
            print(f"Newest dated hit: {line(latest['cite'])} ({line(latest['date'])})")
    else:
        for label, value in payload.items():
            if isinstance(value, dict):
                print(f"{label}:")
                for key, item in value.items():
                    print(f"  {key}: {line(item)}")
            else:
                print(f"{label}: {line(value) if value is not None else '—'}")
    return None


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        payload = run(args)
    except ConfigError as error:
        print(f"brain: {redact_text(str(error))[0]}", file=sys.stderr)
        return 2
    except (BrainError, OSError, sqlite3.Error) as error:  # settings.py turns TOML errors into these
        print(f"brain: {redact_text(str(error))[0]}", file=sys.stderr)
        return 1
    except Exception as error:  # a traceback would repeat what it broke on
        import traceback

        place = traceback.extract_tb(error.__traceback__)[-1]
        print(f"brain: internal error ({type(error).__name__} in {os.path.basename(place.filename)}, line {place.lineno})", file=sys.stderr)
        return 1
    if payload is None:
        return 0
    payload = redact_all(payload)
    if getattr(args, "json", False):
        output = json.dumps({"schema_version": JSON_VERSION, "command": args.command, **payload}, allow_nan=False)
        sys.stdout.buffer.write(output.encode("ascii") + b"\n")
    else:
        display(args.command, payload)
    return 1 if args.command == "forget" and payload.get("left") else 0
