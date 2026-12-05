"""Console entry point and versioned output."""

import argparse
import json
import re
import sqlite3
import sys
import tomllib

from . import hybrid, search, store
from .settings import BrainError, resolve_settings

JSON_VERSION = 1
# A dash followed by these characters is a number, so it is accepted as a query, as clap
# does for the Rust CLI. argparse's own pattern differs between Python versions.
NEGATIVE_NUMBER = re.compile(r"-(?:[0-9]+(?:\.[0-9]*)?(?:[eE][0-9]+)?)?\Z")
LONG_COUNT = re.compile(r"\s*([+-]?)(\d+(?:_\d+)*)\s*")
# Control characters and the bidirectional embedding, override, and isolate controls, which can
# reorder a displayed line. Directional marks (U+200E, U+200F, U+061C) print unchanged.
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")
TEXT_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]")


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


def common_flags(parser):
    parser.add_argument("--config", metavar="FILE", help="read settings from a TOML file")
    parser.add_argument("--corpus", metavar="DIR", help="index or search this Markdown directory")
    parser.add_argument("--db", dest="database", metavar="FILE", help="use this SQLite index")
    parser.add_argument("--json", action="store_true", help="print versioned JSON")


def parser():
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common_flags(common)
    cli = argparse.ArgumentParser(
        prog="brain", parents=[common], description="Search local Markdown notes with line citations.",
    )
    commands = cli.add_subparsers(dest="command", required=True)

    cli._negative_number_matcher = NEGATIVE_NUMBER

    def command(name, help_text, *, query=None, limit=None):
        sub = commands.add_parser(name, help=help_text, description=help_text, parents=[common])
        sub._negative_number_matcher = NEGATIVE_NUMBER
        if query:
            sub.add_argument("query", nargs="?" if name == "recent" else None, help=query)
        if limit:
            sub.add_argument("-n", "--limit", type=positive, default=limit, help=f"maximum hits (default {limit})")
        return sub

    command("index", "Update the index from added, edited, and deleted notes.")
    find = command("find", "Find passages ranked by BM25.", query="words to search for", limit=10)
    find.add_argument("--hybrid", action="store_true", help="combine BM25 and local embeddings")
    command("ask", "Find evidence and identify the newest dated hit.", query="question or topic", limit=8)
    command("why", "Find evidence with decisions first.", query="decision or topic", limit=10)
    recent = command("recent", "List dated passages, newest first.", query="optional topic", limit=20)
    recent.add_argument("--days", type=nonnegative, default=30, help="days back from today (default 30)")
    command("stats", "Show index counts, dates, and embedding coverage.")
    command("embed", "Compute missing local embeddings for hybrid search.")
    return cli


def run(args):
    settings = resolve_settings(args)
    command = args.command
    if command == "index":
        return store.index(settings)
    with store.database(settings, write=command == "embed") as db:
        if command == "stats":
            return {**store.stats(db), "embeddings": hybrid.embedding_status(db)}
        if command == "embed":
            return hybrid.embed(db)
        query = getattr(args, "query", None)
        if command == "recent":
            since, through, hits = search.recent(db, query, args.days, args.limit)
            return {"query": query, "since": since, "through": through, "hits": hits}
        if command == "find":
            mode = "hybrid" if args.hybrid else "bm25"
            if args.hybrid:
                pool = max(64, args.limit * 3)
                lexical_hits = search.lexical(db, query, pool)
                semantic_hits = hybrid.semantic(db, query, pool)
                hits = search.fuse(lexical_hits, semantic_hits, args.limit)
            else:
                hits = search.lexical(db, query, args.limit)
            return {"query": query, "mode": mode, "hits": hits}
        hits = search.lexical(db, query, args.limit, decisions_first=command == "why")
        payload = {"query": query, "hits": hits}
        if command == "ask":
            payload["latest"] = max((hit for hit in hits if hit["date"]), key=lambda hit: hit["date"], default=None)
        return payload


def display(payload):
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


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    try:
        payload = run(args)
    except (BrainError, OSError, sqlite3.Error, tomllib.TOMLDecodeError) as error:
        print(f"brain: {error}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        output = json.dumps({"schema_version": JSON_VERSION, "command": args.command, **payload}, allow_nan=False)
        sys.stdout.buffer.write(output.encode("ascii") + b"\n")
    else:
        display(payload)
    return 0
