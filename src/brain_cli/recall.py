"""One call that gathers the evidence for a request, ranked by its words, its meaning, dates, speakers and neighbors."""

import calendar
import hashlib
import re
from _thread import allocate_lock
from collections import Counter
from datetime import date
from math import log, sqrt

from . import hybrid
from .redact import indexed, redact_path, redact_text
from .search import RESULT_COLUMNS, query_words, result
from .settings import CHATS, DEFAULT_WEIGHTS, BrainError
from .store import stored_path

# A version of this text that said "every ... without request, topics or open" made agents combine them five times as often as
# before (bench/first/RESULTS-FIRST.md), so the text leaves it out and the answer says it.
DESCRIPTION = """Search the user's dated notes and past chats in one of two ways. One call is usually enough.
1. every: names or phrases. Returns EVERY mention in date order, one line each, and says whether all are shown. It adds
nothing up: decide which rows count (not a refund or a sum) and add those yourself. For totals, counts, how often,
first or last time, which week or month, what is open or coming up, and before you recommend something: all the user
ever said about it. An item matches where all its words occur together; "$" is any amount of money. Give every name the
thing goes by: ["steps"], ["movie", "film", "director"], for food ["breakfast $", "lunch $", "dinner $", "groceries $",
"coffee $"]. after: only to go on with a list that was cut.
2. request (the user's request, word for word) and topics (2-4 short groups of rare words expected in the text). Returns
whole passages, best first, each once. For everything else.
since/until: ISO days, limit when it was written. open: files to read whole, or file:line with its neighbors, or
file:from-to.
The newest statement counts; in one file a higher line is later. Answer with the current state and leave out what was
replaced or removed, unless asked. If the user both claims and denies that something ever happened, quote both and ask
which is right. Give totals and time spans as one number with its parts or dates. How long a task took counts its first
and last day; the time between two events does not. A week may start on Sunday or Monday: search from the earlier day
and give both totals if they differ."""

# Said once where chats are kept (brain keep), by the server and by the first answer that shows one.
PRECEDENCE = "What was said later replaces what was said earlier; on the same day a note counts more than a chat, and the user's words more than the assistant's."

MONTHS = {name.lower(): number for names in (calendar.month_name, calendar.month_abbr)
          for number, name in enumerate(names) if name} | {"sept": 9}
MONTH = "(" + "|".join(sorted(MONTHS, key=len, reverse=True)) + r")\b\.?"
DAY = r"(\d{1,2})(?:st|nd|rd|th)?\b"
YEAR = r"((?:19|20)\d\d)\b"
DATE = re.compile(rf"\b{YEAR}-(\d\d)-(\d\d)|\b{MONTH}\s*{DAY},?\s+{YEAR}"
                  rf"|\b{MONTH}(?:\s*(?:-|–|to|through)\s*{MONTH})?,?\s+{YEAR}|\b{YEAR}", re.IGNORECASE)
SIGNATURE = re.compile(r"\b(?:Thanks|Thank you|Regards|Sincerely|Best|Cheers)[,.!]?\s+(?:[-–—]\s*)?"
                       r"([A-Z](?:[^\W\d_]|['’-])+(?: [A-Z](?:[^\W\d_]|['’-])+){1,2})(?=\s*(?:[.!`\"”’]|$))",
                       re.MULTILINE)
