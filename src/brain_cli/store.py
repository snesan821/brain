"""SQLite storage and transactional incremental indexing."""

import errno
import os
import re
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .redact import REDACTED, redact_lines, redact_path, redact_text
from .settings import CHATS, DEFAULT_FINGERPRINT, SETTINGS_CHANGED, BrainError, composed

SCHEMA_VERSION = 1
SCHEMA = (
    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    """CREATE TABLE notes (
        id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL,
        mtime INTEGER NOT NULL, ctime INTEGER NOT NULL, size INTEGER NOT NULL
    )""",
    """CREATE TABLE chunks (
        id INTEGER PRIMARY KEY, note INTEGER NOT NULL REFERENCES notes ON DELETE CASCADE,
        line INTEGER NOT NULL, end INTEGER NOT NULL, heading TEXT NOT NULL,
        date TEXT, decision INTEGER NOT NULL, text TEXT NOT NULL
    )""",
    "CREATE INDEX chunks_note ON chunks(note)",
    "CREATE INDEX chunks_date ON chunks(date DESC)",
    """CREATE VIRTUAL TABLE search_text USING fts5(
        body, heading, path, tokenize='porter unicode61'
    )""",
    """CREATE TABLE links (
        note INTEGER NOT NULL REFERENCES notes ON DELETE CASCADE,
        line INTEGER NOT NULL, target TEXT NOT NULL
    )""",
    "CREATE INDEX links_note ON links(note)",
    """CREATE TABLE vectors (
        chunk INTEGER PRIMARY KEY REFERENCES chunks ON DELETE CASCADE,
        model TEXT NOT NULL, vector BLOB NOT NULL
    )""",
)


