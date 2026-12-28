"""brain keep: after a session its chat goes into the notes folder, without the assistant having to think of it.

A hook of Claude Code, or any other tool with a transcript, calls it. The chat becomes Markdown in brain-chats/, one file for
each session and day, and from there on it is a note like the others: searched, cited, readable, and deleted by deleting the file.
Secrets are left out before anything is written (confide.py). Nobody who never calls it has the folder, and then nothing
in Brain changes.
"""

import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import time
from contextlib import contextmanager, suppress
from datetime import date, datetime
from functools import lru_cache

from . import confide, notefiles, store
from .confide import plain_words
from .settings import CHATS, BrainError

STATE = ".state.json"  # in brain-chats/: how far each session was kept, and for a week the fingerprints of what was forgotten
LONGEST = 8000  # characters of one message; the rest of a pasted log is left out
PASSAGE = 700  # characters up to which the paragraphs of a message stay in one passage
MOST = 64 * 1024 * 1024  # bytes of a transcript
MOST_BEHIND = 40  # parts of LONGEST characters behind the cut of a message that are still read for secrets
REMEMBER_FORGETTING = 7 * 86400  # seconds in which a chat that is kept late cannot bring back what was forgotten
LABEL = re.compile(r"(?im)^(?:\*\*)?(user|human|assistant|ai|claude|chatgpt)(?:\*\*)?:(?:\*\*)?[ \t]*")
WHO = {"user": "user", "human": "user", "assistant": "assistant", "ai": "assistant", "claude": "assistant", "chatgpt": "assistant", "model": "assistant"}
INJECTED = re.compile(r"<(system-reminder|ide_\w+|local-command-\w+|command-\w+|bash-\w+|task-notification|user-memory-input)\b[^>]*>.*?</\1>", re.S)
# Scripts without spaces between words, where a name can stand in the middle of a run of letters
UNSPACED = re.compile("[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]")


# Numbers: in any groups, but always whole

SPACE = r"[^\S\r\n]"
BREAK = rf"{SPACE}*(?:\r\n|\r|\n)[ \t>]*"
DECIMAL = r"[1-9][0-9]*(?:(?:,[0-9]{3})*\.[0-9]+|(?:\.[0-9]{3})*,(?![0-9]{3}(?![0-9]))[0-9]+)(?![.,/_-]?[0-9])"  # 1234.56 or 1.234,56, not 123,456 or 0815.77.12
NO_MORE = r"(?!\.[0-9]|,[0-9]{1,3}(?![0-9]))"  # behind a number: no decimals and no thousands
DAY = r"(?:0[1-9]|1[0-2])-(?:[0-2][0-9]|3[01])(?![0-9])|(?:[0-2][0-9]|3[01])-(?:0[1-9]|1[0-2])(?![0-9])"  # 12-24
WORD = r"[0-9]+(?:[.,:/][0-9]+)+|[^\W_]+"  # 12.50 and 12:34 are one word each


def digits_of(phrase):
    """The digits of a phrase that is one number, such as 0815-77; "" for words, and for "12.50", "1/250" and "1234.56", which are meant as they stand."""
    digits = re.sub(r"[^0-9]", "", phrase)
    whole = re.fullmatch(r"\+?[0-9\s.,_/\\()\u2010\u2011\u2013-]+", phrase) and not re.fullmatch(DECIMAL, phrase)
    return digits if whole and (len(digits) > 5 or not re.search("[.,/]", phrase)) else ""


def number_pattern(digits, breaks=()):
    """A number in any groups. digits: a pattern for each digit. breaks: the places of digits before which a line may end.

    It is no part of a decimal or a sum, and with less than six digits no part of a date, a time, a fraction or a telephone number either.
    """
    solid, long = "".join(digits), len(digits) > 5
    between = rf"{SPACE}{{1,2}}|{SPACE}?[_\u2010\u2011\u2013-]{SPACE}?|\){SPACE}?-?" + r"|[.,/\\]" * long
    joined = digits[0] + "".join(rf"(?:{between}{rf'|{BREAK}' * (place in breaks)})?{digit}" for place, digit in enumerate(digits[1:], 1))
    if long:
        number = rf"(?:{solid}|(?!{DECIMAL}){joined})"
    else:
        number = rf"(?<![0-9][-/:])(?:{solid}|(?<![0-9] )(?!{DAY}){joined}(?! [0-9]))(?![-/:][0-9])" + r"(?<![0-9],...)" * (len(digits) == 3)
    return rf"(?<![^\W_])(?<![0-9]\.){number}(?![^\W_]){NO_MORE}"