# FTS5 scales BM25's k1 down by the column weight. At 3, matching more of the words beats repeating one.
SATURATION = 3
MEANING = 0.8  # share of the score from the neural match; words have the rest
SPOKEN = 0.3  # in a chat log, for a message by the user or by someone the request names
DATED = 0.5  # for a passage from a day the request names; months and years get less
NOTED, LATER = 0.1, 0.1  # where chats are kept: for a note over a chat, and for the latest day over the first one
POOL = 2000
ROOM = 12000  # characters of passages and their headings in one answer, opened ones included
CITED = 60  # characters of a cite that come on top of that; a longer one takes the rest from the room
TITLE = 200  # characters of a heading that an answer shows
MOST = 40  # passages in one answer
LONGEST = 4200  # characters of a cite that open takes: the longest path Linux has, 4,096, and the lines behind it
LISTED = 24000  # characters of one list of every match, first and last lines included
AROUND = 80  # characters a row shows on both sides of a match in a long passage
ROW = 1200  # characters of a passage in one row
CITE, LINES = re.compile(r":\d+$"), re.compile(r":(\d+)-(\d+)(?:\+(\d+))?$")  # file:from-to+characters goes on inside a long line
LINK = re.compile(r"\[([^\]]*)\]\(\S*?\)")
FRONTMATTER = re.compile(r"---\n.*?\n---(?:\n|$)", re.DOTALL)
SPEAKER = re.compile(r"(?:\*\*)?\w[^:\n*]{0,30}(?:\*\*)?(?: \(?\d\d?:\d\d\)?)?:")
SIGNS = re.compile(r"[$€£¥%#]")  # what the full-text index leaves out and a list can still ask for
# "$" in a list is any amount of money: a currency sign, or without one a number with a code or a name
CURRENCY = "[$€£¥₹₽₩₺₪₫₴₦฿]"
CODE = "(?:USD|EUR|GBP|JPY|CNY|CHF|CAD|AUD|NZD|HKD|SGD|INR|SEK|NOK|DKK|PLN|CZK|HUF|BRL|MXN|KRW|ZAR|TRY|ILS|RUB|THB)"
NAME = "(?:[Dd]ollars?|[Bb]ucks?|[Ee]uros?)"
DIGITS = r"\d(?:[\d.,'’  ]*\d)?"
AMOUNT = re.compile(rf"(?:\b[A-Z]{{1,2}})?{CURRENCY}\s?[-−]?(?:{DIGITS})?|\b{CODE}\s?{DIGITS}|(?<![\w.,/:]){DIGITS}\s?(?:{CODE}\b|{NAME}\b)")
WEAK, CLOSE = 0.6, 0.8  # of the best score: below the first a passage is left out, below the second it is background
WEAK_CHAT = 0.5  # instead of WEAK where chats are kept: what people say in passing matches less well than what they note
ASKED = 0.95  # of a reply's score, for the message that it answers: a reply alone does not say what the user said


def date_windows(text):
    """Find the days, months and years a request names, each with how strongly it favors notes from then."""
    windows = []
    for match in DATE.finditer(text):
        year, month, day, name, named_day, named_year, first, last, month_year, alone = match.groups()
        if first:
            windows.append((f"{month_year}-{MONTHS[first.lower()]:02}-01",
                            f"{month_year}-{MONTHS[(last or first).lower()]:02}-31", 1.5))
        elif alone:
            windows.append((f"{alone}-01-01", f"{alone}-12-31", 1.2))
        else:
            when = (f"{year}-{month}-{day}" if year else f"{named_year}-{MONTHS[name.lower()]:02}-{int(named_day):02}")
            windows.append((when, when, 2.0))
    return sorted(windows, key=lambda window: -window[2])[:8]


def scaled(scores):
    """Divide by the best score, so the best passage has 1."""
    best = max(scores.values(), default=0) or 1
    return {chunk: score / best for chunk, score in scores.items()}


