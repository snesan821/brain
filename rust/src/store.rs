use std::{
    fs::{self, OpenOptions},
    io,
    time::Duration,
};

#[cfg(unix)]
use std::{
    collections::{HashMap, HashSet},
    os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt},
};

use anyhow::{Result, bail};
#[cfg(unix)]
use chrono::{SecondsFormat, Utc};
#[cfg(unix)]
use rusqlite::params;
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior};
use serde::Serialize;

use crate::settings::{DEFAULT_FINGERPRINT, SETTINGS_CHANGED, Settings};
#[cfg(unix)]
use crate::{
    markdown,
    notes::{self, Fingerprint, Skip},
    redact,
};

/// Stored in the index once its text is redacted and the file compacted; an index without it, or
/// with COMPACTING, is rebuilt by the next index run. Raise it, here and in
/// src/brain_cli/store.py, with every change to the rules in redact.rs: an index with another mark
/// holds text from other rules.
const REDACTION_VERSION: &str = "6";
/// Set by a rebuild that still has to compact the file; compact() replaces it once VACUUM is done.
/// Its text follows the current rules, so it can be searched. The word names the version because
/// releases with version 1 wrote a plain "pending", which compact() must not take for its own.
const COMPACTING: &str = "6 pending";
const OUTDATED: &str =
    "this index was written by an older release and may show keys; run brain index to rebuild it";
/// Any tool that inserts a passage clears the mark. This release drops the trigger for its own
/// inserts and creates it again before it commits, so the trigger only ever fires for an older
/// tool, which never sets the mark.
#[cfg(unix)]
const UNREDACTED_WRITES: &str = concat!(
    "CREATE TRIGGER IF NOT EXISTS unredacted_write AFTER INSERT ON chunks",
    " WHEN EXISTS (SELECT 1 FROM meta WHERE key = 'redaction')",
    " BEGIN DELETE FROM meta WHERE key = 'redaction'; END"
);

const SCHEMA: &str = "
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE notes (
        id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL,
        mtime INTEGER NOT NULL, ctime INTEGER NOT NULL, size INTEGER NOT NULL
    );
    CREATE TABLE chunks (
        id INTEGER PRIMARY KEY, note INTEGER NOT NULL REFERENCES notes ON DELETE CASCADE,
        line INTEGER NOT NULL, end INTEGER NOT NULL, heading TEXT NOT NULL,
        date TEXT, decision INTEGER NOT NULL, text TEXT NOT NULL
    );
    CREATE INDEX chunks_note ON chunks(note);
    CREATE INDEX chunks_date ON chunks(date DESC);
    CREATE VIRTUAL TABLE search_text USING fts5(
        body, heading, path, tokenize='porter unicode61'
    );
    CREATE TABLE links (
        note INTEGER NOT NULL REFERENCES notes ON DELETE CASCADE,
        line INTEGER NOT NULL, target TEXT NOT NULL
    );
    CREATE INDEX links_note ON links(note);
    CREATE TABLE vectors (
        chunk INTEGER PRIMARY KEY REFERENCES chunks ON DELETE CASCADE,
        model TEXT NOT NULL, vector BLOB NOT NULL
    );
";

const SCHEMA_VERSION: i64 = 1;

fn prepare_file(settings: &Settings) -> io::Result<()> {
    let path = &settings.database;
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .ok_or_else(|| {
            io::Error::new(
                io::ErrorKind::InvalidInput,
                "database path needs a parent directory",
            )
        })?;
    #[cfg(unix)]
    if settings.private {
        if let Some(ancestor) = parent.parent() {
            fs::create_dir_all(ancestor)?;
        }
        match fs::DirBuilder::new().mode(0o700).create(parent) {
            Ok(()) => {}
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists && parent.is_dir() => {}
            Err(error) => return Err(error),
        }
        fs::set_permissions(parent, fs::Permissions::from_mode(0o700))?;
    } else {
        fs::create_dir_all(parent)?;
    }
    #[cfg(not(unix))]
    fs::create_dir_all(parent)?;
    let mut options = OpenOptions::new();
    options.write(true).create(true).truncate(false);
    #[cfg(unix)]
    options.mode(0o600);
    let file = options.open(path)?;
    #[cfg(unix)]
    if settings.private {
        file.set_permissions(fs::Permissions::from_mode(0o600))?;
    }
    Ok(())
}

