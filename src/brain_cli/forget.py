"""brain forget: a command for a person that takes a name, a number or a phrase out of the notes, the kept chats and the index.

What goes with it: in a kept chat the paragraph that holds it and the reply to that; in the inbox the whole entry; under a heading that
holds it the whole section; elsewhere the list item, the table row, the line of code or the sentence. File names are not changed.

There is one rule: without --yes it lists the exact text of the exact files, and with --yes it removes that list or refuses. The list names
byte ranges; a new file is the old one without them. Before the first note changes, all of them are copied into a folder outside the notes,
which brain never deletes. Afterwards the full-text index is built again, the file of the index is compacted, and the notes folder and the
tables of the index are searched for what was to go.
"""

import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import sys
import unicodedata
from bisect import bisect_right
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from . import notefiles, store
from .confide import HIDDEN, plain_words
from .keep import BREAK, NO_MORE, SPACE, UNSPACED, digits_of, embed_later, number_pattern, state, write_whole
from .markdown import FENCE, heading
from .redact import redact_path
from .settings import CHATS, BrainError, data_dir, resolve

SHORTEST = 3  # letters and digits of a phrase
LARGEST = 1024 ** 3  # bytes of a file that the search reads
BLOCK = 1 << 24
COPIES = "forgotten-copies"  # beside the per-user indexes: the files as they were
RUN = re.compile(r"\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d-[0-9a-f]{8}")  # the folder of one run in it


# How a phrase may be written

MARKUP = r"[*`~_]{0,3}"
APART = rf"(?:{MARKUP}(?:{SPACE}{{1,4}}|[_\u2010\u2011-]|%20|&nbsp;|{BREAK}){MARKUP})"
ALIKE = {"'": "['\u2018\u2019\u02bc]", '"': "[\"\u201c\u201d\u201e]", "-": "[\u2010\u2011-]"}
ALIKE |= dict.fromkeys("\u2018\u2019\u02bc", ALIKE["'"]) | dict.fromkeys("\u201c\u201d\u201e", ALIKE['"'])
HANGUL = re.compile("[\uac00-\ud7af]")


@lru_cache(maxsize=1)
def marks():
    """A class of the marks that change the letter before them: "Zoe" is not in a "Zoe" that goes on with two dots."""
    codes = [code for code in range(0x300, 0x11FFF) if unicodedata.category(chr(code))[0] == "M"]
    starts = [code for code in codes if code - 1 not in (known := set(codes))]
    return "[" + "".join(f"{chr(code)}-{chr(next(end for end in range(code, 0x12000) if end + 1 not in known))}" for code in starts) + "]"


def letter(character):
    """One character in small and capital, composed and decomposed."""
    if character in ALIKE:
        return ALIKE[character]
    forms = {unicodedata.normalize(form, way) for way in (character, character.upper(), character.lower()) for form in ("NFC", "NFD")}
    forms = sorted({way for way in forms if way == character or way.lower() != character.lower()}, key=lambda way: (-len(way), way))
    return re.escape(forms[0]) if len(forms) == 1 else "(?:" + "|".join(map(re.escape, forms)) + ")"


def pattern(phrase):
    """A phrase in any case and spacing: "0815 77" also as 081577 or 0815-77, "Red Lion" also as red_lion. Other punctuation is meant as it is.

    A number counts only whole: 1234 is not in 12.34, 1234.50 or 555-1234."""
    phrase = re.sub(f"[{HIDDEN}]", "", unicodedata.normalize("NFC", phrase)).strip()
    if sum(unicodedata.category(character)[0] in "LMN" for character in phrase) < SHORTEST:
        raise BrainError(f"too short to forget: give at least {SHORTEST} letters or digits")
    if digits := digits_of(phrase):
        ends = [found.end() for found in re.finditer("[0-9]", phrase)]
        return number_pattern(digits, [place for place in range(1, len(ends)) if ends[place] - ends[place - 1] > 1])
    words = [word for word in re.split(r"[\s_]+|(?<=[^\W_])[\u2010\u2011-](?=[^\W_])", phrase) if word]
    before = "" if UNSPACED.match(words[0]) else rf"(?<![^\W_])(?<![^\W_][{HIDDEN}])(?<![^\W_][{HIDDEN}][{HIDDEN}])"
    after = "" if UNSPACED.match(words[-1][-1]) or HANGUL.match(words[-1][-1]) else rf"(?![^\W_])(?!{marks()}|[{HIDDEN}]+[^\W_])"
    before, after = before + r"(?<![0-9][.,:/])" * words[0][0].isdecimal(), after + NO_MORE * words[-1][-1].isdecimal()
    return before + APART.join(f"[{HIDDEN}]*".join(map(letter, word)) for word in words) + after