def rank(db, request, topics=(), *, since=None, until=None, weights=DEFAULT_WEIGHTS, encoder=None, words_only=False):
    """Every candidate passage for the whole request at once, best first, as (chunk, score).

    Words are scored with BM25 and meaning with the vectors from brain embed. Without vectors, or with words_only,
    words decide alone. since and until choose the passages first, so the best candidates are the best of that period.
    """
    text = " ".join([request, *topics])
    words = [word for part in (request, " ".join(topics)) for word in query_words(part)]
    if not words:
        return []
    windows = date_windows(request)
    favored = " ".join("WHEN date BETWEEN date(?, '-2 days') AND date(?, '+5 days') THEN ?" for _ in windows)
    period = "(? IS NULL OR date >= ?) AND (? IS NULL OR date < date(?, '+1 day'))"
    bounds = (since, since, until, until)
    places = db.execute(f"""SELECT id, note, substr(date, 1, 10) AS day, substr(text, 1, 40) AS opening, length(text) AS size,
        rtrim(text) LIKE '%?' AS asks, {f'CASE {favored} ELSE 1 END' if windows else '1'} AS dated FROM chunks
        WHERE {period}""", (*(value for window in windows for value in window), *bounds)).fetchall()
    total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    # The plus sign makes SQLite match the words first. Without it, it would look up every passage of the period.
    inside = f"AND +rowid IN (SELECT id FROM chunks WHERE {period})" if since or until else ""
    found = scaled({row[0]: -row[1] for row in db.execute(f"""SELECT rowid, bm25(search_text, ?, ?, ?) AS rank
        FROM search_text WHERE search_text MATCH ? {inside} ORDER BY rank, rowid LIMIT ?""",
        (*(SATURATION * weight for weight in weights), " OR ".join(f'"{word}"' for word in words),
         *(bounds if inside else ()), POOL))})
    if not words_only and has_vectors(db):
        def rarity(word):
            count = db.execute("SELECT count(*) FROM search_text WHERE search_text MATCH ?", (f'"{word}"',)).fetchone()[0]
            return sqrt(log(1 + (total - count + 0.5) / (count + 0.5)))

        meaning = hybrid.match(db, text, POOL, encoder=encoder, weigh=rarity,
                               within={row["id"] for row in places} if inside else None)
        # A passage added since the last brain embed has no vector yet, so its words stand in.
        meaning |= {row[0]: found.get(row[0], 0) for row in db.execute("""SELECT c.id FROM chunks c
            LEFT JOIN vectors v ON v.chunk = c.id AND v.model = ? WHERE v.chunk IS NULL""", (hybrid.MODEL,))}
        found = {chunk: (1 - MEANING) * found.get(chunk, 0) + MEANING * meaning.get(chunk, 0)
                 for chunk in found.keys() | meaning.keys()}
    # A label such as "user:" that opens one passage in twenty or more is a speaker in a chat log.
    labels = {row["id"]: row["opening"].partition(":")[0].lower() for row in places if ":" in row["opening"]}
    named = {"user", *(word.lower() for word in words)}
    speakers = {label for label, count in Counter(labels.values()).items() if count * 20 >= len(places) and label in named}
    every, places = places, {row["id"]: row for row in places if row["id"] in found}
    for chunk, row in places.items():
        found[chunk] += SPOKEN * (labels.get(chunk) in speakers) + DATED * (row["dated"] - 1)

    chats = kept_chats(db)
    if chats:
        days = sorted({row["day"] for row in places.values() if row["day"]})
        later = {day: LATER * number / max(1, len(days) - 1) for number, day in enumerate(days)}
        for chunk, row in places.items():
            # A note gets what a message by the user gets, and NOTED on top.
            found[chunk] += (NOTED + SPOKEN * ("user" in speakers)) * (row["note"] not in chats) + later.get(row["day"], 0)

    def beside(chunk, row):
        """A short message leans on the better of its two neighbors, a long one hardly at all. A reply gains from its question."""
        near = {other: found[other] for other in (chunk - 1, chunk + 1) if other in places
                and (places[other]["note"], places[other]["day"]) == (row["note"], row["day"])}
        asked = chunk - 1 in near and places[chunk - 1]["asks"]
        return 30 / (50 + row["size"]) * max(near.values(), default=0) + 0.1 * asked * near.get(chunk - 1, 0)

    scores = {chunk: found[chunk] + beside(chunk, row) for chunk, row in places.items()}
    if chats:
        opened = {row["id"]: row["opening"] for row in every if row["note"] in chats}
        for chunk in sorted(opened.keys() & scores.keys()):
            before = chunk
            while opened.get(before, "").startswith("assistant:"):
                before -= 1
            if opened.get(before, "").startswith("user:"):
                scores[before] = max(scores.get(before, 0), ASKED * scores[chunk])
        scores = {chunk: score for chunk, score in scores.items() if not opened.get(chunk, "").startswith("# ")}  # a chat's own heading says nothing
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def kept_chats(db):
    """The notes that brain keep wrote; empty for everybody who does not use it."""
    return {row[0] for row in db.execute("SELECT id FROM notes WHERE path > ? AND path < ?", (f"{CHATS}/", f"{CHATS}0"))}  # "0" follows "/"