# Transcripts

def spoken(content):
    """The words of a message: its text without tool calls, their results, thoughts and what a program put in."""
    if isinstance(content, list):
        content = "\n\n".join(part if isinstance(part, str) else part["text"] for part in content
                              if isinstance(part, str) or isinstance(part, dict) and isinstance(part.get("text"), str)
                              and part.get("type", "text") in ("text", "input_text", "output_text"))
    if not isinstance(content, str):
        return ""
    content = notefiles.CONTROL.sub("", INJECTED.sub("", content).replace("\r\n", "\n").replace("\r", "\n")).strip()
    content = re.sub(r"\n[ \t]*\n\s*\n", "\n\n", content)
    return content.encode("utf-8", "replace").decode()  # JSON can hold half a character, a file cannot


def day_of(stamp):
    """The local day of a time stamp in ISO form or in seconds, or None."""
    try:
        if isinstance(stamp, (int, float)) and not isinstance(stamp, bool):
            return datetime.fromtimestamp(stamp / 1000 if stamp > 1e11 else stamp).date().isoformat()
        if isinstance(stamp, str):
            if len(stamp) == 10:
                return date.fromisoformat(stamp).isoformat()
            return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone().date().isoformat()
    except (ValueError, OverflowError, OSError):
        pass
    return None


def message(item):
    """(who, words, day) of one entry of a transcript, or None for everything that is no message of the two."""
    if isinstance(item, list) and len(item) == 2 and all(isinstance(part, str) for part in item):
        item = {"role": item[0], "content": item[1]}
    if not isinstance(item, dict) or any(item.get(flag) for flag in ("isMeta", "isSidechain", "isCompactSummary", "isVisibleInTranscriptOnly")):
        return None
    if isinstance(item.get("message"), dict) and str(item.get("type", "user")) not in WHO:
        return None  # Claude Code also logs each request that it sends, with the user's words and its own additions in it
    inner = next((item[key] for key in ("message", "payload") if isinstance(item.get(key), dict)), item)
    who = WHO.get(str(inner.get("role") or inner.get("speaker") or item.get("type") or "").lower())
    words = spoken(inner.get("content", inner.get("text")))
    if who is None or not words or words.startswith("[Request interrupted"):
        return None
    return who, words, day_of(item.get("timestamp", inner.get("timestamp", inner.get("date"))))


def read(text):
    """The messages of a transcript and the name of its session, if it has one.

    Known are: Claude Code's own JSON lines; JSON lines or a JSON list of {"role", "content"}, also under "messages" or "turns",
    or of ["user", "words"]; and plain text in which each message begins with "user:" or "assistant:".
    """
    session, items, text = None, [], text.removeprefix("\ufeff")
    try:
        data = json.loads(text)
        items = data if isinstance(data, list) else next((data[key] for key in ("messages", "turns", "conversation") if isinstance(data.get(key), list)), [data]) if isinstance(data, dict) else []
        if isinstance(data, dict):
            session = data.get("session_id") or data.get("sessionId")
    except (ValueError, RecursionError):
        parts = LABEL.split(text)
        if len(parts) > 1 and not re.match(r'\s*(?:\{\s*"|\[\s*[\[{"\]])', text):
            items = [{"role": who, "content": words} for who, words in zip(parts[1::2], parts[2::2])]
        elif text.lstrip().startswith(("{", "[")):
            lines = [line for line in text.split("\n") if line.strip()]  # not splitlines(): JSON may hold other line ends inside a message
            for number, line in enumerate(lines):
                try:
                    items.append(json.loads(line))
                except (ValueError, RecursionError):
                    if not items or number < len(lines) - 1 or text.endswith(("\r", "\n")) or line.lstrip()[0] not in "{[":  # else the last line is still being written
                        raise BrainError(f"line {number + 1} of the transcript is broken, so nothing was kept; repair it and keep it again") from None
    session = session or next((item["sessionId"] for item in items if isinstance(item, dict) and isinstance(item.get("sessionId"), str)), None)
    return [found for found in map(message, items) if found], session if isinstance(session, str) else None


# What the state remembers