def compiled(phrases):
    return re.compile("|".join(map(pattern, phrases)), re.I)


# What goes

LINE = re.compile(r"([^\r\n]*)(\r\n|\r|\n|\Z)")
ITEM = re.compile(r"^([\s>]*)(?:[-*+]|\d+[.)])\s")
KEPT_HEAD = re.compile(r"# \d{4}-\d\d-\d\d chat")  # what brain keep writes over a chat
ENTRY_HEAD = re.compile(r"## \d\d:\d\d\b")  # and brain remember over an entry
SENTENCE_END = re.compile(r"[.!?…]+[\"'”’)\]*_]*(?=\s)|[。！？｡]+[」』”’）]*")
ABBREVIATION = re.compile(r"\b(?:mrs?|ms|dr|prof|st|jr|sr|vs|nr|e\.g|i\.e|ca|approx)\.$", re.I)
WRAPPED = 40  # characters from which a line can be wrapped prose


def blocks(lines, apart):
    """(first, last) of each run of lines without a blank one, a heading or one of those that stand apart."""
    out, start = [], None
    for place, text in enumerate([*lines, ""]):
        alone = not text.strip() or place in apart or heading(text) is not None
        if alone and start is not None:
            out.append((start, place - 1))
            start = None
        elif not alone and start is None:
            start = place
    return out


def sections(lines):
    """(line of the heading, level, last line of its section) of each heading, and (first, last) of each block of fenced code."""
    found, fence, code = [], None, []
    for place, text in enumerate(lines):
        mark = FENCE.match(text)
        if mark and fence is None:
            fence = mark[1]
            code.append([place, len(lines) - 1])
        elif mark and mark[1].startswith(fence) and not mark[2].strip():
            fence, code[-1][1] = None, place
        elif fence is None and (title := heading(text)):
            found.append((place, len(title[0])))
    return [(place, level, next((other - 1 for other, deeper in found[number + 1:] if deeper <= level), len(lines) - 1))
            for number, (place, level) in enumerate(found)], code


def indent(line):
    return len(line) - len(line.lstrip(" \t>"))