def has_vectors(db):
    """Whether most passages have a vector, so that meaning can take part."""
    status = hybrid.embedding_status(db)
    return status["embedded"] > status["pending"]


def recall(db, request, topics=(), *, limit=MOST, since=None, until=None, **options):
    """The best passages for a request, complete, as search results."""
    since, _, until, _ = period(since, until)
    ranked = rank(db, request, topics, since=since, until=until, **options)[:limit]
    return [result(db.execute(f"SELECT {RESULT_COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note WHERE c.id = ?",
                              (chunk,)).fetchone(), score) for chunk, score in ranked]


def signer(db):
    """The name most sign-offs in the notes carry, so an agent knows who "I" is. None when unclear."""
    rows = db.execute("""SELECT c.text FROM search_text JOIN chunks c ON c.id = search_text.rowid
        WHERE search_text MATCH 'thanks OR thank OR regards OR sincerely OR best OR cheers'""")
    names = Counter(name for row in rows for name in SIGNATURE.findall(indexed(row["text"])))
    (name, count), = names.most_common(1) or [("", 0)]
    return name if count >= 3 and count * 3 >= names.total() * 2 else None


def iso(day):
    """A day as the index writes it, given as 2026-04-05, 20260405 or 2026-W14-7. Every Python version reads the same."""
    if not day:
        return None
    try:
        if found := re.fullmatch(r"(\d{4})-W(\d\d)-(\d)", day, re.ASCII):
            return date.fromisocalendar(*map(int, found.groups())).isoformat()
        if found := re.fullmatch(r"(\d{4})(-?)(\d\d)\2(\d\d)", day, re.ASCII):
            return date(int(found[1]), int(found[3]), int(found[4])).isoformat()
    except ValueError:
        pass
    raise BrainError(f"{day[:20]} is not a day like 2026-12-05, 20261205 or 2026-W49-6")


def period(since, until):
    since, until = iso(since), iso(until)
    if since and until and since > until:
        raise BrainError(f"since {since} is later than until {until}")
    return since, since, until, until


def excerpt(text, spans):
    """The text around the matched words in one line, with the speaker of a chat message; a short text whole."""
    if len(text) <= 3 * AROUND:
        return LINK.sub(r"\1", " ".join(text.split()))
    pieces = []
    for start, end in sorted(spans) or [(0, 0)]:
        if sum(stop - begin for begin, stop in pieces) > ROW:
            break
        # A cut goes to the next space, but never further than AROUND again: a word can be longer than the whole list.
        first, last = max(0, start - AROUND), min(len(text), min(end, start + AROUND) + AROUND)
        start = text.rfind(" ", max(0, first - AROUND), first) + 1 or max(0, first - AROUND)
        end = text.find(" ", last, last + AROUND)
        end = min(len(text), last + AROUND) if end < 0 else end
        if pieces and start <= pieces[-1][1]:
            pieces[-1][1] = max(end, pieces[-1][1])
        else:
            pieces.append([start, end])
    label = SPEAKER.match(text)
    shown = " … ".join(" ".join(text[start:end].split()) for start, end in pieces)
    shown = (f"{label.group()} … " if label and pieces[0][0] else "") + LINK.sub(r"\1", shown)
    cut = len(shown) > ROW
    return shown[:ROW] + (" …" if cut or pieces[-1][1] < len(text) else "")


