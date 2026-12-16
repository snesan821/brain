use std::{
    fs::{self, File},
    io::{self, BufRead, BufReader, Read, Seek, SeekFrom},
    path::{Path, PathBuf},
    sync::Barrier,
    thread,
    time::{Duration, Instant},
};

use anyhow::{Context, Result, ensure};
use brain_notes_cli::{
    fast::{Builder, Keyword, Lexical, Ranked},
    vector::{DIM, Encoder, Fusion, Hybrid, Neighbors, SEARCH_EXPANSION, VECTOR_FILE},
};
use clap::{Parser, Subcommand};
use rayon::prelude::*;
use serde::{Deserialize, Serialize};
use serde_json::json;
use tantivy::Index;

#[derive(Parser)]
struct Args {
    #[command(subcommand)]
    command: Task,
}

#[derive(Subcommand)]
enum Task {
    Keyword {
        input: PathBuf,
        index: PathBuf,
    },
    /// Compare warm BM25 IDs and exact score bits at retrieval and hybrid pool depths.
    VerifyScores {
        index: PathBuf,
        queries: PathBuf,
        #[arg(long)]
        prune_bm25: bool,
        #[arg(long)]
        simd_scores: bool,
        /// Write the ordered top 11 document IDs per query.
        #[arg(long)]
        rankings: Option<PathBuf>,
        /// Compare top-11 IDs and bits with a reference that returns every match.
        #[arg(long)]
        full_depth: bool,
    },
    /// Replay one scored BM25 query at a time, preserving ordered IDs and f32 score bits.
    ScoredReplay {
        index: PathBuf,
        queries: PathBuf,
        #[arg(long, default_value_t = 11, value_parser = clap::value_parser!(u16).range(1..=1000))]
        limit: u16,
        #[arg(long)]
        simd_scores: bool,
        #[arg(long)]
        prune_bm25: bool,
        /// Warm the reader, then time one complete pass under the host load gate.
        #[arg(long)]
        timing: bool,
    },
    Vectors {
        snapshot: PathBuf,
        ids: PathBuf,
        index: PathBuf,
        #[arg(long, default_value_t = 4)]
        threads: usize,
    },
    Recall {
        model: PathBuf,
    },
    Search {
        index: PathBuf,
        queries: PathBuf,
        #[arg(long)]
        model: Option<PathBuf>,
        #[arg(long, default_value_t = 11)]
        limit: usize,
        #[arg(long, default_value_t = Fusion::default().candidates)]
        candidates: usize,
        #[arg(long, default_value_t = Fusion::default().dense_weight)]
        dense_weight: f32,
        #[arg(long, default_value_t = Fusion::default().rank_weight)]
        rank_weight: f32,
        #[arg(long, default_value_t = SEARCH_EXPANSION)]
        expansion: usize,
        #[arg(long, default_value_t = Lexical::default().candidates)]
        keyword_pool: usize,
        #[arg(long, default_value_t = Lexical::default().phrase_weight)]
        phrase_weight: f32,
        #[arg(long)]
        timing: bool,
        #[arg(long)]
        throughput: bool,
    },
}

#[derive(Deserialize)]
#[serde(untagged)]
enum Id {
    Number(u64),
    Text(String),
}

impl Id {
    fn value(self) -> Result<u64> {
        match self {
            Self::Number(value) => Ok(value),
            Self::Text(text) => Ok(text.parse()?),
        }
    }
}

#[derive(Deserialize)]
struct Passage {
    #[serde(rename = "_id")]
    id: Id,
    #[serde(default)]
    title: String,
    text: String,
}

fn prepare_keyword(input: &Path, index: &Path) -> Result<()> {
    fs::create_dir_all(index)?;
    let builder = Builder::create(index)?;
    for raw in BufReader::new(File::open(input)?).lines() {
        let row: Passage = serde_json::from_str(&raw?)?;
        let text = format!("{} {}", row.title, row.text);
        builder.add(row.id.value()?, text.trim())?;
    }
    builder.commit()
}