class Page:
    """One note as text, and the ranges of it that are to go."""

    def __init__(self, text):
        self.text = text
        self.code = []  # (first, last) line of each block of fenced code
        self.places = [(found.start(), found.end(1), found.end()) for found in LINE.finditer(text) if found.end() > found.start()]
        self.starts = [start for start, *_ in self.places]
        self.lines = [text[start:end] for start, end, _ in self.places]
        self.gone = set()  # whole lines
        self.cuts = []  # ranges inside lines
        self.pieces = []  # ranges as they are shown

    def line(self, place):
        return max(bisect_right(self.starts, place) - 1, 0)

    def drop(self, first, last):
        """Take whole lines."""
        fresh = [place for place in range(first, last + 1) if place not in self.gone]
        self.gone.update(fresh)
        while fresh:  # each run of them is one piece
            size = next((count for count in range(1, len(fresh)) if fresh[count] != fresh[0] + count), len(fresh))
            run, fresh = fresh[:size], fresh[size:]
            if any(self.lines[place].strip() for place in run):
                self.pieces.append((self.places[run[0]][0], self.places[run[-1]][1]))

    def cut(self, start, end):
        self.cuts.append((start, end))
        self.pieces.append((start, end))

    def units(self, first, last):
        """The list items, table rows and sentences of a run of lines: (first line, last line, None) or (first, last, its sentences)."""
        place, lines = first, self.lines
        while place <= last:
            item, end = ITEM.match(lines[place]), place
            if item:
                while end < last and not ITEM.match(lines[end + 1]) and indent(lines[end + 1]) > len(item[1]):
                    end += 1
                yield place, end, None
            elif lines[place].lstrip(" \t>").startswith("|"):
                yield place, end, None
            else:
                while end < last and not ITEM.match(lines[end + 1]) and not lines[end + 1].lstrip(" \t>").startswith("|"):
                    end += 1
                yield place, end, self.sentences(place, end)
            place = end + 1

    def sentences(self, first, last):
        """The ranges of the sentences of a paragraph, without the space between them."""
        ends = set()
        for found in SENTENCE_END.finditer(self.text, self.places[first][0], self.places[last][2]):
            if not ABBREVIATION.search(self.text, max(found.end() - 12, self.places[first][0]), found.end()):
                ends.add(found.end())
        width = max(len(self.lines[place]) for place in range(first, last + 1))
        for place in range(first, last):  # a line that was ended on purpose ends a sentence too, a wrapped one does not
            this, following = self.lines[place], self.lines[place + 1].lstrip(" \t>")
            word = len(following.split(None, 1)[0]) if following.split() else 0
            fits = width < WRAPPED or len(this.rstrip()) + 1 + word <= width
            underline = re.fullmatch(r"(?:=+|-+)\s*", following)  # it makes the line above a heading
            if this.endswith(("  ", "\\")) or fits and not following[:1].islower() and not underline:
                ends.add(self.places[place][1])
        out, start, stop = [], self.places[first][0], self.places[last][1]
        for end in sorted({*(end for end in ends if end < stop), stop}):
            begin = start + len(re.match(r"[\s>]*", self.text[start:end])[0])
            finish = begin + len(self.text[begin:end].rstrip())
            if finish > begin:
                out.append((begin, finish))
            start = end
        return out

    def take(self, first, last, spans):
        """Take each item, row or sentence of a run of lines that one of the spans touches."""
        for begin, end, sentences in self.units(first, last):
            if all(place in self.gone for place in range(begin, end + 1)):
                continue
            touched = lambda start, stop: any(start < to and at < stop for at, to in spans)  # noqa: E731
            if sentences is None:
                if touched(self.places[begin][0], self.places[end][1]):
                    self.drop(begin, end)
                continue
            hit = [touched(*sentence) for sentence in sentences]
            if all(hit) and hit:
                self.drop(begin, end)
                continue
            number = 0
            while number < len(hit):
                if not hit[number]:
                    number += 1
                    continue
                stop = next((other for other in range(number, len(hit)) if not hit[other]), len(hit))
                self.cut(sentences[number - 1][1], sentences[stop - 1][1]) if number else self.cut(sentences[0][0], sentences[stop][0])
                number = stop

    def ranges(self):
        """All ranges in order, with one blank line where lines went, not two."""
        gone, hole, before = set(self.gone), False, ""
        inside = {place for first, last in self.code for place in range(first, last + 1)}
        for place, text in enumerate(self.lines):
            if place in self.gone:
                hole = True
            elif hole and not text.strip() and not before.strip() and place not in inside:
                gone.add(place)
            else:
                before, hole = text, hole and not text.strip()
        out = []
        for start, end in sorted([*((self.places[place][0], self.places[place][2]) for place in gone), *self.cuts]):
            if out and start <= out[-1][1]:
                out[-1][1] = max(out[-1][1], end)
            else:
                out.append([start, end])
        shown = bytearray(len(self.text))
        for start, end in self.pieces:
            shown[start:end] = b"\1" * (end - start)
        if any(self.text[place].strip() and not shown[place] for start, end in out for place in range(start, end)):
            raise BrainError("internal error: a range would remove more than it shows; nothing was changed")
        return [tuple(span) for span in out]