class State:
    """sessions: how many messages of each were kept, and a fingerprint of them. pages: a fingerprint of each file as brain wrote it, and the
    messages in it. pending: the same for files that are being written, in case the run is killed. forgotten: see forget()."""

    def __init__(self, folder, data):
        self.folder, self.data = folder, data
        for name, kind in (("salt", str), ("sessions", dict), ("pages", dict), ("pending", dict), ("forgotten", list)):
            if not isinstance(data.setdefault(name, secrets.token_hex(16) if kind is str else kind()), kind):
                raise ValueError
        if not all(isinstance(entry, dict) and isinstance(entry["print"], str) for part in ("sessions", "pages", "pending") for entry in data[part].values()):
            raise ValueError
        now = time.time()
        data["forgotten"] = [entry for entry in data["forgotten"] if entry["until"] > now]

    def digest(self, text):
        if isinstance(text, str):
            text = text.encode("utf-8", "surrogatepass")
        return hmac.new(self.data["salt"].encode(), text, hashlib.sha256).hexdigest()[:24]

    def forget(self, phrases):
        """Remember only fingerprints, so that a chat which is still going on does not bring the thing back when it is kept."""
        for phrase in phrases:
            words, entry = plain_words(phrase, WORD), {"until": int(time.time()) + REMEMBER_FORGETTING}
            if digits := digits_of(phrase):
                entry |= {"digits": len(digits), "solid": self.digest(digits)}
            else:
                entry |= {"words": len(words), "print": self.digest(" ".join(words))}
                if UNSPACED.search(solid := "".join(words)):
                    entry |= {"run": len(solid), "solid": self.digest(solid)}
            self.data["forgotten"].append(entry)

    def forgotten(self, text):
        entries, words = self.data["forgotten"], plain_words(text, WORD)

        def among(kind, name, pieces):
            """Whether one of the pieces is a forgotten one of the same length."""
            known = {(entry[kind], entry[name]) for entry in entries if kind in entry}
            return any((size, self.digest(piece)) in known for size in {size for size, _ in known} for piece in pieces(size))

        def numbers(size):  # as brain forget finds them
            return (re.sub("[^0-9]", "", found[1]) for found in re.finditer(f"(?=({number_pattern(['[0-9]'] * size)}))", text))

        solid = "".join(words)
        return among("words", "print", lambda size: (" ".join(words[at:at + size]) for at in range(len(words) - size + 1))) or among(
            "digits", "solid", numbers) or among("run", "solid", lambda size: (solid[at:at + size] for at in range(len(solid) - size + 1)))

    def version(self, file, data):
        """What brain knows about a file that is still as brain wrote it, else None: somebody edited or deleted it."""
        return next((part[file] for part in (self.data["pending"], self.data["pages"]) if file in part and part[file]["print"] == self.digest(data)), None)

    def cut(self, file, before, after):
        """After brain forget changed a file, keep only adds to it: written anew from the transcript, it would have the thing again."""
        if entry := self.version(file, before):
            self.data["pages"][file] = {**entry, "print": self.digest(after or b""), "cut": True}

    def save(self):
        """Replace the file in one step, so that a kill leaves the old one or the new one."""
        write_whole(self.folder / STATE, json.dumps(self.data, separators=(",", ":")).encode())


