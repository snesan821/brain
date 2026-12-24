use std::{
    fs,
    path::{Path, PathBuf},
};

use anyhow::{Context, Result, ensure};
use brain_notes_cli::{
    fast::{Builder, Keyword, Ranked, build_scored_bm25, has_mapped_rerank, has_scored_bm25},
    vector::{Encoder, Fusion, Hybrid, Neighbors, SEARCH_EXPANSION, VECTOR_FILE},
};
use rusqlite::Connection;
use serde::Serialize;
use sha2::{Digest, Sha256};
#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;

use crate::{
    search::{self, Hit},
    settings::Settings,
    store,
};

const RANDOM_BYTES: usize = 12;

const INVALIDATE: &str = "
    CREATE TRIGGER IF NOT EXISTS brain_fast_insert AFTER INSERT ON chunks BEGIN
        DELETE FROM meta WHERE key = 'fast_ready';
    END;
    CREATE TRIGGER IF NOT EXISTS brain_fast_update AFTER UPDATE ON chunks BEGIN
        DELETE FROM meta WHERE key = 'fast_ready';
    END;
    CREATE TRIGGER IF NOT EXISTS brain_fast_delete AFTER DELETE ON chunks BEGIN
        DELETE FROM meta WHERE key = 'fast_ready';
    END;
";

fn prefix(database: &Path) -> Result<String> {
    let name = database.file_name().context("database has no file name")?;
    let digest = format!("{:x}", Sha256::digest(name.as_encoded_bytes()));
    Ok(format!(".brain-fast-{}-", &digest[..16]))
}

fn directory(database: &Path, name: &str) -> Result<PathBuf> {
    let prefix = prefix(database)?;
    let suffix = name
        .strip_prefix(&prefix)
        .context("invalid search snapshot name")?;
    ensure!(
        suffix.len() == RANDOM_BYTES && suffix.bytes().all(|byte| byte.is_ascii_alphanumeric()),
        "invalid search snapshot name"
    );
    Ok(database.with_file_name(name))
}

#[derive(Serialize)]
pub struct Embedded {
    model: &'static str,
    embedded: usize,
    pending: usize,
    added: usize,
}

pub fn build(settings: &Settings, model: Option<&Path>, scored_bm25: bool) -> Result<Embedded> {
    ensure!(
        settings.database.is_file(),
        "index missing; run brain index for this corpus"
    );
    let prefix = prefix(&settings.database)?;
    let parent = settings
        .database
        .parent()
        .context("database has no parent")?;
    let (counts, published) = store::database(settings, store::Open::Update, |db| {
        ensure!(
            store::metadata(db, "indexed_at")?.is_some(),
            "run brain index first"
        );
        ensure!(
            store::is_redacted(db)?,
            "run brain index to scrub the index before building a snapshot"
        );
        db.execute_batch(INVALIDATE)?;
        let previous = store::metadata(db, "fast_snapshot")?;
        let ready = store::metadata(db, "fast_ready")?;
        let count: i64 = db.query_row("SELECT count(*) FROM chunks", [], |row| row.get(0))?;
        let count = usize::try_from(count)?;
        let existing = previous
            .as_deref()
            .and_then(|name| directory(&settings.database, name).ok())
            .filter(|path| path.join("meta.json").is_file());
        let graph = existing
            .as_ref()
            .filter(|_| ready.as_deref() == Some("hybrid"))
            .map(|path| path.join(VECTOR_FILE))
            .filter(|path| path.is_file());
        let existing_embedded =
            store::metadata(db, "fast_embedded")?.map_or(Ok(0), |value| value.parse())?;
        if existing
            .as_deref()
            .is_some_and(|path| has_mapped_rerank(path) && Keyword::open(path).is_ok())
            && (!scored_bm25 || existing.as_deref().is_some_and(has_scored_bm25))
            && (model.is_none() && ready.is_some() || graph.is_some())
        {
            let embedded = existing_embedded;
            return Ok((
                Embedded {
                    model: brain_notes_cli::vector::MODEL,
                    embedded,
                    pending: count - embedded,
                    added: 0,
                },
                None,
            ));
        }

        let mut stage = tempfile::Builder::new();
        stage.prefix(&prefix).rand_bytes(RANDOM_BYTES);
        #[cfg(unix)]
        stage.permissions(fs::Permissions::from_mode(0o700));
        let staging = stage.tempdir_in(parent)?;
        let keyword = Builder::create(staging.path())?;
        let semantic = model
            .map(|path| -> Result<_> { Ok((Encoder::open(path)?, Neighbors::create(count, 1)?)) })
            .transpose()?;
        let mut statement = db.prepare("SELECT id, text FROM chunks ORDER BY id")?;
        let mut rows = statement.query([])?;
        let preserve_graph = model.is_none() && graph.is_some();
        let mut embedded = if preserve_graph { existing_embedded } else { 0 };
        while let Some(row) = rows.next()? {
            let id = u64::try_from(row.get::<_, i64>(0)?)?;
            let text = row.get_ref(1)?.as_str()?;
            keyword.add(id, text)?;
            if let Some((encoder, neighbors)) = &semantic {
                embedded += usize::from(neighbors.add(id, &encoder.encode(text)?)?);
            }
        }
        keyword.commit()?;
        if scored_bm25 {
            build_scored_bm25(staging.path())?;
        }
        if let Some((_, neighbors)) = semantic {
            neighbors.save(&staging.path().join(VECTOR_FILE))?;
        } else if let Some(graph) = &graph {
            let destination = staging.path().join(VECTOR_FILE);
            if fs::hard_link(graph, &destination).is_err() {
                fs::copy(graph, &destination)?;
            }
        }

        let name = staging
            .path()
            .file_name()
            .and_then(|name| name.to_str())
            .context("search snapshot has no UTF-8 file name")?;
        let ready = if model.is_some() || preserve_graph {
            "hybrid"
        } else {
            "keyword"
        };
        db.execute(
            "INSERT OR REPLACE INTO meta VALUES
                ('fast_snapshot', ?), ('fast_ready', ?), ('fast_embedded', ?)",
            [name, ready, &embedded.to_string()],
        )?;
        Ok((
            Embedded {
                model: brain_notes_cli::vector::MODEL,
                embedded,
                pending: count - embedded,
                added: if preserve_graph { 0 } else { embedded },
            },
            Some((staging, previous)),
        ))
    })?;

    if let Some((staging, previous)) = published {
        let _ = staging.keep();
        if let Some(previous) = previous
            && let Ok(path) = directory(&settings.database, &previous)
        {
            // Readers that already opened a snapshot retain their file mappings.
            if let Err(error) = fs::remove_dir_all(path)
                && error.kind() != std::io::ErrorKind::NotFound
            {
                eprintln!("brain: could not remove previous search snapshot: {error}");
            }
        }
    }
    Ok(counts)
}