def matches(db, item, bounds):
    """The passages that have all words and signs of an item, each with the places of the matched words, the ids of those that
    have only the words, and whether the signs were given up because nothing has them."""
    words, signs = query_words(item), set(SIGNS.findall(item))
    inside = "(? IS NULL OR c.date >= ?) AND (? IS NULL OR c.date < date(?, '+1 day'))"
    if words:
        rows = db.execute(f"""SELECT c.id, highlight(search_text, 0, char(2), char(3)) FROM search_text
            JOIN chunks c ON c.id = search_text.rowid WHERE search_text MATCH ? AND {inside}
            """, ("body : (" + " AND ".join(f'"{word}"' for word in words) + ")", *bounds)).fetchall()
    elif signs:
        rows = db.execute(f"SELECT c.id, c.text FROM chunks c WHERE {inside}", bounds)
    else:  # neither a word nor a sign, such as an emoji
        rows = db.execute(f"SELECT c.id, c.text FROM chunks c WHERE instr(c.text, ?) AND {inside}", (item.strip() or "\0", *bounds))

    def places(sign, text):
        """Where a sign stands. "$" is any amount of money, also in another currency or behind the number."""
        if sign == "$":
            return {match.span() for match in re.finditer(CURRENCY, text)} or {match.span() for match in AMOUNT.finditer(text)}
        return {match.span() for match in SIGNS.finditer(text) if match.group() == sign}

    found, plain = {}, {}
    for chunk, marked in rows:
        parts, marks, start = re.split("[\x02\x03]", marked), set(), 0
        for number, part in enumerate(parts):
            if number % 2:
                marks.add((start, start + len(part)))
            start += len(part)
        plain[chunk] = marks
        text = "".join(parts)
        stand = [places(sign, text) for sign in signs]
        if all(stand):
            found[chunk] = marks.union(*stand)
    if not found and words and signs:  # "steps $": there may be steps, but no money
        return plain, set(), bool(plain)
    return found, plain.keys() - found.keys() if words else set(), False


def repeats(reply, message):
    """Whether a reply is the text of the message before it, letter for letter. Anything else may correct or answer it."""
    return reply.partition(":")[2].strip() == message.partition(":")[2].strip()


def ticket(row):
    """What after takes to go on behind a row: always short, whatever its folders are called."""
    return hashlib.sha256(f"{row['file']}:{row['line']}".encode("utf-8", "surrogatepass")).hexdigest()[:12]


def brief(text):
    """Words of the request as the first line of a list repeats them, so that they leave room for the rows."""
    text = redact_text(text)[0]
    return text if len(text) <= 500 else text[:499] + "…"


