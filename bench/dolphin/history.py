"""Build one immutable Brain index per released history. Serve only read tools."""
import hashlib
import json
import re
import sqlite3
import sys
import textwrap
import threading
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

from brain_cli import recall as brain
from brain_cli import hybrid, search, store


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def build(db, sessions):
    for statement in store.SCHEMA:
        db.execute(statement)
    db.execute("INSERT INTO notes VALUES (1,'log',0,0,0)")
    for i, session in enumerate(sessions, 1):
        text, = session["messages"]
        stamp = session["narrative_date"]
        if session["id"] != f"{i:06d}" or not text.strip():
            raise ValueError("unexpected history")
        db.execute("INSERT INTO chunks VALUES (?,1,?,?,'',?,0,?)", (i, i, i, stamp, text))
        db.execute("INSERT INTO search_text(rowid,body) VALUES (?,?)", (i, text))


def build_brain(db, sessions):
    """The same messages as Brain passages of at most 1,600 characters, with their vectors."""
    for statement in store.SCHEMA:
        db.execute(statement)
    db.row_factory = sqlite3.Row
    db.execute("INSERT INTO notes VALUES (1,'log',0,0,0)")
    db.execute("CREATE TABLE message (chunk INTEGER PRIMARY KEY, id INTEGER)")
    for i, session in enumerate(sessions, 1):
        text, = session["messages"]
        parts = [text] if len(text) <= 1600 else [part for line in text.splitlines() if line.strip()
                                                  for part in textwrap.wrap(line, 1600)]
        pieces = [""]
        for part in parts:
            if pieces[-1] and len(pieces[-1]) + len(part) >= 1600:
                pieces.append("")
            pieces[-1] += ("\n" if pieces[-1] else "") + part
        for piece in pieces:
            chunk = db.execute("INSERT INTO chunks SELECT ifnull(max(id),0)+1,1,ifnull(max(id),0)+1,ifnull(max(id),0)+1,"
                               "'',?,0,? FROM chunks", (session["narrative_date"], piece)).lastrowid
            db.execute("INSERT INTO search_text(rowid,body) VALUES (?,?)", (chunk, piece))
            db.execute("INSERT INTO message VALUES (?,?)", (chunk, i))
    hybrid.embed(db, install=True)


def connect(path):
    db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return db


# Marks of a memory tool that an agent may copy into its work. The judge sees neither arm's.
CITES = re.compile(r"\s*[(\[]\s*log:\d+(?:\s*(?:,|and)\s*log:\d+)*\s*[)\]]")
CITE = re.compile(r"\blog:\d+")
TOOL_LINES = re.compile(r"\((?:The user signs as|Matched by words only|Weaker matches from|Left out to stay|"
                        r"Also matching, shown)[^()\"]*\)")
MATCHED = "sqlite-matched"


def store_of(arm):
    """How the arm's index is built: whole messages for the first SQLite tools, Brain's passages for the others."""
    return build if arm.startswith("sqlite") and arm != MATCHED else build_brain


def plain_rank(db, request, topics=(), *, since=None, until=None, **_):
    """The matched arm's ranking: SQLite's own BM25 over the distinct words of the request and topics, nothing else."""
    words = dict.fromkeys(word.lower() for part in (request, " ".join(topics)) for word in search.query_words(part))
    if not words:
        return []
    return [(row[0], -row[1]) for row in db.execute("""SELECT rowid, bm25(search_text) AS rank FROM search_text
        WHERE search_text MATCH ? AND +rowid IN (SELECT id FROM chunks WHERE (? IS NULL OR date >= ?)
        AND (? IS NULL OR date < date(?, '+1 day'))) ORDER BY rank, rowid LIMIT ?""",
        (" OR ".join(f'"{word}"' for word in words), since, since, until, until, brain.POOL))]


def hide_arm(text):
    """Take a memory tool's cites and notices out of what the judge reads, for every arm alike."""
    return CITE.sub("an earlier note", CITES.sub("", TOOL_LINES.sub("", text)))


def lines(rows):
    return "\n".join(f"[{i} {date}] {text}" for i, date, text in rows) or "(no matches)"


def serve(path, arm, log):
    from mcp.server.fastmcp import FastMCP
    server = FastMCP("memory")
    db = connect(path)

    @contextmanager
    def timed():
        start = perf_counter()
        yield
        with log.open("a") as f:
            print(json.dumps((perf_counter() - start) * 1000), file=f)

    def around(message, radius):
        return lines(db.execute("SELECT id,date,text FROM chunks WHERE id BETWEEN ? AND ? ORDER BY id",
                                (message - radius, message + radius)))

    if store_of(arm) is build:
        # sqlite-name starts with the line that names the user, as Brain's first result does. In the runs of
        # December 22 it also said "signs as None" where no name was known.
        name = brain.signer(db) if arm == "sqlite-name" else None
        heading = [f"(The user signs as {name}.)\n"] if name else []

        @server.tool(structured_output=False)
        async def recall(topics: list[str], limit: int = 10) -> str:
            """Search dated user messages with SQLite full-text search. Start with one batch of
            2-4 short groups of rare terms (names, labels, specific nouns) covering each aspect,
            including standing preferences. 10 results is typical, 20 at most. Messages are
            complete. Try a focused follow-up for gaps."""
            if not 1 <= len(topics) <= 5 or not 1 <= limit <= 20 or any(len(q) > 200 for q in topics):
                raise ValueError("use 1–5 topics of ≤200 characters and a limit of 1–20")
            expression = search.match_expression(" ".join(topics))
            with timed():
                return (heading.pop() if heading else "") + lines(db.execute("""SELECT c.id,c.date,c.text FROM search_text
                    JOIN chunks c ON c.id=search_text.rowid WHERE search_text MATCH ?
                    ORDER BY bm25(search_text), c.id LIMIT ?""", (expression or '""', limit)))

        @server.tool(name="around", structured_output=False)
        async def nearby(message: int, radius: int = 2) -> str:
            """Read a message ID and nearby messages in original order. Radius 0-5. Only for missing context."""
            if not 0 <= radius <= 5:
                raise ValueError("radius must be 0–5")
            return around(message, radius)

    else:
        session = brain.Session()
        if arm == MATCHED:
            # Everything else is Brain's own tool over the same index file. Its cut-offs for weak matches are set for
            # Brain's scores. On the learning people they would hide evidence from this arm, so it always fills the answer.
            brain.rank, brain.WEAK, brain.CLOSE = plain_rank, 0, 0
        else:
            threading.Thread(target=hybrid.preload, daemon=True).start()  # as brain mcp does

        @server.tool(structured_output=False, description=brain.DESCRIPTION)
        async def recall(request: str, topics: list[str] = [], since: str | None = None, until: str | None = None,
                         open: list[str] = []) -> str:
            if len(request) > 4000 or len(topics) > 8 or any(len(q) > 400 for q in topics) or len(open) > 10:
                raise ValueError("at most 8 topics and 10 messages to open")
            with timed():
                return session.answer(db, request, topics, since=since, until=until, open=open)

    server.run()


if __name__ == "__main__":
    serve(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]))
