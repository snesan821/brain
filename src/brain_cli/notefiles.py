"""Safe reads for read_note and append-only writes for remember.

Both walk from the notes folder one component at a time without following symlinks, then
check the opened file itself: a regular file with exactly one link whose live path is the
expected path inside the notes folder. The text returned or written goes through that handle.
"""

import errno
import fcntl
import os
import re
import stat
import sys
import threading
import time
from datetime import datetime

from . import store
from .markdown import FENCE
from .redact import REDACTED, key_shaped, redact_lines, redact_path, redact_text
from .settings import BrainError, composed

MAX_FILE_ARGUMENT = 1024
MAX_NOTE_BYTES = 16 * 1024 * 1024
MAX_RETURNED_CHARS = 100_000
MAX_REMEMBER_CHARS = 8000
MAX_TITLE_CHARS = 200
MAX_TAGS = 20
CITE = re.compile(r"(.+?):([0-9]{1,9})(?:-([0-9]{1,9}))?")
TAG = re.compile(r"[^\W][\w/-]{0,49}")
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f‪-‮⁦-⁩]")
NOTE_SUFFIXES = (".md", ".markdown")
_REMEMBER = threading.Lock()


def note_path(value):
    """Check a corpus-relative note path given by an agent and return it unchanged."""
    if not value or len(value) > MAX_FILE_ARGUMENT or "\0" in value or "\\" in value:
        raise BrainError("file must be a note path relative to the notes folder, like notes/2026-01-02.md")
    if value.startswith(("/", "~")) or "://" in value:
        raise BrainError("file must be relative to the notes folder, not an absolute path")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise BrainError("file must not contain empty, . or .. parts")
    if not value.lower().endswith(NOTE_SUFFIXES) and f"{REDACTED[:-1]}-" not in value:  # a replaced key can hide the ending
        raise BrainError("file must be a Markdown note ending in .md or .markdown")
    return value


def split_cite(value):
    """Accept "file", "file:LINE" or "file:LINE-END" and return (file, line, end)."""
    if isinstance(value, str) and not value.lower().endswith(NOTE_SUFFIXES):
        match = CITE.fullmatch(value)
        if match:
            end = int(match[3]) if match[3] else None
            return note_path(match[1]), int(match[2]), end
    return note_path(value if isinstance(value, str) else ""), None, None


def live_path(fd):
    """The path the system reports for an open file, or None when it cannot say."""
    if sys.platform.startswith("linux"):
        try:
            return os.readlink(f"/proc/self/fd/{fd}")
        except OSError:
            return None
    getpath = getattr(fcntl, "F_GETPATH", None)
    if getpath is not None:
        try:
            return os.fsdecode(fcntl.fcntl(fd, getpath, bytes(1024)).rstrip(b"\0"))
        except OSError:
            return None
    return None


def on_disk(corpus, relative):
    """A folder of the notes as the disk spells it. On macOS "inbox" also opens Inbox, and an accented name opens in both of its forms."""
    folder, parts = corpus, []
    for part in relative.split("/"):
        if os.path.lexists(folder / part):
            try:
                names = os.listdir(folder)
            except PermissionError:  # it may be entered but not listed
                names = [part]
            if part not in names:
                part = next((name for name in names if composed(name).casefold() == composed(part).casefold()), part)
        parts.append(part)
        folder /= part
    return "/".join(parts)


def is_symlink(folder, name):
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except OSError:
        return False


def open_beside(settings, folders, name, flags, mode=0o644, create_folders=False):
    """Open name inside the given folders under the notes folder, never following a symlink."""
    directory = store.directory_flags()
    with store.open_root(settings.corpus, directory) as root:
        current, owned = root, []
        try:
            for part in folders:
                if create_folders:
                    try:
                        os.mkdir(part, dir_fd=current)
                    except FileExistsError:
                        pass
                try:
                    current = os.open(part, directory, dir_fd=current)
                except OSError as error:
                    if error.errno in (errno.ELOOP, errno.ENOTDIR) and is_symlink(current, part):
                        raise BrainError(f"the folder {part} is a symlink; symlinks are not allowed "
                                         "inside the notes path") from None
                    if error.errno == errno.ENOTDIR:
                        raise BrainError(f"{part} in the path is a file, not a folder") from None
                    raise
                owned.append(current)
            return os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY | os.O_CLOEXEC,
                           mode, dir_fd=current)
        except OSError as error:
            if error.errno == errno.ELOOP:
                raise BrainError("symlinks are not allowed inside the notes path") from None
            if error.errno == errno.EISDIR:
                raise BrainError(f"{name} is a folder, not a note file") from None
            if error.errno == errno.ENOENT:
                raise BrainError("note not found in the notes folder") from None
            raise
        finally:
            for handle in owned:
                os.close(handle)