fn verify_scores(
    index: &Path,
    queries: &Path,
    prune: bool,
    simd: bool,
    rankings: Option<&Path>,
    full_depth: bool,
) -> Result<()> {
    let queries: Vec<String> = serde_json::from_reader(BufReader::new(File::open(queries)?))?;
    let reference = Keyword::open(index)?;
    let scored = Keyword::open_scored_bm25(index)?.with_simd_scores(simd && !prune);
    let pruned = prune
        .then(|| Keyword::open_pruned_bm25(index).map(|reader| reader.with_simd_scores(simd)))
        .transpose()?;
    let full_pool = if full_depth {
        // With room for every document, the reference collector never raises its cutoff.
        let segments = Index::open_in_dir(index)?.searchable_segment_metas()?;
        Some(
            segments
                .iter()
                .map(|segment| segment.max_doc() as usize)
                .sum::<usize>(),
        )
    } else {
        None
    };
    let mut full_ids = 0;
    let mut full_bits = 0;
    let mut ranks = Vec::new();
    let limits = [11, Fusion::default().candidates];
    for (i, query) in queries.iter().enumerate() {
        for limit in limits {
            let expected = reference.search_with(query, limit, Lexical::BM25)?;
            let actual = scored.search_with(query, limit, Lexical::BM25)?;
            let bits = |hit: &Ranked| (hit.id, hit.score.to_bits());
            ensure!(
                actual.iter().map(bits).eq(expected.iter().map(bits)),
                "Scored BM25 IDs or score bits differ for query {} at depth {limit}",
                i + 1
            );
            if let Some(pruned) = &pruned {
                let candidate = pruned.search_with(query, limit, Lexical::BM25)?;
                ensure!(
                    candidate.iter().map(bits).eq(actual.iter().map(bits)),
                    "Pruned BM25 IDs or score bits differ for query {} at depth {limit}",
                    i + 1
                );
            }
            if limit == 11 {
                if let Some(pool) = full_pool {
                    let exhaustive = reference.search_with(query, pool, Lexical::BM25)?;
                    let top = exhaustive.iter().take(limit);
                    full_ids +=
                        usize::from(actual.iter().map(|h| h.id).eq(top.clone().map(|h| h.id)));
                    full_bits += usize::from(actual.iter().map(bits).eq(top.map(bits)));
                }
                if rankings.is_some() {
                    ranks.push(actual.into_iter().map(|hit| hit.id).collect::<Vec<_>>());
                }
            }
        }
    }
    if let Some(path) = rankings {
        serde_json::to_writer(File::create(path)?, &ranks)?;
    }
    let mut result = json!({"identical_queries": queries.len(), "limits": limits, "pruned": prune, "simd_scores": simd});
    if let Some(pool) = full_pool {
        result["full_depth"] = json!({
            "pool": pool,
            "same_top_11_ids": full_ids,
            "same_top_11_ids_and_bits": full_bits,
        });
    }
    println!("{result}");
    Ok(())
}

#[derive(Deserialize)]
struct Header {
    format: u32,
    dim: usize,
    count: usize,
    revision: String,
}

fn prepare_vectors(snapshot: &Path, ids: &Path, index: &Path, threads: usize) -> Result<()> {
    ensure!(
        (1..=16).contains(&threads),
        "build threads must be between 1 and 16"
    );
    const HEADER_BYTES: usize = 1024;
    let mut file = BufReader::new(File::open(snapshot)?);
    let mut header = [0; HEADER_BYTES];
    file.read_exact(&mut header)?;
    let header: Header = serde_json::from_slice(&header)?;
    ensure!(
        header.format == 1
            && header.dim == DIM
            && header.revision == "bf8b056651a2c21b8d2565580b8569da283cab23",
        "unexpected Potion snapshot format"
    );
    let count = header.count;
    let ids = fs::read(ids)?;
    ensure!(
        ids.len() == count * 8,
        "passage ID count differs from snapshot"
    );
    ensure!(
        file.get_ref().metadata()?.len() == (HEADER_BYTES + count * (40 + DIM * 4)) as u64,
        "vector snapshot size differs from header"
    );
    file.seek(SeekFrom::Start((HEADER_BYTES + count * 40) as u64))?;
    let neighbors = Neighbors::create(count, threads)?;
    let pool = rayon::ThreadPoolBuilder::new()
        .num_threads(threads)
        .build()?;
    let mut data = vec![0; 256 * DIM * 4];
    for group in ids.chunks(256 * 8) {
        let data = &mut data[..group.len() / 8 * DIM * 4];
        file.read_exact(data)?;
        pool.install(|| {
            group
                .par_chunks_exact(8)
                .zip(data.par_chunks_exact(DIM * 4))
                .try_for_each(|(id, vector)| {
                    let id = u64::from_le_bytes(id.try_into().unwrap());
                    let vector = std::array::from_fn(|i| {
                        f32::from_le_bytes(vector[i * 4..i * 4 + 4].try_into().unwrap())
                    });
                    neighbors.add(id, &vector).map(|_| ())
                })
        })?;
    }
    neighbors.save(&index.join(VECTOR_FILE))
}

