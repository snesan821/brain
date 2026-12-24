"""The matched control: Brain's own MCP server, texts, inputs, limits and index, with plain SQLite BM25 as the ranking.

The change is the one of the last rematch (bench/dolphin/history.py, plain_rank): the distinct words of the request and topics,
SQLite's bm25() with default settings, no vectors, and no cut-offs for weak matches, because those are set for Brain's scores.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def plain_rank(db, request, topics=(), *, since=None, until=None, **_):
    from brain_cli import recall, search
    words = dict.fromkeys(word.lower() for part in (request, " ".join(topics)) for word in search.query_words(part))
    if not words:
        return []
    return [(row[0], -row[1]) for row in db.execute("""SELECT rowid, bm25(search_text) AS rank FROM search_text
        WHERE search_text MATCH ? AND +rowid IN (SELECT id FROM chunks WHERE (? IS NULL OR date >= ?)
        AND (? IS NULL OR date < date(?, '+1 day'))) ORDER BY rank, rowid LIMIT ?""",
        (" OR ".join(f'"{word}"' for word in words), since, since, until, until, recall.POOL))]


def serve():
    sys.path.pop(0)  # arms/brain.py must not shadow anything of the installed package
    from brain_cli import cli, commands, hybrid, recall
    recall.rank, recall.WEAK, recall.CLOSE = plain_rank, 0, 0
    recall.has_vectors = lambda db: True  # no notice about missing vectors: this arm never uses any
    hybrid.preload = lambda: None
    find = commands.find
    commands.find = lambda settings, query, limit, hybrid=False: find(settings, query, limit, False)
    sys.argv = ["brain", "mcp"]
    sys.exit(cli.main())


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve()
    import brain
    print(json.dumps(dict(command=str(brain.RUN / "envs/brain/bin/python"), args=[str(Path(__file__).resolve()), "serve"],
                          env=brain.settings(sys.argv[2]))))