IDENTITY = ("st_dev", "st_ino", "st_nlink", "st_size", "st_mtime_ns", "st_ctime_ns")
# read_note checks a note whose ctime is less than a second old a third time, once that change
# is at least this old.
SETTLE_SECONDS = 0.05
# A note that changes or moves while it is read, as it does while an editor saves it, is read
# again after each of these waits, about 300 ms at most in all. They grow, so the tries don't
# keep landing on the saves of an editor that saves at a steady pace.
RETRY_WAITS = (0.0025, 0.005, 0.01, 0.02)
READ_TRIES = len(RETRY_WAITS) + 1


class NoteChanged(BrainError):
    """The note changed or moved while it was read, so reading it again may work."""


class EmptyRead(NoteChanged):
    """A just-changed note read as empty, as it may be in the middle of a save."""


def verify(settings, fd, relative):
    """Refuse anything but a single-link regular file that still lives at the expected path."""
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        raise BrainError("only regular note files can be opened")
    if info.st_nlink == 0:
        # Deleted, or replaced by an editor that saves by renaming a new file over the note.
        raise NoteChanged("the note changed while it was read; try again")
    if info.st_nlink != 1:
        raise BrainError("hard links are not allowed")
    path, expected = live_path(fd), os.path.join(str(settings.corpus), relative)
    # macOS lists an accented name of a USB drive in one spelling and reports the open file in the other.
    if path != expected and not (sys.platform == "darwin" and path and composed(path) == composed(expected)):
        raise NoteChanged("the note moved or is outside the notes folder")
    return info


def identity(info):
    return [getattr(info, field) for field in IDENTITY]


