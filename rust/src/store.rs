use std::{
    collections::HashMap,
    fs::{self, Metadata, OpenOptions},
    io,
    path::Path,
    time::Duration,
};

#[cfg(unix)]
use std::os::unix::fs::{DirBuilderExt, MetadataExt, OpenOptionsExt, PermissionsExt};

use anyhow::{Result, bail};
use chrono::{SecondsFormat, Utc};
use rusqlite::{Connection, OpenFlags, OptionalExtension, TransactionBehavior, params};
use serde::Serialize;

use crate::{markdown, settings::Settings};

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
    let parent = path.parent().unwrap();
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

pub fn database<T>(
    settings: &Settings,
    create: bool,
    run: impl FnOnce(&Connection) -> Result<T>,
) -> Result<T> {
    if create {
        prepare_file(settings)?;
    } else if !settings.database.is_file() {
        bail!("index missing; run brain index for this corpus");
    }
    let flags = if create {
        OpenFlags::SQLITE_OPEN_READ_WRITE
    } else {
        OpenFlags::SQLITE_OPEN_READ_ONLY
    };
    let mut db = Connection::open_with_flags(&settings.database, flags)?;
    db.busy_timeout(Duration::from_secs(30))?;
    db.pragma_update(None, "foreign_keys", true)?;
    let tx = db.transaction_with_behavior(if create {
        TransactionBehavior::Immediate
    } else {
        TransactionBehavior::Deferred
    })?;
    let corpus = settings.corpus.to_string_lossy();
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
        tx.execute("INSERT INTO meta VALUES ('corpus', ?)", [corpus.as_ref()])?;
    } else if version != SCHEMA_VERSION {
        bail!("unsupported index format; choose a new database and run brain index");
    }
    if metadata(&tx, "corpus")?.as_deref() != Some(corpus.as_ref()) {
        bail!("database belongs to a different corpus; choose a separate database");
    }
    let result = run(&tx)?;
    tx.commit()?;
    Ok(result)
}

fn metadata(db: &Connection, key: &str) -> rusqlite::Result<Option<String>> {
    db.query_row("SELECT value FROM meta WHERE key = ?", [key], |row| {
        row.get(0)
    })
    .optional()
}

fn warn(message: impl std::fmt::Display) {
    eprintln!("brain: warning: {message}");
}

fn note_extension(path: &Path) -> bool {
    path.extension()
        .is_some_and(|ext| ext.eq_ignore_ascii_case("md") || ext.eq_ignore_ascii_case("markdown"))
}

fn walk(
    folder: &Path,
    root: &Path,
    visit: &mut impl FnMut(&Path, &str, &Metadata) -> Result<()>,
) -> Result<()> {
    let entries =
        match fs::read_dir(folder).and_then(|entries| entries.collect::<io::Result<Vec<_>>>()) {
            Ok(entries) => entries,
            Err(error) => {
                warn(format_args!(
                    "skipping unreadable folder {folder:?}: {error}"
                ));
                return Ok(());
            }
        };
    let mut entries = entries;
    entries.sort_by_cached_key(|entry| entry.file_name());
    let mut folders = Vec::new();
    for entry in entries {
        let path = entry.path();
        let attrs = match entry.metadata() {
            Ok(attrs) => attrs,
            Err(error) if error.kind() == io::ErrorKind::NotFound => continue,
            Err(error) => {
                warn(format_args!("skipping unreadable note {path:?}: {error}"));
                continue;
            }
        };
        let name = entry.file_name();
        if attrs.is_dir() && name != ".git" {
            if name.to_str().is_some() {
                folders.push(path);
            } else {
                warn(format_args!(
                    "skipping folder with a non-UTF-8 name: {name:?}"
                ));
            }
        } else if attrs.is_file() && note_extension(&path) {
            if let Some(name) = path.strip_prefix(root)?.to_str() {
                #[cfg(windows)]
                let name = &name.replace('\\', "/");
                visit(&path, name, &attrs)?;
            } else {
                warn(format_args!(
                    "skipping note with a non-UTF-8 name: {name:?}"
                ));
            }
        }
    }
    for path in folders {
        walk(&path, root, visit)?;
    }
    Ok(())
}