/// How a command opens the index.
#[derive(Clone, Copy, PartialEq)]
pub enum Open {
    Read,
    Update,
    Index,
    Rebuild,
}

pub fn database<T>(
    settings: &Settings,
    open: Open,
    run: impl FnOnce(&Connection) -> Result<T>,
) -> Result<T> {
    let write = open != Open::Read;
    let create = matches!(open, Open::Index | Open::Rebuild);
    let corpus = settings.corpus_identity()?;
    match fs::metadata(&settings.database) {
        Ok(attrs) if attrs.is_dir() => bail!("database path is a directory"),
        Ok(attrs) if !attrs.is_file() => bail!("database path must be a regular file"),
        Ok(_) => {}
        Err(error) if error.kind() == io::ErrorKind::NotFound && !create => {
            bail!("index missing; run brain index for this corpus");
        }
        Err(error) if error.kind() == io::ErrorKind::NotFound => {}
        Err(error) => return Err(error.into()),
    }
    if create {
        prepare_file(settings)?;
    }
    let flags = if write {
        OpenFlags::SQLITE_OPEN_READ_WRITE
    } else {
        OpenFlags::SQLITE_OPEN_READ_ONLY
    };
    let mut db = Connection::open_with_flags(&settings.database, flags)?;
    db.busy_timeout(Duration::from_secs(30))?;
    db.pragma_update(None, "foreign_keys", true)?;
    if write {
        // Zero freed pages and deleted rows; index() also clears FTS5 term data on a rebuild.
        db.pragma_update(None, "secure_delete", true)?;
    }
    let tx = db.transaction_with_behavior(if write {
        TransactionBehavior::Immediate
    } else {
        TransactionBehavior::Deferred
    })?;
    let version: i64 = tx.pragma_query_value(None, "user_version", |row| row.get(0))?;
    if create && version == 0 {
        if tx
            .query_row("SELECT 1 FROM sqlite_schema LIMIT 1", [], |_| Ok(()))
            .optional()?
            .is_some()
        {
            bail!("database already contains tables; choose a Brain database path");
        }
        tx.execute_batch(SCHEMA)?;
        tx.pragma_update(None, "user_version", SCHEMA_VERSION)?;
        tx.execute(
            "INSERT INTO meta VALUES ('corpus', ?), ('corpus_encoding', 'utf-8'), ('parse_fingerprint', ?)",
            [corpus, &settings.parse.fingerprint()],
        )?;
    } else if version != SCHEMA_VERSION {
        bail!("unsupported index format; choose a new database and run brain index");
    }
    if metadata(&tx, "corpus")?.as_deref() != Some(corpus) {
        bail!("database belongs to a different corpus; choose a separate database");
    }
    // A legacy lossy path may contain the same replacement character as a valid path.
    if corpus.contains('�') && metadata(&tx, "corpus_encoding")?.as_deref() != Some("utf-8") {
        bail!(
            "index has an ambiguous legacy corpus path; choose a new database and run brain index"
        );
    }
    // Indexes from before parse settings existed were built with the defaults.
    if open != Open::Rebuild
        && metadata(&tx, "parse_fingerprint")?.unwrap_or_else(|| DEFAULT_FINGERPRINT.clone())
            != settings.parse.fingerprint()
    {
        bail!(SETTINGS_CHANGED);
    }
    // Nothing is read from text that an older release's rules let through; index() rebuilds it.
    if !create
        && !matches!(
            metadata(&tx, "redaction")?.as_deref(),
            Some(REDACTION_VERSION | COMPACTING)
        )
    {
        bail!(OUTDATED);
    }
    let result = run(&tx)?;
    tx.commit()?;
    Ok(result)
}

pub fn metadata(db: &Connection, key: &str) -> rusqlite::Result<Option<String>> {
    db.query_row("SELECT value FROM meta WHERE key = ?", [key], |row| {
        row.get(0)
    })
    .optional()
}

pub fn is_redacted(db: &Connection) -> rusqlite::Result<bool> {
    Ok(metadata(db, "redaction")?.as_deref() == Some(REDACTION_VERSION))
}