def listing(db, items, since=None, until=None, after=""):
    """Every passage that has all words of an item, one line each in date order, and how many there are. It adds nothing up.

    after goes on behind a passage of the same list, by its place and not by its day, so that a day of any length is read to its end.
    """
    bounds, spans, counts, notes, wordless = period(since, until), {}, {}, [], set()
    for item in items:
        found, others, given_up = matches(db, item, bounds)
        counts[item] = len(found)
        wordless.update(others)
        if given_up:
            notes.append(brief(f"no {'amount of money' if '$' in item else 'sign'} with {' '.join(query_words(item))}"))
        for chunk, places in found.items():
            spans.setdefault(chunk, set()).update(places)
    rows = db.execute(f"""SELECT c.id, c.note, {RESULT_COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note
        WHERE c.id IN ({",".join(map(str, spans))}) ORDER BY c.date IS NULL, c.date, n.path, c.line""").fetchall()
    said = {(row["note"], row["id"]): row["text"] for row in rows if row["text"].startswith("user:")}
    hits, same_text = [], 0
    for row in rows:
        before = said.get((row["note"], row["id"] - 1))
        if before and row["text"].startswith("assistant:") and repeats(row["text"], before):
            same_text += 1
            continue
        hit = result(row)
        same = hit["text"] == row["text"]  # otherwise a key was taken out and the places have moved
        hit["shown"] = f"{hit['cite']} {excerpt(hit['text'], spans[row['id']] if same else ())}"
        hit["ticket"] = ticket(row)
        hits.append(hit)
    if same_text:
        notes.append(f"{same_text} assistant replies with the same text as the message before them left out")
    if others := wordless - spans.keys():
        notes.append(f"{len(others)} more have the words but no amount or sign")
    if missing := [item for item, count in counts.items() if not count]:
        notes.append(f"nothing for {brief(', '.join(missing))}")
    begin = 0
    if after and after != "start":
        begin = next((place for place, hit in enumerate(hits, 1) if after in (hit["ticket"], hit["cite"])), None)
        if begin is None:
            raise BrainError(f"{redact_text(after)[0][:200]} is not in this list; pass the same every, since and until as before and the after it named")
    room, lines, day, end = LISTED - 400 - sum(map(len, notes)), [], "", begin  # 400 for the rest of the first lines
    if not after and sum(len(hit["shown"]) for hit in hits if not hit["text"].startswith("assistant:")) > 2 * LISTED:
        notes.insert(0, "too many to list, ask again with rarer words that occur together, fewer items or a shorter period, or page through all with after start; " +
                     brief(", ".join(f"{item}: {count}" for item, count in counts.items())))
        room = 0
    for hit in hits[begin:]:
        dated = [f"{hit['date'] or 'undated'}:"] if hit["date"] != day and (hit["date"] is None or hit["date"] not in hit["file"]) else []
        room -= sum(len(line) + 1 for line in (*dated, hit["shown"]))
        if room < 0:
            break
        day = hit["date"]
        lines += [*dated, hit["shown"]]
        end += 1
    if lines:
        part = "all shown" if end - begin == len(hits) else f"{'only the first ' + str(end) if not begin else f'{begin + 1} to {end}'} shown"
        notes.insert(0, part + (f", for the rest ask again with after {hits[end - 1]['ticket']}" if end < len(hits) else ", the end of the list" if begin else ""))
    elif begin:
        notes.insert(0, "the end of the list")
    return "\n".join([f"({len(hits)} matches{'; ' * bool(notes)}{'; '.join(notes)}.)", *lines])


def cites(places):
    """The first ten places, or as many as fit into a short line."""
    shown, room = [], 1000
    for cite in places[:10]:
        room -= len(cite) + 2
        if room < 0:
            break
        shown.append(cite)
    left = len(places) - len(shown)
    return ", ".join(shown) + (f" and {left} more" if shown else f"{left} with long names") * bool(left)


def long(file, times=1):
    """What a file with a long name takes of an answer's room, for every time that it is named."""
    return times * max(0, len(file) - CITED)


def place(hit, position):
    """The line of a character of a passage and the characters before it in that line."""
    before = hit["text"][:position]
    return hit["line"] + before.count("\n"), position - (before.rfind("\n") + 1)


def whole(db, cite, room):
    """A note, or exactly the lines of a file:from-to cite, as far as there is room, each passage behind its line number.

    What does not fit is named by the cite that reads on, also in the middle of a long line.
    """
    found = LINES.search(cite)
    file, first, last, skip = (cite[:found.start()], int(found[1]), int(found[2]), int(found[3] or 0)) if found else (cite, 0, 10**9, 0)
    if first > last:
        raise BrainError(f"{redact_text(cite)[0][:200]} ends before it starts")
    path = stored_path(db, file)
    rows = db.execute(f"""SELECT {RESULT_COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note
        WHERE n.path = ? AND c.end >= ? AND c.line <= ? ORDER BY c.line""", (path, first, last)).fetchall()
    if not rows:
        if db.execute("SELECT 1 FROM notes WHERE path = ?", (path,)).fetchone():
            return f"[{redact_path(path)}] (no text in {f'lines {first}-{last}' if found else 'this note'})", room
        raise BrainError(f"{redact_text(cite)[0][:200]} is not in the index; pass a cite or a file from a recall result")
    lines = [f"[{redact_path(rows[0]['file'])} {rows[0]['date'] or 'undated'}]"]
    room -= long(path, 2)
    last = min(last, rows[-1]["end"])
    for hit in map(result, rows):
        text, start, end = hit["text"], 0, len(hit["text"])
        if text.count("\n") == hit["end"] - hit["line"]:  # always, unless a key over several lines was just taken out
            starts = [0, *(match.end() for match in re.finditer("\n", text)), len(text) + 1]
            start = starts[max(first - hit["line"], 0)]
            end = starts[min(last, hit["end"]) - hit["line"] + 1] - 1
        if not found and hit["line"] == 1 and (head := FRONTMATTER.match(text)):
            start = head.end()
        if hit["line"] <= first <= hit["end"]:
            start = min(start + skip, end)
        if start >= end:
            continue
        # A passage that a fresh answer can hold waits for one. A longer one is cut where the room ends.
        number = f"{place(hit, start)[0]} "
        takes = len(number) + end - start
        stop = end if takes <= room else start if takes <= ROOM - long(path, 2) else max(start, start + room - len(number))
        if stop > start:
            lines.append(number + text[start:stop])
            room -= len(number) + stop - start
        if stop < end:
            line, inside = place(hit, stop)
            lines.append(f"(cut here for the size limit; open {hit['file']}:{line}-{last}{f'+{inside}' * bool(inside)} for the rest)")
            break
    return "\n".join(lines), max(0, room)


