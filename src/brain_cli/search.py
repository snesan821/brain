"""BM25 retrieval, recency queries, and reciprocal rank fusion."""

import re
from datetime import date, timedelta

from . import query_unicode
from .redact import redact_path, redact_text
from .settings import DEFAULT_WEIGHTS

ASCII_TOKEN = re.compile(r"[A-Za-z0-9]+")
RESULT_COLUMNS = "n.path AS file, c.line, c.end, c.heading, c.date, c.decision, c.text"


def query_words(query):
    """Up to 64 distinct words of a query, in order."""
    words = {}
    if query.isascii():
        tokens = ASCII_TOKEN.findall(query)
        lowercase = str.lower
    else:
        tokens = query_unicode.words(query)
        lowercase = query_unicode.lowercase
    for word in tokens:
        words.setdefault(lowercase(word), word)
        if len(words) == 64:
            break
    return list(words.values())


def match_expression(query):
    return " OR ".join(f'"{word}"' for word in query_words(query))


def result(row, score=None):
    hit = dict(row)
    # The index holds redacted text and headings; this is a second look. Paths are stored as they are.
    hit["file"] = redact_path(hit["file"])
    hit["heading"] = redact_text(hit["heading"])[0]
    hit["text"] = redact_text(hit["text"])[0]
    hit["cite"] = f"{hit['file']}:{hit['line']}"
    hit["decision"] = bool(hit["decision"])
    hit["score"] = score
    return hit


def lexical(db, query, limit, *, decisions_first=False, weights=DEFAULT_WEIGHTS):
    expression = match_expression(query)
    if not expression:
        return []
    if decisions_first:
        rows = db.execute(f"""SELECT {RESULT_COLUMNS}, bm25(search_text, ?, ?, ?) AS rank
            FROM search_text JOIN chunks c ON c.id = search_text.rowid
            JOIN notes n ON n.id = c.note
            WHERE search_text MATCH ?
            ORDER BY c.decision DESC, rank, c.id LIMIT ?
        """, (*weights, expression, limit))
    else:
        rows = db.execute(f"""WITH ranked AS MATERIALIZED (
            SELECT rowid, bm25(search_text, ?, ?, ?) AS rank
            FROM search_text WHERE search_text MATCH ?
            ORDER BY rank, rowid LIMIT ?
        ) SELECT {RESULT_COLUMNS}, ranked.rank
          FROM ranked JOIN chunks c ON c.id = ranked.rowid JOIN notes n ON n.id = c.note
          ORDER BY ranked.rank, ranked.rowid
        """, (*weights, expression, limit))
    hits = []
    for row in rows:
        values = dict(row)
        score = -values.pop("rank")
        hits.append(result(values, score))
    return hits


def recent(db, query, days, limit, today=None):
    today = today or date.today()
    since = max(date.min.toordinal(), today.toordinal() - days)
    window = (date.fromordinal(since).isoformat(), today.isoformat())
    join = ""
    match = ""
    args = [*window, limit]
    if query is not None:
        expression = match_expression(query)
        if not expression:
            return (*window, [])
        join = "JOIN search_text ON search_text.rowid = c.id"
        match = "AND search_text MATCH ?"
        args.insert(2, expression)
    rows = db.execute(f"""SELECT {RESULT_COLUMNS} FROM chunks c
        JOIN notes n ON n.id = c.note {join}
        WHERE c.date BETWEEN ? AND ? {match}
        ORDER BY c.date DESC, n.path, c.line LIMIT ?
    """, args)
    return (*window, [result(row) for row in rows])


def fuse(lexical_hits, semantic_hits, limit):
    totals = {}
    passages = {}
    evidence = {}
    for hits in (lexical_hits, semantic_hits):
        seen = set()
        for rank, hit in enumerate(hits, 1):
            file = hit["file"]
            key = (file, hit["line"])
            vote = 1 / (12 + rank)
            if file not in seen:
                totals[file] = totals.get(file, 0) + vote
                seen.add(file)
            passages[key] = passages.get(key, 0) + vote
            previous = evidence.get(file)
            if previous is None or passages[key] > passages[(file, previous["line"])]:
                evidence[file] = hit
    files = sorted(totals, key=lambda file: (-totals[file], file))
    return [dict(evidence[file], score=round(totals[file], 6)) for file in files[:limit]]