type Load = [f64; 3];

fn load_below_limit() -> Result<Load> {
    let raw = fs::read_to_string("/proc/loadavg")?;
    let mut values = raw.split_whitespace();
    let mut load = [0.0; 3];
    for value in &mut load {
        *value = values.next().context("incomplete load average")?.parse()?;
    }
    ensure!(load[1] < 8.0, "five-minute load must be below 8: {load:?}");
    Ok(load)
}

#[derive(Serialize)]
struct Pass {
    before: Load,
    after: Load,
    milliseconds: Vec<f64>,
}

fn timed_pass(queries: &[String], search: impl Fn(&str) -> Result<Vec<Ranked>>) -> Result<Pass> {
    let before = load_below_limit()?;
    let mut milliseconds = Vec::with_capacity(queries.len());
    for (i, text) in queries.iter().enumerate() {
        if i % 64 == 0 {
            load_below_limit()?;
        }
        let start = Instant::now();
        let hits = search(text)?;
        milliseconds.push(start.elapsed().as_secs_f64() * 1_000.0);
        std::hint::black_box(hits);
    }
    Ok(Pass {
        before,
        after: load_below_limit()?,
        milliseconds,
    })
}

#[derive(Serialize)]
struct Throughput {
    before: Load,
    after: Load,
    qps: f64,
}

fn throughput(
    queries: &[String],
    search: &(impl Fn(&str) -> Result<Vec<Ranked>> + Sync),
) -> Result<Throughput> {
    const WORKERS: usize = 8;
    const SECONDS: f64 = 15.0;
    let before = load_below_limit()?;
    let ready = Barrier::new(WORKERS + 1);
    let start = std::sync::OnceLock::new();
    let total = thread::scope(|scope| -> Result<usize> {
        let workers: Vec<_> = (0..WORKERS)
            .map(|worker| {
                let ready = &ready;
                let start = &start;
                scope.spawn(move || -> Result<usize> {
                    ready.wait();
                    let start: Instant = *start.get().unwrap();
                    let mut count = 0;
                    while start.elapsed().as_secs_f64() < SECONDS {
                        let offset = queries.len() * worker / WORKERS;
                        std::hint::black_box(search(&queries[(offset + count) % queries.len()])?);
                        count += 1;
                    }
                    Ok(count)
                })
            })
            .collect();
        start.set(Instant::now()).unwrap();
        ready.wait();
        workers
            .into_iter()
            .map(|worker| worker.join().expect("search worker panicked"))
            .sum()
    })?;
    ensure!(
        start.get().unwrap().elapsed() >= Duration::from_secs_f64(SECONDS),
        "short throughput sample"
    );
    Ok(Throughput {
        before,
        after: load_below_limit()?,
        qps: total as f64 / SECONDS,
    })
}

fn search_run(
    queries: Vec<String>,
    search: impl Fn(&str) -> Result<Vec<Ranked>> + Sync,
    timing: bool,
    measure_throughput: bool,
) -> Result<()> {
    ensure!(!queries.is_empty(), "query list is empty");
    let before = timing.then(load_below_limit).transpose()?;
    let ranked = queries
        .iter()
        .enumerate()
        .map(|(i, text)| {
            if timing && i % 64 == 0 {
                load_below_limit()?;
            }
            Ok(search(text)?
                .into_iter()
                .map(|hit| hit.id)
                .collect::<Vec<_>>())
        })
        .collect::<Result<Vec<_>>>()?;
    let after = timing.then(load_below_limit).transpose()?;
    let runs = if timing {
        (0..3)
            .map(|_| timed_pass(&queries, &search))
            .collect::<Result<Vec<_>>>()?
    } else {
        Vec::new()
    };
    let mut qps = Vec::new();
    let mut throughput_error = None;
    if measure_throughput {
        for _ in 0..3 {
            match throughput(&queries, &search) {
                Ok(run) => qps.push(run),
                Err(error) => {
                    throughput_error = Some(error.to_string());
                    break;
                }
            }
        }
    }
    serde_json::to_writer(
        io::stdout().lock(),
        &json!({
            "ranked": ranked, "runs": runs, "warm_load": [before, after], "throughput": qps,
            "throughput_error": throughput_error,
        }),
    )?;
    Ok(())
}

#[derive(Deserialize)]
struct History {
    passages: Vec<Passage>,
    queries: Vec<String>,
}