#[cfg(unix)]
pub fn discard_unredacted(db: &Connection, settings: &Settings) -> Result<()> {
    // A run that was killed leaves its half-built snapshot behind, so this takes every one of this
    // index. The caller holds the index's write lock, under which snapshots are built.
    let parent = settings
        .database
        .parent()
        .context("database has no parent")?;
    for entry in fs::read_dir(parent)? {
        let entry = entry?;
        if let Some(name) = entry.file_name().to_str()
            && let Ok(path) = directory(&settings.database, name)
            && entry.file_type()?.is_dir()
            && let Err(error) = fs::remove_dir_all(path)
            && error.kind() != std::io::ErrorKind::NotFound
        {
            return Err(error).context("could not remove the old search snapshot");
        }
    }
    db.execute(
        "DELETE FROM meta WHERE key IN ('fast_snapshot', 'fast_ready', 'fast_embedded')",
        [],
    )?;
    Ok(())
}

fn current_directory(
    db: &Connection,
    settings: &Settings,
    hybrid: bool,
) -> Result<Option<PathBuf>> {
    if !store::is_redacted(db)? {
        return Ok(None);
    }
    let ready = store::metadata(db, "fast_ready")?;
    if ready.is_none() || (hybrid && ready.as_deref() != Some("hybrid")) {
        return Ok(None);
    }
    Ok(store::metadata(db, "fast_snapshot")?
        .and_then(|name| directory(&settings.database, &name).ok()))
}

pub fn search_default(
    db: &Connection,
    settings: &Settings,
    query: &str,
    limit: usize,
) -> Result<Option<Vec<Hit>>> {
    let Some(directory) = current_directory(db, settings, false)? else {
        return Ok(None);
    };
    let Ok(ranking) = Keyword::open(&directory).and_then(|keyword| keyword.search(query, limit))
    else {
        return Ok(None);
    };
    match search::materialize(db, ranking) {
        Err(error)
            if matches!(
                error.downcast_ref::<rusqlite::Error>(),
                Some(rusqlite::Error::QueryReturnedNoRows)
            ) =>
        {
            Ok(None)
        }
        result => result.map(Some),
    }
}

#[allow(clippy::too_many_arguments)]
pub fn search(
    db: &Connection,
    settings: &Settings,
    query: &str,
    limit: usize,
    model: Option<&Path>,
    scored_bm25: bool,
    prune_bm25: bool,
    simd_scores: bool,
) -> Result<Vec<Hit>> {
    let instruction = if model.is_some() {
        "hybrid index missing or stale; run brain embed --model-dir DIR"
    } else if scored_bm25 {
        "scored BM25 index missing or stale; run brain index --scored-bm25"
    } else {
        "fast index missing or stale; run brain index"
    };
    let directory = current_directory(db, settings, model.is_some())?.context(instruction)?;
    let keyword = if scored_bm25 {
        if prune_bm25 {
            Keyword::open_pruned_bm25(&directory)
        } else {
            Keyword::open_scored_bm25(&directory)
        }
        .context("could not open scored BM25 index; run brain index --scored-bm25")?
        .with_simd_scores(simd_scores)
    } else {
        Keyword::open(&directory).context(instruction)?
    };
    let ranked: Vec<Ranked> = if let Some(model) = model {
        let encoder = Encoder::open(model)?;
        let neighbors =
            Neighbors::open(&directory.join(VECTOR_FILE), SEARCH_EXPANSION).context(instruction)?;
        Hybrid {
            keyword: &keyword,
            encoder: &encoder,
            neighbors: &neighbors,
        }
        .search(query, limit, Fusion::default())?
    } else {
        keyword.search(query, limit)?
    };
    search::materialize(db, ranked)
}