def strike(text, relative, inbox, match):
    """The page with what is to go marked in it."""
    page = Page(text)
    lines = page.lines
    chat, entries = relative.startswith(f"{CHATS}/"), relative.startswith(f"{inbox}/")
    front = next((place for place, line in enumerate(lines[1:], 1) if line.rstrip() in ("---", "...")), 0) if lines and lines[0].rstrip() == "---" else 0
    heads, page.code = sections(lines)
    spans = [found.span() for found in match.finditer(text)]
    hits = {place for start, end in spans for place in range(page.line(start), page.line(end - 1) + 1)}

    for place in sorted(hits & set(range(1, front))):  # a line of the front matter, with what is indented under it
        last = place
        while last + 1 < front and indent(lines[last + 1]) > indent(lines[place]):
            last += 1
        page.drop(place, last)
    if front and page.gone and all(place in page.gone or not lines[place].strip() for place in range(1, front)):
        page.drop(0, front)

    def entry(place):
        """The lines of the entry of brain remember that a line is in."""
        return next(((first, last) for first, _, last in heads if ENTRY_HEAD.match(lines[first]) and first <= place <= last), None) if entries else None

    for place, _, last in heads:
        if place in hits and not (front and place <= front) and not (chat and KEPT_HEAD.fullmatch(lines[place])):
            page.drop(*((place, place) if chat else entry(place) or (place, last)))  # a heading that holds it is about it
    fenced = {place for first, last in page.code for place in range(first, last + 1)}
    if not chat:
        for place in sorted(fenced & hits):
            if around := entry(place):
                page.drop(*around)
            elif not FENCE.match(lines[place]):
                page.drop(place, place)
    runs = [(max(first, front + 1) if front else first, last) for first, last in blocks(lines, () if chat else fenced) if not front or last > front]
    for number, (first, last) in enumerate(runs):
        if not any(place in hits for place in range(first, last + 1)):
            continue
        if chat:
            page.drop(first, last)
            if lines[first].startswith("user:"):
                for begin, end in runs[number + 1:]:
                    if not lines[begin].startswith("assistant:"):
                        break
                    page.drop(begin, end)
        elif around := entry(first):
            page.drop(*around)
        else:
            page.take(first, last, spans)
    page.pieces.sort()
    return page


@dataclass
class Change:
    relative: str
    identity: list
    before: bytes
    after: bytes | None  # None: the file goes
    places: list  # (line, text) of each piece
    ranges: list  # (start, end) in bytes


def walk_error(error):
    raise BrainError(f"cannot read all of the notes folder, so nothing was changed: {error}") from error


def tree(settings):
    """os.walk over the notes folder, without what macOS keeps at the top of a drive: the user may not read most of it."""
    for folder, folders, names in os.walk(settings.corpus, onerror=walk_error):
        if folder == str(settings.corpus):
            folders[:] = [name for name in folders if name not in store.DRIVE_FOLDERS]
        yield folder, folders, names


def walk(settings):
    """(path, whether it is a link) of everything in the notes folder. Links are not followed."""
    for folder, folders, names in tree(settings):
        links = [name for name in folders if os.path.islink(os.path.join(folder, name))]
        folders[:] = sorted(name for name in folders if name not in links)
        for name in sorted([*names, *links]):
            path = Path(folder) / name
            yield path, path.is_symlink()


def markdown(settings):
    """relative path -> path of every Markdown file, also of those that the index leaves out."""
    return {path.relative_to(settings.corpus).as_posix(): path for path, link in walk(settings)
            if not link and path.suffix.lower() in notefiles.NOTE_SUFFIXES and not path.name.startswith(store.SIDE_FILE) and ".git" not in path.relative_to(settings.corpus).parts[:-1] and path.is_file()}