#[cfg(unix)]
struct Note {
    id: i64,
    fingerprint: Fingerprint,
}

#[cfg(unix)]
fn remove(db: &Connection, note: i64) -> rusqlite::Result<()> {
    db.prepare_cached(
        "DELETE FROM search_text WHERE rowid IN (SELECT id FROM chunks WHERE note = ?)",
    )?
    .execute([note])?;
    db.prepare_cached("DELETE FROM notes WHERE id = ?")?
        .execute([note])?;
    Ok(())
}

/// Words with both letters and digits in small letters, as a password that no rule knew would be.
#[cfg(unix)]
fn code_words(text: &str) -> HashSet<String> {
    text.split(|letter: char| !letter.is_ascii_alphanumeric())
        .filter(|word| {
            word.bytes().any(|byte| byte.is_ascii_digit())
                && word.bytes().any(|byte| byte.is_ascii_alphabetic())
        })
        .map(str::to_ascii_lowercase)
        .collect()
}

/// Such words in the passages of a note that is about to go.
#[cfg(unix)]
fn old_words(db: &Connection, note: i64) -> rusqlite::Result<HashSet<String>> {
    let mut words = HashSet::new();
    let mut rows = db.prepare_cached("SELECT heading, text FROM chunks WHERE note = ?")?;
    let mut rows = rows.query([note])?;
    while let Some(row) = rows.next()? {
        for column in 0..2 {
            words.extend(code_words(row.get_ref(column)?.as_str()?));
        }
    }
    Ok(words)
}

/// Index a note. before: the code words of its earlier text. Returns whether one of them is not in it any more.
#[cfg(unix)]
fn add(
    db: &Connection,
    before: &HashSet<String>,
    name: &str,
    attrs: Fingerprint,
    bytes: &[u8],
    filename: &str,
    settings: &Settings,
) -> Result<bool> {
    let note = db
        .prepare_cached("INSERT INTO notes(path, mtime, ctime, size) VALUES (?, ?, ?, ?)")?
        .insert(params![name, attrs.mtime, attrs.ctime, attrs.size])?;
    let text = String::from_utf8_lossy(bytes.strip_prefix(b"\xef\xbb\xbf").unwrap_or(bytes));
    let normalized;
    let text: &str = if text.contains('\r') {
        normalized = text.replace("\r\n", "\n").replace('\r', "\n");
        &normalized
    } else {
        &text
    };
    let mut chunk = db.prepare_cached(
        "INSERT INTO chunks(note, line, end, heading, date, decision, text) VALUES (?, ?, ?, ?, ?, ?, ?)",
    )?;
    let mut fts = db.prepare_cached(
        "INSERT INTO search_text(rowid, body, heading, path) VALUES (?, ?, ?, ?)",
    )?;
    let mut link = db.prepare_cached("INSERT INTO links VALUES (?, ?, ?)")?;
    // Keys never reach the index: every passage, heading, date and link comes from redacted text.
    let redacted = redact::redact_text(text);
    let text: &str = &redacted;
    let file_date = markdown::frontmatter_date(text, &settings.parse.frontmatter_date_keys)
        .or_else(|| markdown::date_in(filename));
    // What counts in a kept chat is the day it was said, not a day that it speaks of (brain keep, Python only).
    let said = name.starts_with("brain-chats/");
    markdown::parse(
        text,
        file_date,
        &settings.parse,
        |passage| {
            let date = if said { file_date } else { passage.date }.map(|date| date.to_string());
            let id = chunk.insert(params![
                note,
                passage.line as i64,
                passage.end as i64,
                passage.heading,
                date,
                passage.decision,
                passage.text
            ])?;
            fts.execute(params![id, passage.text, passage.heading, name])?;
            Ok::<_, rusqlite::Error>(())
        },
        |line, target| {
            link.execute(params![note, line as i64, target])?;
            Ok(())
        },
    )?;
    Ok(!before.is_empty() && !before.is_subset(&code_words(text)))
}

#[derive(Default, Serialize)]
pub struct IndexCounts {
    pub added: usize,
    pub updated: usize,
    pub removed: usize,
    pub unchanged: usize,
    pub skipped: usize,
    pub skipped_folders: usize,
    pub notes: i64,
    pub chunks: i64,
}