def decode(data):
    """Decode note bytes the way the indexer does, so line numbers match the cites."""
    text = data.removeprefix(b"\xef\xbb\xbf").decode("utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_all(fd, limit):
    chunks, size = [], 0
    while chunk := os.read(fd, 1 << 20):
        chunks.append(chunk)
        size += len(chunk)
        if size > limit:
            raise BrainError(f"note is larger than {limit // (1024 * 1024)} MB")
    return b"".join(chunks)


def read_checked(settings, relative):
    """The note's bytes, read through one handle that passes every check before and after the read."""
    parts = relative.split("/")
    fd = open_beside(settings, parts[:-1], parts[-1], os.O_RDONLY)
    try:
        before = verify(settings, fd, relative)
        data = read_all(fd, MAX_NOTE_BYTES)
        # Check again after the read. Both checks must match exactly, so the bytes are one clean
        # snapshot of the note. A rename over a hard link that is still under way can show one link
        # at the expected path during both checks. Linking or renaming always updates the file's
        # ctime, and once the rename finishes the handle no longer sits at that path, so a note whose
        # ctime is less than a second old is checked a third time, once that change is at least
        # SETTLE_SECONDS old. That check refuses a note that moved, gained a link or was deleted; a
        # save in place after the read leaves the bytes already read as they were, so it passes.
        after = verify(settings, fd, relative)
        if identity(after) != identity(before):
            raise NoteChanged("the note changed while it was read; try again")
        age = (time.time_ns() - after.st_ctime_ns) / 1e9
        if abs(age) < 1:
            # After the clock was set back, the wait is the full SETTLE_SECONDS, no longer.
            wait = min(SETTLE_SECONDS, SETTLE_SECONDS - age)
            if wait > 0:
                time.sleep(wait)
            verify(settings, fd, relative)
            if not data:
                # An empty read of a just-changed note can land between an editor's truncate and write.
                raise EmptyRead("the note changed while it was read; try again")
    finally:
        os.close(fd)
    return data


def read_note(settings, file, line=None, end=None, max_lines=200):
    """Return lines from one indexed note, redacted before any cut."""
    shown, cite_line, cite_end = split_cite(file)
    line = line if line is not None else (cite_line or 1)
    end = end if end is not None else cite_end
    if end is not None and end < line:
        raise BrainError("end must be at or after line")
    with store.database(settings) as db:
        relative = store.stored_path(db, shown)
        indexed = db.execute("SELECT 1 FROM notes WHERE path = ?", (relative,)).fetchone()
    if indexed is None:
        raise BrainError(f"{shown} is not an indexed note; pass a file from a search result")
    shown, relative = redact_path(relative), store.real_path(settings, relative)
    note_path(relative)
    for attempt in range(1, READ_TRIES + 1):
        try:
            data = read_checked(settings, relative)
            break
        except EmptyRead:
            if attempt == READ_TRIES:
                data = b""
                break
            time.sleep(RETRY_WAITS[attempt - 1])
        except NoteChanged:
            if attempt == READ_TRIES:
                raise
            time.sleep(RETRY_WAITS[attempt - 1])
    lines = decode(data).removesuffix("\n").split("\n")
    total = len(lines)
    if line > total:
        raise BrainError(f"line {line} is past the end of {shown} ({total} lines)")
    last = min(total, end if end is not None else line + max_lines - 1)
    clamped = last - line + 1 > max_lines
    if clamped:
        last = line + max_lines - 1
    # Redact the whole note before cutting it, so a key that straddles the cut never leaks.
    clean, counts = redact_lines(lines)
    selected = clean[line - 1:last]
    text = "\n".join(selected)
    if len(text) > MAX_RETURNED_CHARS:
        kept = text[:MAX_RETURNED_CHARS].count("\n")
        selected = selected[:max(kept, 1)]
        text = "\n".join(selected)[:MAX_RETURNED_CHARS]
        last = line + len(selected) - 1
        clamped = True
    return {"file": shown, "line": line, "end": last, "cite": f"{shown}:{line}", "lines": total,
            "clamped": clamped, "redacted": sum(counts[line - 1:last]), "text": text}


def clean_text(value, limit, label):
    if not isinstance(value, str):
        raise BrainError(f"{label} must be text")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = CONTROL.sub("", value).strip("\n")
    if not value.strip():
        raise BrainError(f"{label} is empty")
    if len(value) > limit:
        raise BrainError(f"{label} is longer than {limit} characters")
    return value


def decision_prefix(settings, first_line):
    pattern = settings.parse.decision
    if pattern is None:
        raise BrainError("decision markers are turned off in [parse]; add one to decision_markers")
    if pattern.match(first_line):
        return ""
    if pattern.match("Decision: x"):
        return "Decision: "
    return settings.parse.decision_markers[0] + " "


def entry_lines(settings, text, title, decision, tags, now):
    lines = text.split("\n")
    if decision:
        lines[0] = decision_prefix(settings, lines[0]) + lines[0]
    fence = None
    for item in lines:
        marker = FENCE.match(item)
        if marker and fence is None:
            fence = marker[1]
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = None
    if fence is not None:
        lines.append(fence)  # close a code fence left open, so later entries parse normally
    heading = f"## {now:%H:%M}" + (f" {title}" if title else "")
    tail = ["tags: " + " ".join(f"#{tag}" for tag in tags)] if tags else []
    return [heading, *lines, *tail]


def without_secrets(title, text):
    """Where chats are kept, what is noted goes through the same rules: no codes, no confidences."""
    from . import confide

    (whole, kept), left_out, _ = confide.clean([("user", title or ""), ("user", text)])
    if kept is None or title and whole != title:
        raise BrainError("not saved: this looks like a password, a code or something told in confidence")
    return kept, left_out


def remember(settings, text, title=None, decision=False, tags=()):
    """Append one dated entry to <notes>/<inbox>/YYYY-MM-DD.md, index it, and return its cite."""
    if settings.read_only:
        raise BrainError("remember is turned off because brain.read_only is true")
    text, left_out = clean_text(text, MAX_REMEMBER_CHARS, "text"), 0
    if title is not None:
        title = " ".join(clean_text(title, MAX_TITLE_CHARS, "title").split())
    if settings.keeps_chats:
        text, left_out = without_secrets(title, text)
    if title is None:
        text, redacted = redact_text(text)
    else:  # together, since a title such as "Router password:" gives away the text under it
        both, redacted = redact_text(f"{title}\n{text}")
        title, _, text = both.partition("\n")
    redacted += left_out
    tags = list(tags or ())
    if len(tags) > MAX_TAGS or not all(isinstance(tag, str) and TAG.fullmatch(tag) for tag in tags):
        raise BrainError(f"tags must be at most {MAX_TAGS} words of letters, digits, _, / or -")
    if any(key_shaped(tag) for tag in tags):
        raise BrainError("tags must not be key-shaped strings such as API keys or access tokens")
    now = datetime.now().astimezone()
    name = f"{now:%Y-%m-%d}.md"
    inbox = on_disk(settings.corpus, settings.inbox)
    relative = f"{inbox}/{name}"
    if settings.parse.excluded(relative, settings.corpus):
        raise BrainError(f"the inbox folder {settings.inbox} is excluded by [parse] exclude")
    lines = entry_lines(settings, text, title, decision, tags, now)
    with _REMEMBER:
        fd = open_beside(settings, inbox.split("/"), name, os.O_RDWR | os.O_APPEND | os.O_CREAT,
                         create_folders=True)
        try:
            # One writer per day file at a time, across threads and processes.
            fcntl.flock(fd, fcntl.LOCK_EX)
            size = verify(settings, fd, relative).st_size
            if size > MAX_NOTE_BYTES:
                raise BrainError("today's inbox file is larger than 16 MB; start a new file")
            before = os.pread(fd, size, 0) if size else b""
            existing = decode(before)
            start = 1
            data = "\n".join(lines) + "\n"
            if existing:
                start = len(existing.removesuffix("\n").split("\n")) + 2
                data = ("\n" if not before.endswith(b"\n") else "") + "\n" + data
            payload = data.encode("utf-8")
            while payload:
                written = os.write(fd, payload)
                payload = payload[written:]
            counts = store.index(settings)
        finally:
            os.close(fd)
    shown = redact_path(relative)
    return {"file": shown, "line": start, "end": start + len(lines) - 1, "cite": f"{shown}:{start}",
            "decision": bool(decision), "redacted": redacted, "index": counts}
