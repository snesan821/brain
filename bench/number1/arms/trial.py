"""Three changes to Brain, tried on throwaway practice tasks after the scored test was closed. Nothing here is in the product.

mcp HISTORY two     serve only `recall` and `read_note` (an existing setting, no code)
mcp HISTORY plain   ... and print a heading once per answer instead of in front of every passage
mcp HISTORY list    ... and add `list`: every passage with the given words, one line each, in date order, with their number
"""
import json
import re
import sys
from pathlib import Path

LIST = """List EVERY passage that contains the given words, oldest first, one line each, with the total number of matches. Use it when an
answer needs all of them and not the best few: totals, counts, how often, per week, what is still open. words: the one or two words that all of
them must contain (coffee). since/until: ISO days."""
MOST, WIDTH = 150, 170


def every(db, words, since=None, until=None):
    from brain_cli import search
    from brain_cli.redact import redact_text
    terms = [word for word in search.query_words(words)]
    rows = db.execute("""SELECT n.path, c.line, substr(c.date, 1, 10) AS day, c.text FROM search_text s JOIN chunks c ON c.id = s.rowid
        JOIN notes n ON n.id = c.note WHERE search_text MATCH ? AND (? IS NULL OR c.date >= ?) AND (? IS NULL OR c.date < date(?, '+1 day'))
        ORDER BY c.date, n.path, c.line""", ("body : (" + " AND ".join(f'"{t}"' for t in terms) + ")", since, since, until, until)).fetchall() if terms else []
    lines = []
    for path, line, day, text in rows[:MOST]:
        text = " ".join(redact_text(text)[0].split())
        at = min((m.start() for t in terms if (m := re.search(re.escape(t[:5]), text, re.I))), default=0)
        start = max(0, min(at - WIDTH // 2, len(text) - WIDTH))
        speaker = text.split(":")[0] + ": …" if start and ":" in text[:30] else ""
        lines.append(f"[{path}:{line} {day or 'undated'}] {speaker}{text[start:start + WIDTH]}")
    more = f" The first {MOST} are shown; narrow the period for the rest." if len(rows) > MOST else ""
    return f"({len(rows)} passages contain all of these words.{more})\n" + "\n".join(lines)


def serve(variant):
    sys.path.pop(0)
    from brain_cli import cli, mcp_server, recall, store
    if variant in ("plain", "list"):
        answered, line = recall.Session.answer, re.compile(r"(?m)^\[(\S+:\d+) (\S+) ([^\]\n]*)\] ")

        def once(self, *args, **options):
            told = set()

            def shorter(match):
                cite, day, heading = match.groups()
                name = heading.removeprefix(day).strip()
                if not name or (cite.rpartition(":")[0], name) in told:
                    return f"[{cite} {day}] "
                told.add((cite.rpartition(":")[0], name))
                return f"[{cite} {day} {name}] "
            return line.sub(shorter, answered(self, *args, **options))

        recall.Session.answer = once
    if variant == "list":
        begin, call, answer = mcp_server.Brain.__init__, mcp_server.Brain.call, mcp_server.answer

        def start(self, settings):
            begin(self, settings)
            self.specs["list"] = ("List every match", LIST, mcp_server.schema(
                {"words": {**mcp_server.QUERY, "description": "Words every passage must contain."}, "since": mcp_server.DAY, "until": mcp_server.DAY},
                ["words"]), self.specs["recall"][3])

        def listed(self, name, arguments, validator):
            if name != "list":
                return call(self, name, arguments, validator)
            self.ready.wait()
            with store.database(self.settings) as db:
                return every(db, **arguments)

        def plain(brain, name, arguments, validator):
            if name != "list":
                return answer(brain, name, arguments, validator)
            try:
                return brain.call(name, arguments, validator), None, False
            except Exception as error:  # noqa: BLE001 - every failure must reach the client as a tool error
                return f"brain: {error}", None, True

        mcp_server.Brain.__init__, mcp_server.Brain.call, mcp_server.answer = start, listed, plain
    sys.argv = ["brain", "mcp"]
    sys.exit(cli.main())


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve(sys.argv[2])
    sys.path.insert(0, str(Path(__file__).parent))
    import brain
    print(json.dumps(dict(command=str(brain.RUN / "envs/brain/bin/python"), args=[str(Path(__file__).resolve()), "serve", sys.argv[3]],
                          env=dict(brain.settings(sys.argv[2]), BRAIN_MCP_TOOLS='["recall", "read_note"]'))))