def read(settings, relative):
    """The bytes of a note and its identity, both of one moment."""
    *folders, name = relative.split("/")
    try:
        fd = notefiles.open_beside(settings, folders, name, os.O_RDONLY)
    except PermissionError as error:
        raise BrainError(f"cannot read {relative}, so nothing was changed: {error.strerror}") from None
    with os.fdopen(fd, "rb") as file:
        info, data = os.fstat(fd), file.read()
        if notefiles.identity(info) != notefiles.identity(os.fstat(fd)):
            raise BrainError(f"{relative} is being changed, so nothing was removed; run it again")
    return data, info


def text_of(data):
    """The text of a note without a byte order mark, and the mark. Bytes that are no UTF-8 come back unchanged when it is encoded again."""
    mark = b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b""
    return data.removeprefix(mark).decode("utf-8", "surrogateescape"), mark


def readable(text):
    """The text as it can be printed: bytes that are no UTF-8, in a note or a file name, as question marks."""
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace") if not text.isascii() else text


def size(text):
    return len(text.encode("utf-8", "surrogateescape"))


def plan(settings, words):
    """A Change for each note that holds something of it."""
    match, inbox, out = compiled(words), notefiles.on_disk(settings.corpus, settings.inbox), []
    for relative in markdown(settings):
        data, info = read(settings, relative)
        text, mark = text_of(data)
        if not match.search(text) or not (page := strike(text, relative, inbox, match)).pieces:
            continue
        if info.st_nlink != 1:
            raise BrainError(f"{relative} has a second name somewhere (hard links are not allowed), so nothing was changed")
        kept, ranges, at, count = [], [], 0, len(mark)
        for start, end in page.ranges():
            kept.append(text[at:start])
            count += size(kept[-1])
            ranges.append((count, count := count + size(text[start:end])))
            at = end
        rest = "".join([*kept, text[at:]])
        places = [(page.line(start + len(text[start:end]) - len(text[start:end].lstrip())) + 1, readable(text[start:end].strip())) for start, end in page.pieces]
        empty = not any(line.strip() and not (relative.startswith(f"{CHATS}/") and KEPT_HEAD.fullmatch(line)) for line in rest.splitlines())
        out.append(Change(relative, notefiles.identity(info), data, None if empty else mark + rest.encode("utf-8", "surrogateescape"), places,
                          [(0, len(data))] if empty else ranges))
    return out


# The folder of copies

def own_folder(settings):
    """The folder for the copies of this notes folder, the lock and the previews."""
    name = re.sub(r"[^\w-]", "_", settings.corpus.name)[:40] or "notes"
    folder = resolve(data_dir()) / COPIES / f"{name}-{hashlib.sha256(os.fsencode(settings.corpus)).hexdigest()[:8]}"
    if folder.is_symlink() or folder.parent.is_symlink():
        raise BrainError(f"{folder} is a link; brain does not put copies of notes behind a link")
    if folder.is_relative_to(settings.corpus):
        raise BrainError(f"the copies would land inside the notes folder, in {folder}; set XDG_DATA_HOME to another place")
    return folder


def kept_copies(settings):
    """The runs whose copies are still there."""
    folder = own_folder(settings)
    return sorted(path for path in folder.iterdir() if RUN.fullmatch(path.name) and path.is_dir() and not path.is_symlink()) if folder.is_dir() else []


def copy_aside(settings, changes):
    """Copy each file that is about to change, as it is, and give the folder back."""
    folder = own_folder(settings) / f"{datetime.now():%Y-%m-%d_%H-%M-%S}-{secrets.token_hex(4)}"
    folder.mkdir(mode=0o700)
    for change in changes:
        path = folder / change.relative
        for parent in reversed(path.relative_to(folder).parents):
            (folder / parent).mkdir(mode=0o700, exist_ok=True)
        if os.path.lexists(path):  # A.md and a.md of a drive that keeps them apart, on a disk that does not
            path = path.with_name(f"{secrets.token_hex(3)}-{path.name}")
        write_whole(path, change.before)
        sync_folder(path.parent)
    sync_folder(folder.parent)
    return folder