def read(db, cite, around=1):
    """The passage at a file:line cite, then the ones beside it in the same note."""
    file, _, line = cite.rpartition(":")
    row = db.execute("""SELECT c.id, c.note FROM chunks c JOIN notes n ON n.id = c.note
        WHERE n.path = ? AND c.line <= ? ORDER BY c.line DESC LIMIT 1
    """, (stored_path(db, file), int(line) if line.isdigit() else -1)).fetchone()
    if row is None:
        raise BrainError(f"{redact_text(cite)[0][:200]} is not in the index; pass a cite from a recall result")
    return [result(hit) for hit in db.execute(f"""SELECT {RESULT_COLUMNS}
        FROM chunks c JOIN notes n ON n.id = c.note WHERE c.note = ? AND c.id BETWEEN ? AND ? ORDER BY c.id != ?, c.line
    """, (row["note"], row["id"] - around, row["id"] + around, row["id"]))]


def title(hit):
    """The heading as an answer shows it: without its date, and no longer than a short text it stands over."""
    heading = " ".join(hit["heading"].replace(hit["date"] or "\0", "").split())
    most = min(TITLE, max(40, len(hit["text"])))
    return heading if len(heading) <= most else heading[:most - 1] + "…"


def size(hit):
    """What a passage takes of an answer's ROOM: its text and its heading, as block() shows them, and what is long about its cite."""
    return min(len(title(hit)) + len(hit["text"]) + long(hit["file"]), ROOM)


def block(hit, named=()):
    """A passage as an answer shows it. A heading in named was shown before and is left out."""
    heading, text = "" if (hit["file"], hit["heading"]) in named else title(hit), hit["text"]
    if len(heading) + len(text) + long(hit["file"]) > ROOM:
        stop = ROOM - len(heading) - 50 - long(hit["file"], 2)
        line, inside = place(hit, stop)
        text = text[:stop] + f" (cut here for the size limit; open {hit['file']}:{line}-{hit['end']}{f'+{inside}' * bool(inside)} for the rest)"
    return f"[{hit['cite']} {hit['date'] or 'undated'}{' ' if heading else ''}{heading}] {text}"