#[derive(PartialEq, Eq)]
struct Fingerprint {
    mtime: i64,
    ctime: i64,
    size: i64,
}

#[cfg(unix)]
fn fingerprint(attrs: &Metadata) -> Fingerprint {
    Fingerprint {
        mtime: attrs.mtime() * 1_000_000_000 + attrs.mtime_nsec(),
        ctime: attrs.ctime() * 1_000_000_000 + attrs.ctime_nsec(),
        size: attrs.len() as i64,
    }
}

#[cfg(windows)]
fn fingerprint(attrs: &Metadata) -> Fingerprint {
    use std::os::windows::fs::MetadataExt;

    fn epoch_ns(filetime: u64) -> i64 {
        (filetime as i64 - 116_444_736_000_000_000) * 100
    }

    Fingerprint {
        mtime: epoch_ns(attrs.last_write_time()),
        ctime: epoch_ns(attrs.creation_time()),
        size: attrs.len() as i64,
    }
}

struct Note {
    id: i64,
    fingerprint: Fingerprint,
}

fn remove(db: &Connection, note: i64) -> rusqlite::Result<()> {
    db.prepare_cached(
        "DELETE FROM search_text WHERE rowid IN (SELECT id FROM chunks WHERE note = ?)",
    )?
    .execute([note])?;
    db.prepare_cached("DELETE FROM notes WHERE id = ?")?
        .execute([note])?;
    Ok(())
}

fn add(
    db: &Connection,
    name: &str,
    attrs: Fingerprint,
    bytes: &[u8],
    filename: &str,
) -> Result<()> {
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
    markdown::parse(
        text,
        markdown::date_in(filename),
        |passage| {
            let date = passage.date.map(|date| date.to_string());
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
    Ok(())
}

#[derive(Default, Serialize)]
pub struct IndexCounts {
    pub added: usize,
    pub updated: usize,
    pub removed: usize,
    pub unchanged: usize,
    pub notes: usize,
    pub chunks: i64,
}

pub fn index(settings: &Settings) -> Result<IndexCounts> {
    if !settings.corpus.is_dir() {
        bail!("corpus directory does not exist");
    }
    database(settings, true, |db| {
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
        walk(
            &settings.corpus,
            &settings.corpus,
            &mut |path, name, attrs| {
                let old = known.remove(name);
                let initial = fingerprint(attrs);
                if old.as_ref().is_some_and(|note| note.fingerprint == initial) {
                    counts.unchanged += 1;
                    return Ok(());
                }
                if let Some(note) = &old {
                    remove(db, note.id)?;
                }
                let bytes = match fs::read(path)
                    .and_then(|bytes| Ok((bytes, fs::symlink_metadata(path)?)))
                {
                    Ok((bytes, after)) if fingerprint(&after) == initial => bytes,
                    Ok(_) => bail!("note changed during indexing; retry: {name}"),
                    Err(error) if error.kind() == io::ErrorKind::NotFound => {
                        return Err(error.into());
                    }
                    Err(error) => {
                        warn(format_args!("skipping unreadable note '{name}': {error}"));
                        counts.removed += usize::from(old.is_some());
                        return Ok(());
                    }
                };
                add(
                    db,
                    name,
                    initial,
                    &bytes,
                    path.file_name().unwrap().to_str().unwrap(),
                )?;
                if old.is_some() {
                    counts.updated += 1;
                } else {
                    counts.added += 1;
                }
                Ok(())
            },
        )?;
        counts.removed += known.len();
        for note in known.into_values() {
            remove(db, note.id)?;
        }
        if counts.added + counts.updated + counts.removed != 0
            || metadata(db, "indexed_at")?.is_none()
        {
            let now = Utc::now().to_rfc3339_opts(SecondsFormat::Micros, false);
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES ('indexed_at', ?)",
                [now],
            )?;
        }
        counts.notes = counts.added + counts.updated + counts.unchanged;
        counts.chunks = db.query_row("SELECT count(*) FROM chunks", [], |row| row.get(0))?;
        Ok(counts)
    })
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
    const MODEL: &str = "BAAI/bge-small-en-v1.5";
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