@contextmanager
def locked(settings):
    """One forget at a time for a notes folder."""
    folder = own_folder(settings)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for part in (folder, folder.parent):
        part.chmod(0o700)
    fd = os.open(folder / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def previews(settings):
    """The file with what was last shown for each request, and its content. Both are fingerprints, so that no forgotten word stands there."""
    path = own_folder(settings) / "previews.json"
    try:
        shown = json.loads(path.read_bytes())
        if isinstance(shown["salt"], str):
            return path, shown
    except FileNotFoundError:
        return path, {"salt": secrets.token_hex(16)}
    except (ValueError, KeyError, TypeError):
        pass
    raise BrainError(f"{path} is damaged; delete it and look again")


# Doing it

def sync_folder(folder):
    """Make sure that a new name is on the disk before the old one goes."""
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    except OSError:  # some network folders cannot do it
        pass
    finally:
        os.close(fd)


@contextmanager
def opened(settings, change):
    """The note, open and locked, if it is still the one that the plan was made from."""
    *folders, name = change.relative.split("/")
    fd = notefiles.open_beside(settings, folders, name, os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # brain remember appends under the same lock
        try:
            info = notefiles.verify(settings, fd, change.relative)
        except notefiles.NoteChanged:
            info = None
        if info is None or notefiles.identity(info) != change.identity:
            raise BrainError(f"{change.relative} changed in the meantime")
        if not os.access((settings.corpus / change.relative).parent, os.W_OK | os.X_OK):
            raise BrainError(f"cannot write in the folder of {change.relative}")
        yield fd, info
    finally:
        os.close(fd)


def copy_marks(old, new, what):
    """Copy what macOS keeps beside the bytes of a file: 1 its access rules, 4 its attributes, such as Finder tags. A drive may have neither."""
    if sys.platform == "darwin":
        import ctypes

        ctypes.CDLL(None).fcopyfile(old, new, None, ctypes.c_uint32(what))


def keep_marks(old, new, info, match):
    """Give a new file the attributes and the day of creation of the old one, but no attribute that holds what is to go."""
    if sys.platform != "darwin":
        return
    import ctypes

    copy_marks(old, new, 4)
    system, length, number = ctypes.CDLL(None), ctypes.c_size_t, ctypes.c_uint32
    system.flistxattr.restype = system.fgetxattr.restype = ctypes.c_ssize_t
    names = ctypes.create_string_buffer(max(system.flistxattr(new, None, length(0), 0), 0) + 1)
    system.flistxattr(new, names, length(len(names)), 0)
    for name in filter(None, names.raw.split(b"\0")):
        value = ctypes.create_string_buffer(max(system.fgetxattr(new, name, None, length(0), number(0), 0), 0) + 1)
        system.fgetxattr(new, name, value, length(len(value)), number(0), 0)
        if within(name, match) or within(value.raw, match):
            system.fremovexattr(new, name, 0)
    try:
        born = int(info.st_birthtime * 1e9)
        os.utime(new, ns=(born, born))  # a file is never younger than its last change, so this also sets the day it was made
        os.utime(new)
    except OSError:
        pass


def rewrite(settings, change, match):
    """Put the new file in the place of a note in one step, or delete it."""
    path = settings.corpus / change.relative
    with opened(settings, change) as (old, info):
        if change.after is None:
            path.unlink()
        else:
            # The access rules come last: one against deleting would also hold for the new file before it has its place.
            write_whole(path, change.after, info, lambda new, placed: copy_marks(old, new, 1) if placed else keep_marks(old, new, info, match))
        sync_folder(path.parent)


def purge(settings):
    """Leave nothing of deleted passages in the index: not in the words of the full-text index, a freed page or a copy."""
    with store.database(settings, write=True) as db:
        store.discard_unredacted_snapshot(db, settings.database)
        db.execute("INSERT INTO search_text(search_text) VALUES ('rebuild')")
        db.execute("INSERT INTO search_text(search_text, rank) VALUES ('integrity-check', 1)")
    store.compact(settings)


# The search afterwards

def within(data, match):
    """Whether bytes hold the pattern as UTF-8, Latin-1 or UTF-16."""
    ways = [data.decode("utf-8", "replace"), *(data[skip:].decode(code, "replace") for code in ("utf-16-le", "utf-16-be") for skip in (0, 1))]
    if not data.isascii():
        ways.append(data.decode("cp1252", "replace"))
    return any(map(match.search, ways))


def holds(path, match):
    """Whether a file holds the pattern, read in overlapping parts."""
    before = b""
    with open(path, "rb") as file:
        while part := file.read(BLOCK):
            data = before + part
            if within(data, match):
                return True
            before = part[-4096:]
    return False


def search(settings, match):
    """Where it still stands, and how many files were read. An empty list: nowhere that Brain can read."""
    found, count = [], 0
    index = settings.database
    index_files = {index.with_name(index.name + more) for more in ("", "-wal", "-shm", "-journal")}
    for path, link in walk(settings):
        shown = path.relative_to(settings.corpus).as_posix()
        if path in index_files or any(folder.parent == index.parent and folder.name.startswith(".brain-fast-") for folder in path.parents):
            continue  # looked at below
        if match.search(shown):
            found.append(f"{shown} (in its name)")
        elif not link and path.is_file():
            count += 1
            if path.stat().st_size > LARGEST:
                found.append(f"{shown} (too large to search)")
            elif holds(path, match):
                found.append(shown)
    for folder, _, _ in tree(settings):
        if not os.listdir(folder) and match.search(shown := Path(folder).relative_to(settings.corpus).as_posix()):
            found.append(f"{shown} (in its name)")
    with closing(sqlite3.connect(f"{settings.database.as_uri()}?mode=ro", uri=True, timeout=store.BUSY_SECONDS)) as db:
        for table in ("chunks", "links"):  # the paths in the others are names, which the files have too
            if any(isinstance(value, str) and match.search(value) for row in db.execute(f"SELECT * FROM {table}") for value in row):
                found.append(f"index: table {table}")
    return sorted({readable(shown) for shown in found}), count


def beyond(settings, copies):
    """Copies that Brain cannot reach, as far as it can see them."""
    out = []
    if any((folder / ".git").exists() for folder in (settings.corpus, *settings.corpus.parents)):
        out.append("the notes folder is under git, and its history keeps earlier versions")
    links = [path.relative_to(settings.corpus).as_posix() for path, link in walk(settings) if link]
    if links:
        out.append(f"not searched: what {len(links)} link{'s' * (len(links) != 1)} in the notes folder point{'s' * (len(links) == 1)} to, such as {redact_path(readable(links[0]))}")
    if closed := sorted(name for name in store.DRIVE_FOLDERS if os.path.isdir(settings.corpus / name)):
        out.append(f"not searched: {', '.join(closed)}, where macOS keeps the trash and its own data of this drive; empty the trash yourself")
    if earlier := [run for run in kept_copies(settings) if run != copies]:
        out.append(f"copies from {len(earlier)} earlier run{'s' * (len(earlier) != 1)} of brain forget are in {own_folder(settings)}; the thing may stand there too")
    out.append("not searched: backups, synced copies, compressed files such as .zip, .docx and most PDFs, and the chats that the assistant's own program keeps, such as ~/.claude/projects")
    return out


def forget(settings, words, apply=False):
    """Remove every place that holds one of the words. Without apply only say what would go."""
    words = [re.sub(r"^[\s\"'“”‘’]+|[\s\"'“”‘’.,;:!?]+$", "", word) for word in words]  # "Beatrix." means the name
    if not words:
        raise BrainError("say what to forget: a name, a number or a phrase")
    match = compiled(words)
    if settings.read_only:
        raise BrainError("forget is turned off because brain.read_only is true")
    with locked(settings):
        store.index(settings)  # an index that cannot be opened is a reason to change nothing
        changes = plan(settings, words)
        path, shown = previews(settings)

        def print_of(*parts):
            return hashlib.sha256(json.dumps([shown["salt"], *parts]).encode("utf-8", "surrogatepass")).hexdigest()

        asked = print_of("asked", *words)
        now = print_of("shown", *([change.relative, change.ranges, print_of(change.before.hex())] for change in changes))
        if not apply:
            write_whole(path, json.dumps({**shown, asked: now}).encode())
            return report(settings, changes)
        if shown.get(asked, now) != now:
            raise BrainError("the notes changed since you looked; nothing was removed. Run it without --yes and look again")
        copies = carry_out(settings, words, changes)
        if shown.pop(asked, None):
            write_whole(path, json.dumps(shown).encode())
        store.index(settings)
        purge(settings)
        left, count = search(settings, match)
    embed_later(settings)  # the notes that were rewritten have lost their vectors
    return {**report(settings, changes, copies), "done": True, "left": left, "searched": count}


def carry_out(settings, words, changes):
    """Copy the files, then change them. Anything that is not as it was in the plan stops it."""
    with state(settings) as remembered:
        for change in changes:
            try:
                with opened(settings, change):
                    pass
            except BrainError as error:
                raise BrainError(f"{error}; nothing was removed, run brain forget again") from None
        copies = copy_aside(settings, changes) if changes else None
        if remembered and changes:  # a chat that still goes on must not bring back what was found; what was not found leaves nothing behind
            remembered.forget([word for word in words if any(compiled([word]).search(text_of(change.before)[0]) for change in changes)])
            remembered.save()
        for done, change in enumerate(changes):
            try:
                rewrite(settings, change, compiled(words))
            except (BrainError, OSError) as error:
                store.index(settings)
                purge(settings)
                raise BrainError(f"stopped after {done} of {len(changes)} files: {error}. The files as they were are in {copies}. Run brain forget again") from None
            if remembered and change.relative.startswith(f"{CHATS}/"):
                remembered.cut(Path(change.relative).name, change.before, change.after)
                remembered.save()
    return copies


def report(settings, changes, copies=None):
    return {"done": False, "places": sum(len(change.places) for change in changes), "files": [redact_path(readable(change.relative)) for change in changes],
            "changes": [{"file": redact_path(readable(change.relative)), "deleted": change.after is None, "ranges": [list(span) for span in change.ranges],
                         "places": [{"line": line, "text": text} for line, text in change.places]} for change in changes],
            "removed": [text for change in changes for _, text in change.places], "left": [], "searched": 0,
            "copies": str(copies) if copies else None, "beyond": beyond(settings, copies)}


def display(payload, line, text):
    for change in payload["changes"]:
        print(f"{line(change['file'])}{' (nothing else is in it, so the file goes)' * change['deleted']}")
        for place in change["places"]:
            print(f"  line {place['line']}: " + text(place["text"]).replace("\n", "\n    "))
    where = f"{payload['places']} place{'s' * (payload['places'] != 1)} in {len(payload['files'])} file{'s' * (len(payload['files']) != 1)}"
    if not payload["done"]:
        print(f"Would remove {where}. Nothing is removed yet. If that is right, run it again with --yes.")
        return
    print(f"Removed {where}.")
    if payload["left"]:
        print("STILL FOUND in: " + ", ".join(map(line, payload["left"])) + ". Brain does not change these; do it yourself.")
        if any(Path(found).name == ".DS_Store" for found in payload["left"]):
            print("note: Finder keeps names in .DS_Store; delete that file, it makes a new one")
    else:
        print(f"Searched {payload['searched']} files of the notes folder and the index afterwards: nothing left there.")
    if payload["copies"]:
        print(f"The thing still stands in the copies of the files as they were: {line(payload['copies'])}\n"
              "Any program of yours can read them. Brain never deletes them: when you are sure, delete that folder yourself.")
    for more in payload["beyond"]:
        print(f"note: {line(more)}")