class Session:
    """One agent's recall calls. A passage is sent once, and later calls name it instead of repeating it.

    The whole text behind each cite is remembered, also what was cut off, so a passage that changed since then is sent again, also when
    it went back to what it said before.
    """

    def __init__(self):
        self.shown = None
        self.told = False  # that words decide alone
        self.explained = False  # which of two statements counts, where chats are kept
        self.lock = allocate_lock()

    def answer(self, db, request="", topics=(), *, open=(), every=(), after="", limit=MOST, **options):
        since, _, until, _ = period(options.pop("since", None), options.pop("until", None))
        options |= dict(since=since, until=until)
        if every:
            if open:
                raise BrainError("every and open exclude each other; ask again with one of them")
            # Agents often send a request along with a list. Refusing the whole call made them pay for another turn, so they get
            # the list and are told what was not done.
            left = " and ".join(name for name, given in (("request", request.strip()), ("topics", topics)) if given)
            told = f"(Only the list was made. {left} not searched; if you still need that, ask again without every.)\n" if left else ""
            return told + listing(db, every, since, until, after)
        if after:
            raise BrainError("after continues a list; pass the same every, since and until with it")
        with self.lock:
            return self._answer(db, request, topics, open, limit, options)

    def _answer(self, db, request, topics, open, limit, options):
        lines = []
        if self.shown is None:
            self.shown = {}
            if name := signer(db):
                lines.append(f"(The user signs as {name}.)")
        room, named = ROOM, set()
        left = []
        for file in [cite for cite in open if not CITE.search(cite)]:
            if long(file, 2) > room:
                left.append(file)
                continue
            text, room = whole(db, file, room)
            lines.append(text)
        opened, omitted, room = self.opened(db, [cite for cite in open if CITE.search(cite)], room)
        options["limit"] = limit + len(self.shown)
        reason = None if has_vectors(db) else "most notes have no vectors yet; brain embed computes them"
        try:
            ranked = recall(db, request, topics, **options, words_only=reason is not None)
        except hybrid.ModelError as error:
            reason = str(error)
            ranked = recall(db, request, topics, **options, words_only=True)
        if reason and request and not self.told:
            self.told = True
            lines.append(f"(Matched by words only: {reason}.)")
        best = ranked[0]["score"] if ranked else 0
        weak = WEAK_CHAT if kept_chats(db) else WEAK
        waiting = {hit["cite"] for hit in opened} | set(omitted)
        fresh = []
        for hit in ranked:
            if hit["cite"] in waiting or self.shown.get(hit["cite"]) == (hit["heading"], hit["text"]):
                continue
            if hit["score"] < weak * best or len(fresh) == limit or size(hit) > room:
                break
            fresh.append(hit)
            room -= size(hit)
        repeated = [hit["cite"] for hit in ranked[:10]
                    if hit["cite"] not in waiting and self.shown.get(hit["cite"]) == (hit["heading"], hit["text"])]
        weaker = next((hit["cite"] for hit in fresh if hit["score"] < CLOSE * best), None)
        if not self.explained and any(hit["file"].startswith(f"{CHATS}/") for hit in (*opened, *fresh)):
            self.explained = True
            lines.append(f"({CHATS}/ holds past chats, everything else is notes. {PRECEDENCE})")
        for hit in [*opened, *fresh]:
            if hit["cite"] == weaker:
                lines.append("(Weaker matches from here on, for background.)")
            lines.append(block(hit, named))
            named.add((hit["file"], hit["heading"]))
            self.shown[hit["cite"]] = hit["heading"], hit["text"]
        if left or omitted:
            lines.append(f"(Left out to stay within the size limit: {cites([*left, *omitted])})")
        if repeated:
            lines.append(f"(Also matching, shown earlier: {cites(repeated)})")
        return "\n".join(lines) or "(no matches)"

    def opened(self, db, cites, room):
        """The cited passages and their neighbors in note order, the cited ones that do not fit, and the room left.

        The cited passages have the first claim on the room. since and until do not apply: a cite names its place.
        """
        groups = [read(db, cite) for cite in cites]
        chosen, omitted = {}, []
        for cited, hits in ((True, [group[0] for group in groups]), (False, [hit for group in groups for hit in group[1:]])):
            for hit in hits:
                if hit["cite"] in chosen or hit["cite"] in omitted:
                    continue
                if size(hit) <= room:
                    chosen[hit["cite"]] = hit
                    room -= size(hit)
                elif cited:
                    omitted.append(hit["cite"])
        order = {hit["cite"]: None for group in groups for hit in sorted(group, key=lambda hit: hit["line"])}
        return [chosen[cite] for cite in order if cite in chosen], omitted, room