@contextmanager
def database(settings, *, write=False, create=False, check_parse=True):
    corpus = settings.corpus_identity()
    path = settings.database
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        if not create:
            raise BrainError("index missing; run brain index for this corpus") from None
    else:
        if stat.S_ISDIR(mode):
            raise BrainError("database path is a directory")
        if not stat.S_ISREG(mode):
            raise BrainError("database path must be a regular file")
    if create:
        if settings.private:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.parent.chmod(0o700)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        if settings.private:
            path.chmod(0o600)
    location = path if create else f"{path.as_uri()}?mode={'rw' if write else 'ro'}"
    with closing(sqlite3.connect(location, uri=not create, timeout=BUSY_SECONDS, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        if write:  # zero freed pages and deleted rows; index() also clears FTS5 term data on a rebuild
            db.execute("PRAGMA secure_delete = ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if create and version == 0:
                if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise BrainError("database already contains tables; choose a Brain database path")
                for statement in SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.execute(
                    "INSERT INTO meta VALUES ('corpus', ?), ('corpus_encoding', 'utf-8'), ('parse_fingerprint', ?)",
                    (corpus, settings.parse.fingerprint),
                )
            elif version != SCHEMA_VERSION:
                raise BrainError("unsupported index format; choose a new database and run brain index")
            stored = db.execute("SELECT value FROM meta WHERE key = 'corpus'").fetchone()
            if stored is None or stored[0] != corpus:
                raise BrainError("database belongs to a different corpus; choose a separate database")
            # Legacy Rust indexes may have used this character to replace invalid bytes.
            if "\ufffd" in corpus and metadata(db, "corpus_encoding") != "utf-8":
                raise BrainError("index has an ambiguous legacy corpus path; choose a new database and run brain index")
            # Indexes from before parse settings existed were built with the defaults.
            if check_parse and (metadata(db, "parse_fingerprint") or DEFAULT_FINGERPRINT) != settings.parse.fingerprint:
                raise BrainError(SETTINGS_CHANGED)
            # Nothing is read from text that an older release's rules let through; index() rebuilds it.
            if not create and metadata(db, "redaction") not in (REDACTION_VERSION, COMPACTING):
                raise BrainError(OUTDATED)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def warn(message):
    print(f"brain: warning: {redact_text(message)[0]}", file=sys.stderr)


def utf8_name(name):
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def directory_flags():
    if not (hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
            and os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd
            and os.stat in os.supports_follow_symlinks and os.scandir in os.supports_fd):
        raise BrainError("indexing requires directory-relative, no-follow file opens")
    return os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@contextmanager
def open_root(root, flags):
    if not root.is_absolute() or ".." in root.parts:
        raise BrainError("corpus path must be absolute and normalized")
    folder = os.open(root.anchor, flags)
    try:
        components = root.parts[1:]
        for i, component in enumerate(components, start=1):
            # O_PATH on Linux and O_SEARCH on macOS need no right to list the folders above the notes.
            access = getattr(os, "O_PATH", getattr(os, "O_SEARCH", os.O_RDONLY)) if i < len(components) else os.O_RDONLY
            try:
                child = os.open(component, flags | access, dir_fd=folder)
            except OSError as error:
                if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
                    raise BrainError("corpus directory does not exist or changed during indexing") from None
                raise
            os.close(folder)
            folder = child
        yield folder
    finally:
        os.close(folder)


def same_file(expected, actual):
    return (expected.st_dev == actual.st_dev and expected.st_ino == actual.st_ino
            and stat.S_IFMT(expected.st_mode) == stat.S_IFMT(actual.st_mode))


class Skips:
    """What a walk could not index, and folders whose existing index entries stay."""

    def __init__(self):
        self.notes = 0  # notes with non-UTF-8 names and entries that could not be examined
        self.folders = 0  # folders whose contents were not indexed
        self.kept = []  # corpus-relative folders that changed during the walk

    def changed(self, path):
        warn(f"skipping folder that changed during indexing: {ascii(path)}")
        self.folders += 1
        self.kept.append(path)

    def unreadable(self, path, error):
        warn(f"skipping unreadable folder {ascii(path)}: {error.strerror}")
        self.folders += 1

    def keeps(self, note):
        """Whether an indexed note lies under a folder that changed during the walk."""
        return any(note.startswith(f"{folder}/") for folder in self.kept)


def gone(folder, name):
    """Whether a name that was just not found is still missing rather than replaced."""
    try:
        os.stat(name, dir_fd=folder, follow_symlinks=False)
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


# What macOS keeps at the top of a drive: the trash, the search index and the like, most of it closed to the user.
DRIVE_FOLDERS = frozenset((".DocumentRevisions-V100", ".Spotlight-V100", ".TemporaryItems", ".Trashes", ".fseventsd"))
# On a drive without extended attributes (exFAT, FAT, many network folders) macOS writes those of note.md into ._note.md.
SIDE_FILE = "._"


def folder_entries(folder, relative, skips):
    """Return the notes and subfolders of one open folder, each sorted by name."""
    try:
        with os.scandir(folder) as iterator:
            entries = sorted(iterator, key=lambda entry: entry.name)
    except OSError as error:
        skips.unreadable(relative, error)
        return [], []

    notes, folders = [], []
    for entry in entries:
        name = entry.name
        path = f"{relative}/{name}" if relative else name
        try:
            attrs = entry.stat(follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError as error:
            warn(f"skipping unreadable entry {ascii(path)}: {error.strerror}")
            skips.notes += 1
            continue
        if stat.S_ISDIR(attrs.st_mode) and name != ".git" and path not in DRIVE_FOLDERS:
            if utf8_name(name):
                folders.append((name, path, attrs))
            else:
                warn(f"skipping folder with a non-UTF-8 name: {ascii(name)}")
                skips.folders += 1
        elif stat.S_ISREG(attrs.st_mode) and Path(name).suffix.lower() in {".md", ".markdown"} and not name.startswith(SIDE_FILE):
            if utf8_name(name):
                notes.append((name, path, attrs))
            else:
                warn(f"skipping note with a non-UTF-8 name: {ascii(name)}")
                skips.notes += 1
    return notes, folders


def open_folder(parent, name, path, attrs, flags, skips):
    """Open a listed subfolder, or warn and return None if it vanished, changed, or is unreadable."""
    try:
        child = os.open(name, flags, dir_fd=parent)
    except OSError as error:
        if error.errno == errno.ENOENT and gone(parent, name):
            warn(f"folder vanished during indexing: {ascii(path)}")
        elif error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            skips.changed(path)
        else:
            skips.unreadable(path, error)
        return None
    try:
        changed = not same_file(attrs, os.fstat(child))
    except OSError as error:
        os.close(child)
        skips.unreadable(path, error)
        return None
    if changed:
        os.close(child)
        skips.changed(path)
        return None
    return child


def markdown_files(root, flags, skips):
    """Yield notes depth first in sorted order.

    The walk keeps its own stack instead of recursing, so deep trees cannot exhaust
    Python's recursion limit. Each frame keeps its folder open for directory-relative opens.
    """
    notes, folders = folder_entries(root, "", skips)
    stack = [(root, False, iter(folders))]
    try:
        for name, path, attrs in notes:
            yield root, name, path, attrs
        while stack:
            folder, _, remaining = stack[-1]
            item = next(remaining, None)
            if item is None:
                handle, owned, _ = stack.pop()
                if owned:
                    os.close(handle)
                continue
            name, path, attrs = item
            child = open_folder(folder, name, path, attrs, flags, skips)
            if child is None:
                continue
            stack.append((child, True, iter(())))
            notes, folders = folder_entries(child, path, skips)
            stack[-1] = (child, True, iter(folders))
            for note_name, note_path, note_attrs in notes:
                yield child, note_name, note_path, note_attrs
    finally:
        for handle, owned, _ in stack:
            if owned:
                os.close(handle)


def old_words(db, note):
    return code_words(part for row in db.execute("SELECT heading, text FROM chunks WHERE note = ?", (note,)) for part in row)


def remove_note(db, note):
    db.execute("DELETE FROM search_text WHERE rowid IN (SELECT id FROM chunks WHERE note = ?)", (note,))
    db.execute("DELETE FROM notes WHERE id = ?", (note,))


CODE_LIKE = re.compile("[A-Za-z0-9]+")


def code_words(texts):
    """Words with both letters and digits in small letters, as a password that no rule knew would be."""
    return {word.lower() for text in texts for word in CODE_LIKE.findall(text) if not (word.isalpha() or word.isdigit())}


def fingerprint(attrs):
    return attrs.st_mtime_ns, attrs.st_ctime_ns, attrs.st_size


class Changed(Exception):
    """A listed note changed after it was listed; nothing read from it is used."""


# Stored in the index once its text is redacted and the file compacted; an index without it, or
# with COMPACTING, is rebuilt by the next index run. Raise it, here and in rust/src/store.rs, with
# every change to the rules in redact.py: an index with another mark holds text from other rules.
REDACTION_VERSION = "6"
# Set by a rebuild that still has to compact the file; compact() replaces it once VACUUM is done.
# Its text follows the current rules, so it can be searched. The word names the version because
# releases with version 1 wrote a plain "pending", which compact() must not take for its own.
COMPACTING = f"{REDACTION_VERSION} pending"
OUTDATED = "this index was written by an older release and may show keys; run brain index to rebuild it"
BUSY_SECONDS = 30
# Any tool that inserts a passage clears the mark. This release drops the trigger for its own
# inserts and creates it again before it commits, so the trigger only ever fires for an older tool,
# which never sets the mark.
UNREDACTED_WRITES = (
    "CREATE TRIGGER IF NOT EXISTS unredacted_write AFTER INSERT ON chunks"
    " WHEN EXISTS (SELECT 1 FROM meta WHERE key = 'redaction')"
    " BEGIN DELETE FROM meta WHERE key = 'redaction'; END"
)


class Vanished(Exception):
    """A listed note no longer exists."""


class HardLinked(Exception):
    """A listed note has more than one hard link, so another name may point at it from outside."""


def read_note(folder, name, attrs):
    """Read a listed note through a verified handle and return its lines.

    Raises Changed when the note was replaced or modified after it was listed, including
    a note deleted and saved again, Vanished when it no longer exists, HardLinked when it
    has more than one hard link, and OSError when it cannot be read. Content from a changed
    or hard-linked note is never returned.
    """
    # NONBLOCK keeps a replaced FIFO from blocking before we can verify its type.
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY
    try:
        fd = os.open(name, flags, dir_fd=folder)
    except FileNotFoundError:
        raise (Vanished() if gone(folder, name) else Changed()) from None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise Changed() from None
        raise
    try:
        opened = os.fstat(fd)
        if (not stat.S_ISREG(opened.st_mode) or not same_file(attrs, opened)
                or fingerprint(attrs) != fingerprint(opened)):
            raise Changed()
        if opened.st_nlink != 1:
            raise HardLinked()
        data = b""
        while part := os.read(fd, max(opened.st_size - len(data), 0) + 1):  # one byte more than expected, so a file that grew is read to its end
            data = data + part if data else part
        text = data.decode("utf-8-sig", "replace")
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        lines = text.removesuffix("\n").split("\n")
        try:
            current = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            raise (Vanished() if gone(folder, name) else Changed()) from None
        if not same_file(attrs, current) or fingerprint(attrs) != fingerprint(current):
            raise Changed()
    finally:
        os.close(fd)
    return lines


def add_note(db, name, relative, attrs, lines, parse, *, source_date=None):
    # Imported here so searches, which never parse Markdown, skip the import (about 0.2 µs a note).
    from .markdown import date_in, frontmatter_date, note_links, passages

    # Keys never reach the index: every passage, heading, date and link comes from redacted lines.
    lines, _ = redact_lines(lines)
    note = db.execute(
        "INSERT INTO notes(path, mtime, ctime, size) VALUES (?, ?, ?, ?)",
        (relative, *fingerprint(attrs)),
    ).lastrowid
    file_date = frontmatter_date(lines, parse.frontmatter_date_keys) or date_in(name) or source_date
    said = relative.startswith(f"{CHATS}/")  # what counts there is the day it was said, not a day that it speaks of
    found = passages(lines, file_date, parse)
    # The number that SQLite would give the next passage, so that all of a note go in at once.
    first = db.execute("SELECT coalesce(max(id), 0) + 1 FROM chunks").fetchone()[0]
    rows = [(chunk, note, item.line, item.end, item.heading, file_date if said else item.date, item.decision, item.text)
            for chunk, item in enumerate(found, first)]
    db.executemany("INSERT INTO chunks(id, note, line, end, heading, date, decision, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    db.executemany("INSERT INTO search_text(rowid, body, heading, path) VALUES (?, ?, ?, ?)",
                   [(row[0], row[7], row[4], relative) for row in rows])
    if links := [(note, line, target) for line, target in note_links(lines)]:
        db.executemany("INSERT INTO links VALUES (?, ?, ?)", links)


def snapshot_prefix(database):
    """How the names of the search snapshots of an index begin. Other indexes can have theirs in the same folder."""
    from hashlib import sha256

    return f".brain-fast-{sha256(os.fsencode(database.name)).hexdigest()[:16]}-"


def discard_unredacted_snapshot(db, database):
    """Remove the search snapshots of an index written before passage redaction or under older rules.

    A Rust run that was killed leaves its half-built snapshot behind, so this takes every one of this index.
    The caller holds the index's write lock, under which snapshots are built.
    """
    from shutil import rmtree

    prefix = snapshot_prefix(database)
    for folder in database.parent.glob(f"{prefix}*"):
        suffix = folder.name.removeprefix(prefix)
        if len(suffix) == 12 and suffix.isascii() and suffix.isalnum() and not folder.is_symlink():
            try:
                rmtree(folder)
            except FileNotFoundError:
                pass
    db.execute("DELETE FROM meta WHERE key IN ('fast_snapshot', 'fast_ready', 'fast_embedded')")


def index(settings, rebuild=False):
    """Bring the index up to date; rebuild=True drops every entry first and adopts the current parse settings."""
    settings.corpus_identity()
    parse = settings.parse
    flags = directory_flags()
    skips = Skips()
    counts = dict(added=0, updated=0, removed=0, unchanged=0, skipped=0, skipped_folders=0)
    with (open_root(settings.corpus, flags) as root,
          database(settings, write=True, create=True, check_parse=not rebuild) as db,
          closing(markdown_files(root, flags, skips)) as files):
        unguarded = False
        gone_words = False  # whether an edit or a deletion took such a word out of the notes
        # An index written before redaction, or written since by an older tool, may hold keys:
        # redo every note once, in this transaction.
        redacted = metadata(db, "redaction") == REDACTION_VERSION
        if not redacted:
            discard_unredacted_snapshot(db, settings.database)
        rebuild = rebuild or not redacted
        # Old text can also sit in pages that were freed before secure_delete was on; compact()
        # rewrites the file after this transaction when the index held anything.
        compacting = rebuild and bool(
            db.execute("SELECT EXISTS (SELECT 1 FROM notes) OR EXISTS (SELECT 1 FROM chunks)").fetchone()[0]
            or db.execute("PRAGMA freelist_count").fetchone()[0])
        if rebuild:
            db.execute("DELETE FROM search_text")
            db.execute("DELETE FROM notes")
            # FTS5 keeps the terms of deleted rows until its segments merge. Rebuilding the now empty
            # table drops all of them, and secure_delete zeroes the pages they used.
            db.execute("INSERT INTO search_text(search_text) VALUES ('rebuild')")
        if metadata(db, "parse_fingerprint") != parse.fingerprint:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('parse_fingerprint', ?)", (parse.fingerprint,))
        known = {row["path"]: row for row in db.execute("SELECT * FROM notes")}
        for folder, name, real, attrs in files:
            if parse.excluded(real, settings.corpus):
                continue
            relative = real if real in known else redact_path(real)  # not even the name of a file brings a secret into the index
            old = known.pop(relative, None)
            if old is not None and tuple(old[name] for name in ("mtime", "ctime", "size")) == fingerprint(attrs):
                counts["unchanged"] += 1
                continue
            try:
                lines = read_note(folder, name, attrs)
            except Changed:
                # Keep the previous entry until a later run reads the note cleanly.
                warn(f"skipping note that changed during indexing; run brain index again: {ascii(relative)}")
                counts["skipped"] += 1
                continue
            except Vanished:
                warn(f"note vanished during indexing: {ascii(relative)}")
            except HardLinked:
                warn(f"skipping note with more than one hard link: {ascii(relative)}")
                counts["skipped"] += 1
            except OSError as error:
                warn(f"skipping unreadable note {ascii(relative)}: {error.strerror}")
                counts["skipped"] += 1
            else:
                if old is not None:
                    gone_words = gone_words or bool((words := old_words(db, old["id"])) and words - code_words(redact_lines(lines)[0]))
                    remove_note(db, old["id"])
                if not unguarded:  # the trigger costs time on every insert; it is back before commit
                    db.execute("DROP TRIGGER IF EXISTS unredacted_write")
                    unguarded = True
                add_note(db, name, relative, attrs, lines, parse)
                counts["added" if old is None else "updated"] += 1
                continue
            if old is not None:
                gone_words = gone_words or bool(old_words(db, old["id"]))
                remove_note(db, old["id"])
                counts["removed"] += 1
        # Notes under a folder that changed during the walk keep their entries.
        for path, old in known.items():
            if not skips.keeps(path):
                gone_words = gone_words or bool(old_words(db, old["id"]))
                remove_note(db, old["id"])
                counts["removed"] += 1
        if gone_words:  # FTS5 keeps the words of deleted passages until it merges its segments
            db.execute("INSERT INTO search_text(search_text) VALUES ('optimize')")
        counts["skipped"] += skips.notes
        counts["skipped_folders"] = skips.folders
        # Until VACUUM succeeds, the index stays marked for another rebuild.
        mark = COMPACTING if compacting else REDACTION_VERSION
        if metadata(db, "redaction") != mark:
            db.execute("INSERT OR REPLACE INTO meta VALUES ('redaction', ?)", (mark,))
        db.execute(UNREDACTED_WRITES)
        if rebuild or counts["added"] or counts["updated"] or counts["removed"] or not metadata(db, "indexed_at"):
            db.execute("INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)",
                       (datetime.now(timezone.utc).isoformat(),))
        counts["notes"] = db.execute("SELECT count(*) FROM notes").fetchone()[0]
        counts["chunks"] = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    if compacting:
        compact(settings)
    return counts


def compact(settings):
    """Rewrite the index file with VACUUM, so no freed page or leftover fragment keeps old text."""
    with closing(sqlite3.connect(settings.database, timeout=BUSY_SECONDS, isolation_level=None)) as db:
        db.execute("PRAGMA secure_delete = ON")
        try:
            db.execute("VACUUM")
        except sqlite3.Error as error:
            # The mark still says COMPACTING, so the next index run redoes the rebuild and tries again.
            raise BrainError(f"could not compact the index ({error}); run brain index again to finish "
                             "removing old text") from None
        # Only now is the old text gone. If an older tool wrote in the meantime, its trigger removed
        # the mark, and this leaves the index unmarked.
        db.execute("UPDATE meta SET value = ? WHERE key = 'redaction' AND value = ?", (REDACTION_VERSION, COMPACTING))


def metadata(db, key):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def stored_path(db, file):
    """The path of the note that a result shows as file. Results replace a key in a path; see redact_path().

    An accented name that Finder wrote has the letter and the accent apart, and an agent gives it back as one character.
    """
    if db.execute("SELECT 1 FROM notes WHERE path = ?", (file,)).fetchone():
        return file
    masked = redact_path(file)
    if masked == file and file.isascii() and f"{REDACTED[:-1]}-" not in file:
        return file
    return next((path for path, in db.execute("SELECT path FROM notes") if composed(path) in (composed(file), composed(masked)) or composed(redact_path(path)) == composed(file)), file)


def real_path(settings, path):
    """Where the note with this path in the index is. A path with a secret in it is not in the index, so the notes folder is searched for it."""
    if f"{REDACTED[:-1]}-" not in path:
        return path
    for folder, folders, names in os.walk(settings.corpus):
        folders[:] = [name for name in folders if name != ".git"]
        for name in names:
            relative = os.path.relpath(os.path.join(folder, name), settings.corpus)
            if utf8_name(relative) and redact_path(relative) == path:
                return relative
    return path


def stats(db):
    return dict(db.execute("""SELECT
        (SELECT count(*) FROM notes) AS notes,
        (SELECT count(*) FROM chunks) AS chunks,
        (SELECT count(*) FROM chunks WHERE decision = 1) AS decisions,
        (SELECT count(*) FROM links) AS links,
        (SELECT max(date) FROM chunks) AS newest_note,
        (SELECT value FROM meta WHERE key = 'indexed_at') AS indexed_at
    """).fetchone())