#[cfg(not(unix))]
pub fn index(settings: &Settings, _rebuild: bool) -> Result<IndexCounts> {
    settings.corpus_identity()?;
    bail!("indexing requires directory-relative, no-follow file opens");
}

#[cfg(unix)]
pub fn index(settings: &Settings, rebuild: bool) -> Result<IndexCounts> {
    redact::expect_many();
    settings.corpus_identity()?;
    let root = notes::open_root(&settings.corpus)?;
    let open = if rebuild { Open::Rebuild } else { Open::Index };
    let (counts, compacting) = database(settings, open, |db| {
        let mut unguarded = false;
        // An index written before redaction, or written since by an older tool, may hold keys:
        // redo every note once, in this transaction.
        let redacted = is_redacted(db)?;
        if !redacted {
            crate::snapshot::discard_unredacted(db, settings)?;
        }
        let rebuild = rebuild || !redacted;
        // Old text can also sit in pages that were freed before secure_delete was on; compact()
        // rewrites the file after this transaction when the index held anything.
        let compacting = rebuild
            && (db.query_row(
                "SELECT EXISTS (SELECT 1 FROM notes) OR EXISTS (SELECT 1 FROM chunks)",
                [],
                |row| row.get::<_, bool>(0),
            )? || db.query_row("PRAGMA freelist_count", [], |row| row.get::<_, i64>(0))? != 0);
        if rebuild {
            db.execute_batch("DELETE FROM search_text; DELETE FROM notes;")?;
            // FTS5 keeps the terms of deleted rows until its segments merge. Rebuilding the now
            // empty table drops all of them, and secure_delete zeroes the pages they used.
            db.execute_batch("INSERT INTO search_text(search_text) VALUES ('rebuild');")?;
        }
        let fingerprint = settings.parse.fingerprint();
        if metadata(db, "parse_fingerprint")?.as_deref() != Some(fingerprint.as_str()) {
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('parse_fingerprint', ?)",
                [&fingerprint],
            )?;
        }
        let mut known = db
            .prepare("SELECT id, path, mtime, ctime, size FROM notes")?
            .query_map([], |row| {
                Ok((
                    row.get::<_, String>(1)?,
                    Note {
                        id: row.get(0)?,
                        fingerprint: Fingerprint {
                            mtime: row.get(2)?,
                            ctime: row.get(3)?,
                            size: row.get(4)?,
                        },
                    },
                ))
            })?
            .collect::<rusqlite::Result<HashMap<_, _>>>()?;
        let mut counts = IndexCounts::default();
        // Whether an edit or a deletion took such a word out of the notes.
        let mut gone_words = false;
        let skips = notes::walk(&root, &mut |parent, entry, real, attrs| {
            if settings.parse.excluded(real, Some(&settings.corpus)) {
                return Ok(());
            }
            // Not even the name of a file brings a secret into the index.
            let masked = if known.contains_key(real) {
                real.into()
            } else {
                redact::redact_path(real)
            };
            let name: &str = &masked;
            let old = known.remove(name);
            let initial = Fingerprint::of(attrs);
            if old.as_ref().is_some_and(|note| note.fingerprint == initial) {
                counts.unchanged += 1;
                return Ok(());
            }
            let skip = match notes::read_note(parent, entry, attrs) {
                Ok(bytes) => {
                    let mut before = HashSet::new();
                    if let Some(note) = &old {
                        before = old_words(db, note.id)?;
                        remove(db, note.id)?;
                        counts.updated += 1;
                    } else {
                        counts.added += 1;
                    }
                    if !unguarded {
                        // The trigger costs time on every insert; it is back before commit.
                        db.execute_batch("DROP TRIGGER IF EXISTS unredacted_write")?;
                        unguarded = true;
                    }
                    gone_words |= add(db, &before, name, initial, &bytes, entry, settings)?;
                    return Ok(());
                }
                Err(skip) => skip,
            };
            notes::warn(skip.warning(name));
            // A changed note keeps its previous entry until a later run reads it cleanly.
            if matches!(skip, Skip::Changed) {
                counts.skipped += 1;
                return Ok(());
            }
            counts.skipped += usize::from(matches!(skip, Skip::Unreadable(_) | Skip::HardLinked));
            if let Some(note) = old {
                gone_words = gone_words || !old_words(db, note.id)?.is_empty();
                remove(db, note.id)?;
                counts.removed += 1;
            }
            Ok(())
        })?;
        counts.skipped += skips.notes;
        counts.skipped_folders = skips.folders;
        // Notes under a folder that changed during the walk keep their entries.
        known.retain(|path, _| !skips.keeps(path));
        counts.removed += known.len();
        for note in known.into_values() {
            gone_words = gone_words || !old_words(db, note.id)?.is_empty();
            remove(db, note.id)?;
        }
        if gone_words {
            // FTS5 keeps the words of deleted passages until it merges its segments.
            db.execute_batch("INSERT INTO search_text(search_text) VALUES ('optimize')")?;
        }
        // Until VACUUM succeeds, the index stays marked for another rebuild.
        let mark = if compacting {
            COMPACTING
        } else {
            REDACTION_VERSION
        };
        if metadata(db, "redaction")?.as_deref() != Some(mark) {
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('redaction', ?)",
                [mark],
            )?;
        }
        db.execute_batch(UNREDACTED_WRITES)?;
        if rebuild
            || counts.added + counts.updated + counts.removed != 0
            || metadata(db, "indexed_at")?.is_none()
        {
            let now = Utc::now().to_rfc3339_opts(SecondsFormat::Micros, false);
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)",
                [now],
            )?;
        }
        counts.notes = db.query_row("SELECT count(*) FROM notes", [], |row| row.get(0))?;
        counts.chunks = db.query_row("SELECT count(*) FROM chunks", [], |row| row.get(0))?;
        Ok((counts, compacting))
    })?;
    if compacting {
        compact(settings)?;
    }
    Ok(counts)
}