fn recall(model: &Path) -> Result<()> {
    use std::io::Write;

    let encoder = Encoder::open(model)?;
    let mut output = io::BufWriter::new(io::stdout().lock());
    for line in io::stdin().lock().lines() {
        let history: History = serde_json::from_str(&line?)?;
        let workspace = tempfile::tempdir()?;
        let builder = Builder::create(workspace.path())?;
        let neighbors = Neighbors::create(history.passages.len(), 1)?;
        for passage in history.passages {
            let id = passage.id.value()?;
            builder.add(id, &passage.text)?;
            neighbors.add(id, &encoder.encode(&passage.text)?)?;
        }
        builder.commit()?;
        neighbors.save(&workspace.path().join(VECTOR_FILE))?;
        let neighbors = Neighbors::open(&workspace.path().join(VECTOR_FILE), SEARCH_EXPANSION)?;
        let keyword = Keyword::open(workspace.path())?;
        let hybrid = Hybrid {
            keyword: &keyword,
            encoder: &encoder,
            neighbors: &neighbors,
        };
        let ids = |hits: Vec<Ranked>| hits.into_iter().map(|hit| hit.id).collect::<Vec<_>>();
        let ranks = history
            .queries
            .iter()
            .map(|query| {
                Ok([
                    ids(keyword.search(query, 15)?),
                    ids(hybrid.search(query, 15, Fusion::default())?),
                ])
            })
            .collect::<Result<Vec<_>>>()?;
        serde_json::to_writer(&mut output, &ranks)?;
        writeln!(output)?;
        output.flush()?;
    }
    Ok(())
}

fn main() -> Result<()> {
    match Args::parse().command {
        Task::VerifyScores {
            index,
            queries,
            prune_bm25,
            simd_scores,
            rankings,
            full_depth,
        } => verify_scores(
            &index,
            &queries,
            prune_bm25,
            simd_scores,
            rankings.as_deref(),
            full_depth,
        ),
        Task::ScoredReplay {
            index,
            queries,
            limit,
            timing,
            prune_bm25,
            simd_scores,
        } => {
            let queries: Vec<String> =
                serde_json::from_reader(BufReader::new(File::open(queries)?))?;
            ensure!(!queries.is_empty(), "empty query list");
            let keyword = if prune_bm25 {
                Keyword::open_pruned_bm25(&index)
            } else {
                Keyword::open_scored_bm25(&index)
            }?
            .with_simd_scores(simd_scores);
            let search = |text: &str| keyword.search_with(text, usize::from(limit), Lexical::BM25);
            let hits = queries
                .iter()
                .map(|text| {
                    Ok(search(text)?
                        .into_iter()
                        .map(|hit| (hit.id, hit.score.to_bits()))
                        .collect::<Vec<_>>())
                })
                .collect::<Result<Vec<_>>>()?;
            let pass = timing.then(|| timed_pass(&queries, search)).transpose()?;
            serde_json::to_writer(io::stdout().lock(), &json!({ "hits": hits, "pass": pass }))?;
            Ok(())
        }
        Task::Recall { model } => recall(&model),
        Task::Keyword { input, index } => prepare_keyword(&input, &index),
        Task::Vectors {
            snapshot,
            ids,
            index,
            threads,
        } => prepare_vectors(&snapshot, &ids, &index, threads),
        Task::Search {
            index,
            queries,
            model,
            limit,
            candidates,
            dense_weight,
            rank_weight,
            expansion,
            keyword_pool,
            phrase_weight,
            timing,
            throughput,
        } => {
            let queries = serde_json::from_reader(BufReader::new(File::open(queries)?))?;
            let keyword = Keyword::open(&index)?;
            if let Some(model) = model {
                let encoder = Encoder::open(&model)?;
                let neighbors = Neighbors::open(&index.join(VECTOR_FILE), expansion)?;
                let engine = Hybrid {
                    keyword: &keyword,
                    encoder: &encoder,
                    neighbors: &neighbors,
                };
                let config = Fusion {
                    candidates,
                    dense_weight,
                    rank_weight,
                };
                search_run(
                    queries,
                    |text| engine.search(text, limit, config),
                    timing,
                    throughput,
                )
            } else {
                let config = Lexical {
                    candidates: keyword_pool,
                    phrase_weight,
                };
                search_run(
                    queries,
                    |text| keyword.search_with(text, limit, config),
                    timing,
                    throughput,
                )
            }
        }
    }
}