def write_whole(path, data, like=None, marks=None):
    """Replace a file in one step. The new one has a name of its own for each file, so a run after a kill takes away what the killed one left.

    like: what os.stat said of the old one. marks(fd, placed) is called before and after the new file takes its place.
    """
    part = path.with_name(f".brain-{hashlib.sha256(os.fsencode(path.name)).hexdigest()[:16]}.part")
    part.unlink(missing_ok=True)
    try:
        fd = os.open(part, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            if like:  # the rights and the group of the file that it takes the place of
                with suppress(OSError):
                    os.fchown(fd, -1, like.st_gid)
                os.fchmod(fd, stat.S_IMODE(like.st_mode))
            out.flush()
            if marks:
                marks(fd, False)
            os.fsync(fd)
            os.replace(part, path)
            if marks:
                marks(fd, True)
    finally:
        part.unlink(missing_ok=True)


def whole(settings, name):
    """The bytes of a file in brain-chats/, or nothing if there is none. A link is refused: it would bring in words from outside."""
    return notefiles.read_checked(settings, f"{CHATS}/{name}") if os.path.lexists(settings.corpus / CHATS / name) else b""


@contextmanager
def state(settings, create=False):
    """The state under a lock that all processes share. None if chats were never kept and create is off."""
    folder = settings.corpus / CHATS
    if create:
        if not settings.corpus.is_dir():
            raise BrainError(f"the notes folder {settings.corpus} does not exist; run brain init DIR first")
        folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink():
        raise BrainError(f"{CHATS} is a symlink; symlinks are not allowed inside the notes folder")
    if not folder.is_dir():
        yield None
        return
    lock = os.open(folder / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for part in folder.glob(f".brain-{'[0-9a-f]' * 16}.part"):  # of a run that was killed: nobody else writes here
            part.unlink()
        try:
            data = json.loads(whole(settings, STATE) or b"{}")
            if not isinstance(data, dict):
                raise ValueError
            remembered = State(folder, data)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise BrainError(f"{CHATS}/{STATE} is damaged; move it away and keep the session again") from None
        yield remembered
    finally:
        os.close(lock)


# From messages to a note

def cleaned(messages):
    """[(who, words), ...] as said but cut, the same without secrets and what was taken back, how many places were left out, and how many
    wishes to take something back were not clear. A message that goes as a whole is None."""
    turns, tails = [], {}
    for place, (who, words, _) in enumerate(messages):
        head = words if len(words) <= LONGEST else words[:LONGEST].rsplit(None, 1)[0]
        turns.append((who, head if head == words else head + " (cut)"))
        if who == "user" and head != words:  # what is behind the cut is not kept, but it can say that the rest is a secret
            rest = re.sub(r"\s{3,}", "\n\n", words[len(head):])
            tails[place] = confide.private(words), [rest[start:start + LONGEST] for start in range(0, min(len(rest), MOST_BEHIND * LONGEST), LONGEST)]
    return turns, *confide.clean(turns, tails)


def without_forgotten(text, remembered):
    """A message without the sentences that hold what brain forget removed in the last days."""
    if text is None or not remembered.data["forgotten"] or not remembered.forgotten(text):
        return text
    return "".join(part for part in confide.sentences(text) if not remembered.forgotten(part)).strip() or None


@lru_cache(maxsize=1)
def rules():
    """A fingerprint of the rules, since other rules make another text of the same messages."""
    out = hashlib.sha256()
    for module in (confide, sys.modules[confide.redact_text.__module__], sys.modules[__name__]):
        try:
            with open(module.__file__, "rb") as file:
                out.update(file.read())
        except (OSError, TypeError):
            pass
    return out.hexdigest()[:12]


def paragraphs(who, text):
    """A message as passages: each begins with the speaker, and no line of it can be taken for a heading, a fence or a decision."""
    blocks = []
    for block in re.split(r"\n\s*\n", text):
        block = block.strip("\n")
        if not block.strip():
            continue
        if blocks and len(blocks[-1]) + len(block) < PASSAGE and blocks[-1].count("\n") + block.count("\n") < 10:
            blocks[-1] += "\n" + block
        else:
            blocks.append(block)
    return [f"{who}: " + "\n> ".join(line.rstrip() for line in block.split("\n") if line.strip()).lstrip() for block in blocks]


def keep(settings, text, session=None, day=None):
    """Put the new messages of a transcript into brain-chats/ and index them. Keeping the same transcript again changes nothing.

    When a session goes on, its files are written anew, so what the new messages take back or show to be a secret goes from the part that was
    kept before. A file that somebody edited, or that brain forget changed, only gets the new messages at its end.
    """
    if settings.read_only:
        raise BrainError("keep is turned off because brain.read_only is true")
    if settings.parse.excluded(f"{CHATS}/x.md", settings.corpus):
        raise BrainError(f"the folder {CHATS} is excluded by [parse] exclude")
    if day is not None and (len(day) != 10 or day_of(day) is None):
        raise BrainError("--date must be a day like 2027-01-04")
    messages, named = read(text)
    session = session or named
    turns, clean, left_out, unclear = cleaned(messages)
    days, last = [], day or next((when for *_, when in messages if when), None) or date.today().isoformat()
    for *_, when in messages:
        last = day or when or last
        days.append(last)
    with state(settings, create=True) as remembered:
        final = [without_forgotten(words, remembered) for words in clean]
        # Without a name the chat itself is the name, as far as it is kept: nothing in the state may come from a secret.
        name = remembered.digest(session if session else "\n".join(f"{when} {words}" for when, words in zip(days, final)))[:12]
        known, pages, pending = remembered.data["sessions"].get(name, {"count": 0, "rules": rules()}), remembered.data["pages"], remembered.data["pending"]
        done = known["count"]
        if done > len(turns):
            raise BrainError(f"this session was kept with {done} messages and the transcript now has {len(turns)}; "
                             "give another --session for another chat")

        def print_of(words):
            return remembered.digest(json.dumps([[who, text] for (who, _), text in zip(turns, words)]))

        _, earlier, _, unclear_before = cleaned(messages[:done])
        if done and known["rules"] == rules() and known["print"] != print_of(earlier):
            raise BrainError("the first messages of this session are not the ones that were kept under this name; give another --session for another chat")

        ending = f"-{name[:8]}.md"
        old, places, own = {}, {}, set()
        for file in {path.name for path in remembered.folder.glob(f"*{ending}")} | {file for file in (*pages, *pending) if file.endswith(ending)}:
            old[file] = whole(settings, file)
            entry = remembered.version(file, old[file])
            if entry and not entry.get("cut") and known["rules"] == rules():
                own.add(file)
            places[file] = list((entry or pages.get(file, {"places": []}))["places"])
        there, new = {place for some in places.values() for place in some}, {}
        for place in range(done, len(turns)):
            if final[place] and place not in there:
                new.setdefault(f"{days[place]}{ending}", []).append(place)
        written = {}
        for file in {*new, *own}:
            anew = file in own or not old.get(file)
            page = "" if anew else old[file].decode("utf-8", "surrogateescape")
            added = [*(places.get(file, []) if file in own else []), *new.get(file, [])]
            blocks = "".join(f"\n{block}\n" for place in added if final[place] for block in paragraphs(turns[place][0], final[place]))
            page = (f"# {file[:10]} chat\n" + blocks if blocks else "") if anew else page + "\n" * (not page.endswith("\n")) + blocks
            if (data := page.encode("utf-8", "surrogateescape")) != old.get(file, b""):
                written[file] = data
                # What was left out because it is forgotten must not come back when the forgetting is over.
                cut = file in places and file not in own or any(final[place] != clean[place] for place in added)
                pending[file] = {"print": remembered.digest(data), "places": [*places.get(file, []), *new.get(file, [])], "cut": cut}
        if written:
            remembered.save()  # known before it is written, so that a run after a kill neither doubles nor loses a message
        for file, data in written.items():
            if whole(settings, file) != old.get(file, b""):
                raise BrainError(f"{CHATS}/{file} changed while the chat was kept; keep it again")
            if data:
                write_whole(remembered.folder / file, data)
            else:
                (remembered.folder / file).unlink()
        for file in {*old, *written}:
            entry = pending.pop(file, None)
            if entry and (file in written or entry["print"] == remembered.digest(old[file])):
                pages[file] = entry
        remembered.data["sessions"][name] = {"count": len(turns), "rules": rules(), "print": print_of(clean)}
        remembered.save()
    taken_back = standing = 0
    for place, was in enumerate(earlier):
        if was and was != clean[place]:
            taken_back += any(place in places[file] for file in own)
            lines = [line for line in map(str.strip, was.split("\n")) if plain_words(line) and line not in (clean[place] or "")]
            standing += any(line in old[file].decode("utf-8", "replace") for line in lines for file in old if file not in own)
    counts = store.index(settings)
    if any(not data.startswith(old.get(file, b"")) for file, data in written.items()):
        from .forget import purge

        purge(settings)
    return {"files": sorted(f"{CHATS}/{file}" for file, data in written.items() if data), "messages": len(turns) - done, "kept": sum(1 for words in final[done:] if words),
            "left_out": left_out, "taken_back": taken_back, "still_there": standing, "unclear": max(unclear - unclear_before, 0), "index": counts}


# How it is called

def embed_later(settings):
    """Compute the vectors of the new passages in a process of their own, where vectors are in use, so that nobody waits."""
    import subprocess

    from . import hybrid

    with store.database(settings) as db:
        status = hybrid.embedding_status(db)
    if status["embedded"] and status["pending"] and hybrid.installed():
        command = [sys.executable, "-m", "brain_cli", "--corpus", str(settings.corpus), "--db", str(settings.database)]
        command += ["--config", settings.files[0]] if settings.files[0] else []
        subprocess.Popen([*command, "embed"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return True
    return False


def load(source):
    if source == "-":
        data = sys.stdin.buffer.read(MOST + 1)
    else:
        with open(source, "rb") as file:
            data = file.read(MOST + 1)
    if len(data) > MOST:
        raise BrainError(f"the transcript is larger than {MOST // 1024 ** 2} MB")
    return data.decode("utf-8", "replace")


def origin(settings, key):
    """Where a setting comes from: flag, env, project, user or default. None for settings that were made in a program."""
    return next((entry["source"] for entry in settings.report if entry["key"] == key), None)


def command(settings, args):
    if args.setup:
        if settings.read_only:
            raise BrainError("keep is turned off because brain.read_only is true")
        chosen = bool(getattr(args, "config", None) or os.getenv("BRAIN_CONFIG"))  # else a config file was only found in this folder
        if settings.files[0] and not chosen and "project" in (origin(settings, "brain.corpus"), origin(settings, "brain.database")):
            raise BrainError(f"{settings.files[0]} of this project would send every chat into {settings.corpus}; run it in another folder, or say which notes folder you mean with --corpus and --db")
        if origin(settings, "brain.corpus") == "default":
            raise BrainError("no notes folder is configured; run brain init DIR first, or name one with --corpus")
        with state(settings, create=True):  # from here on the server says which statement counts
            pass
        return {"hook": hook(settings, chosen), "file": "~/.claude/settings.json", "on": settings.keeps_chats}
    if args.hook:
        try:
            told = json.loads(load("-"))
            source, session = told["transcript_path"], told["session_id"]
            if not all(isinstance(value, str) and value and "\0" not in value for value in (source, session)):
                raise ValueError
        except (ValueError, KeyError, TypeError, RecursionError):
            raise BrainError("--hook reads what Claude Code gives to a SessionEnd hook on its input") from None
        if origin(settings, "brain.corpus") == "default":
            raise BrainError("no notes folder is configured, so the chat was not kept; run brain init DIR, then brain keep --setup")
        source = os.path.expanduser(source)
        if not os.path.isfile(source):  # a session that ended before its first message has no transcript
            return {"files": [], "messages": 0, "kept": 0, "left_out": 0, "taken_back": 0, "still_there": 0, "unclear": 0, "folder": str(settings.corpus), "index": None, "embedding": False}
    else:
        if not args.transcript:
            raise BrainError("name a transcript, or - to read it from the input; brain keep --setup shows how to switch it on for Claude Code")
        source, session = args.transcript, args.session
    text = load(source)
    if text.strip() and not (args.hook and text.lstrip("\ufeff \t\r\n").startswith(("{", "["))) and not read(text)[0]:
        raise BrainError("no messages found; a transcript is Claude Code's JSON lines, a JSON list of role and content, or text with user: and assistant: before each message")
    payload = keep(settings, text, session, args.date)
    return {**payload, "folder": str(settings.corpus), "embedding": embed_later(settings)}


def hook(settings, chosen=False):
    """What to put into Claude Code's settings. Brain never edits another program's settings itself."""
    import shlex
    import shutil

    from .agents import server_command

    server = server_command(settings)
    if server[0] == "uvx":  # an app that was started from the Dock does not know where uvx is
        server[0] = shutil.which("uvx") or "uvx"
    # The hook runs in whatever project the session was in, so it names its places itself.
    words = [*server[:server.index("mcp")], "keep", "--hook", "--corpus", str(settings.corpus), "--db", str(settings.database)]
    if chosen:
        words += ["--config", settings.files[0]]
    return {"hooks": {"SessionEnd": [{"hooks": [{"type": "command", "command": shlex.join(words), "timeout": 60}]}]}}


def display(payload, line):
    if "hook" in payload:
        print("To keep every Claude Code session, add this to ~/.claude/settings.json yourself:")
        print(json.dumps(payload["hook"], indent=2))
        print("Any other tool: brain keep TRANSCRIPT --session NAME (or - for the input).")
        print(f"Chats go into {CHATS}/ in the notes folder. To switch it off, take the hook out; delete the folder to delete the chats.")
        return
    print(f"kept: {payload['kept']} of {payload['messages']} new messages{', ' + ', '.join(map(line, payload['files'])) if payload['files'] else ''} in {line(payload['folder'])}")
    if payload["left_out"]:
        print(f"left out: {payload['left_out']} places that looked like secrets")
    if payload["taken_back"]:
        print(f"taken back: {payload['taken_back']} messages that were kept before are gone or shorter now")
    if payload["unclear"]:
        print(f"NOT TAKEN BACK: {payload['unclear']} requests to forget something did not clearly mean the message before them, so more of it is kept; use brain forget")
    if payload["still_there"]:
        print(f"STILL THERE: {payload['still_there']} messages that this chat took back stand in a chat note that was edited, or kept by another version of brain; use brain forget")
