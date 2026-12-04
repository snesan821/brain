"""SQLite storage and transactional incremental indexing."""

import os
import sqlite3
import stat
import sys
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .markdown import date_in, note_links, passages
from .settings import BrainError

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
def database(settings, *, write=False, create=False):
    path = settings.database
    if create:
        if settings.private:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.parent.chmod(0o700)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
        if settings.private:
            path.chmod(0o600)
    elif not path.is_file():
        raise BrainError("index missing; run brain index for this corpus")
    location = path if create else f"{path.as_uri()}?mode={'rw' if write else 'ro'}"
    with closing(sqlite3.connect(location, uri=not create, timeout=30, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if create and version == 0:
                if db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                    raise BrainError("database already contains tables; choose a Brain database path")
                for statement in SCHEMA:
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                db.execute("INSERT INTO meta VALUES ('corpus', ?)", (str(settings.corpus),))
            elif version != SCHEMA_VERSION:
                raise BrainError("unsupported index format; choose a new database and run brain index")
            stored = db.execute("SELECT value FROM meta WHERE key = 'corpus'").fetchone()
            if stored is None or stored[0] != str(settings.corpus):
                raise BrainError("database belongs to a different corpus; choose a separate database")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise


def warn(message):
    print(f"brain: warning: {message}", file=sys.stderr)


def utf8_name(name):
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def markdown_files(root):
    if not root.is_dir():
        raise BrainError("corpus directory does not exist")

    def skip_unreadable_folder(error):
        warn(f"skipping unreadable folder {ascii(str(error.filename))}: {error.strerror}")

    for folder, dirs, files in os.walk(root, onerror=skip_unreadable_folder):
        parent = Path(folder)
        kept = []
        for name in sorted(dirs):
            if name == ".git" or (parent / name).is_symlink():
                continue
            if utf8_name(name):
                kept.append(name)
            else:
                warn(f"skipping folder with a non-UTF-8 name: {ascii(name)}")
        dirs[:] = kept
        for name in sorted(files):
            path = parent / name
            if path.suffix.lower() not in {".md", ".markdown"}:
                continue
            if not utf8_name(name):
                warn(f"skipping note with a non-UTF-8 name: {ascii(name)}")
                continue
            try:
                attrs = path.lstat()
            except FileNotFoundError:
                continue
            except OSError as error:
                warn(f"skipping unreadable note {ascii(path.relative_to(root).as_posix())}: {error.strerror}")
                continue
            if stat.S_ISREG(attrs.st_mode):
                yield path, attrs


def remove_note(db, note):
    db.execute("DELETE FROM search_text WHERE rowid IN (SELECT id FROM chunks WHERE note = ?)", (note,))
    db.execute("DELETE FROM notes WHERE id = ?", (note,))


def fingerprint(attrs):
    return attrs.st_mtime_ns, attrs.st_ctime_ns, attrs.st_size


def add_note(db, root, path, attrs):
    relative = path.relative_to(root).as_posix()
    lines = path.read_text(encoding="utf-8-sig", errors="replace").removesuffix("\n").split("\n")
    if fingerprint(path.lstat()) != fingerprint(attrs):
        raise BrainError(f"note changed during indexing; retry: {relative}")
    note = db.execute(
        "INSERT INTO notes(path, mtime, ctime, size) VALUES (?, ?, ?, ?)",
        (relative, *fingerprint(attrs)),
    ).lastrowid
    for item in passages(lines, date_in(path.name)):
        chunk = db.execute(
            "INSERT INTO chunks(note, line, end, heading, date, decision, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (note, item.line, item.end, item.heading, item.date, item.decision, item.text),
        ).lastrowid
        db.execute("INSERT INTO search_text(rowid, body, heading, path) VALUES (?, ?, ?, ?)",
                   (chunk, item.text, item.heading, relative))
    db.executemany("INSERT INTO links VALUES (?, ?, ?)",
                   ((note, line, target) for line, target in note_links(lines)))


def index(settings):
    if not settings.corpus.is_dir():
        raise BrainError("corpus directory does not exist")
    with database(settings, write=True, create=True) as db:
        known = {row["path"]: row for row in db.execute("SELECT * FROM notes")}
        counts = dict(added=0, updated=0, removed=0, unchanged=0)
        dropped = 0
        for path, attrs in markdown_files(settings.corpus):
            name = path.relative_to(settings.corpus).as_posix()
            old = known.pop(name, None)
            if old is not None and tuple(old[name] for name in ("mtime", "ctime", "size")) == fingerprint(attrs):
                counts["unchanged"] += 1
                continue
            if old is not None:
                remove_note(db, old["id"])
            try:
                add_note(db, settings.corpus, path, attrs)
            except FileNotFoundError:
                raise
            except OSError as error:
                warn(f"skipping unreadable note {ascii(name)}: {error.strerror}")
                dropped += old is not None
                continue
            counts["added" if old is None else "updated"] += 1
        for old in known.values():
            remove_note(db, old["id"])
        counts["removed"] = len(known) + dropped
        if counts["added"] or counts["updated"] or counts["removed"] or not metadata(db, "indexed_at"):
            db.execute("INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)",
                       (datetime.now(timezone.utc).isoformat(),))
        return {**counts, "notes": counts["added"] + counts["updated"] + counts["unchanged"],
                "chunks": db.execute("SELECT count(*) FROM chunks").fetchone()[0]}


def metadata(db, key):
    row = db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return None if row is None else row[0]


def stats(db):
    return dict(db.execute("""SELECT
        (SELECT count(*) FROM notes) AS notes,
        (SELECT count(*) FROM chunks) AS chunks,
        (SELECT count(*) FROM chunks WHERE decision = 1) AS decisions,
        (SELECT count(*) FROM links) AS links,
        (SELECT max(date) FROM chunks) AS newest_note,
        (SELECT value FROM meta WHERE key = 'indexed_at') AS indexed_at
    """).fetchone())