/// Rewrite the index file with VACUUM, so no freed page or leftover fragment keeps old text.
#[cfg(unix)]
fn compact(settings: &Settings) -> Result<()> {
    let db = Connection::open_with_flags(&settings.database, OpenFlags::SQLITE_OPEN_READ_WRITE)?;
    db.busy_timeout(Duration::from_secs(30))?;
    db.pragma_update(None, "secure_delete", true)?;
    if let Err(error) = db.execute_batch("VACUUM") {
        // The mark still says COMPACTING, so the next index run redoes the rebuild and tries again.
        bail!(
            "could not compact the index ({error}); run brain index again to finish removing old text"
        );
    }
    // Only now is the old text gone. If an older tool wrote in the meantime, its trigger removed
    // the mark, and this leaves the index unmarked.
    db.execute(
        "UPDATE meta SET value = ? WHERE key = 'redaction' AND value = ?",
        [REDACTION_VERSION, COMPACTING],
    )?;
    Ok(())
}

#[derive(Serialize)]
pub struct Stats {
    pub notes: i64,
    pub chunks: i64,
    pub decisions: i64,
    pub links: i64,
    pub newest_note: Option<String>,
    pub indexed_at: Option<String>,
    pub embeddings: EmbeddingStatus,
}

#[derive(Serialize)]
pub struct EmbeddingStatus {
    pub model: &'static str,
    pub embedded: i64,
    pub pending: i64,
}

pub fn stats(db: &Connection) -> Result<Stats> {
    const MODEL: &str = "mixedbread-ai/mxbai-edge-colbert-v0-32m";
    Ok(db.query_row(
        "SELECT (SELECT count(*) FROM notes), count(*),
           count(*) FILTER (WHERE decision = 1), (SELECT count(*) FROM links),
           max(date), (SELECT value FROM meta WHERE key = 'indexed_at'),
           (SELECT count(*) FROM vectors WHERE model = ?)
         FROM chunks",
        [MODEL],
        |row| {
            let chunks: i64 = row.get(1)?;
            let embedded: i64 = row.get(6)?;
            Ok(Stats {
                notes: row.get(0)?,
                chunks,
                decisions: row.get(2)?,
                links: row.get(3)?,
                newest_note: row.get(4)?,
                indexed_at: row.get(5)?,
                embeddings: EmbeddingStatus {
                    model: MODEL,
                    embedded,
                    pending: chunks - embedded,
                },
            })
        },
    )?)
}
