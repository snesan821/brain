use std::{
    collections::BTreeMap,
    fs::{self, File},
    io::{self, BufRead, BufReader, BufWriter, Write},
    path::{Path, PathBuf},
    sync::{Barrier, OnceLock},
    thread,
    time::Instant,
};

use anyhow::{Context, Result, ensure};
use brain_notes_cli::{
    fast::{Keyword, Lexical, Ranked, analyze, build_scored_bm25},
    vector::{Encoder, Fusion, Hybrid, Neighbors, SEARCH_EXPANSION, VECTOR_FILE},
};
use clap::{Parser, Subcommand, ValueEnum};
use serde::{Deserialize, Serialize};

#[derive(Parser)]
struct Args {
    #[command(subcommand)]
    task: Task,
}

#[derive(Clone, Copy, ValueEnum)]
enum Mode {
    Keyword,
    Bm25,
    Hybrid,
}

#[derive(Subcommand)]
enum Task {
    BuildScored {
        index: PathBuf,
    },
    Analyze {
        input: PathBuf,
        output: PathBuf,
        #[arg(long, default_value_t = usize::MAX)]
        token_limit: usize,
    },
    Profile {
        index: PathBuf,
        queries: PathBuf,
        temperature: PathBuf,
        #[arg(long, default_value_t = 11)]
        limit: usize,
        #[arg(long)]
        scored_bm25: bool,
        #[arg(long)]
        prune_bm25: bool,
        #[arg(long)]
        simd_scores: bool,
    },
    Search {
        mode: Mode,
        index: PathBuf,
        queries: PathBuf,
        temperature: PathBuf,
        #[arg(long)]
        model: Option<PathBuf>,
        #[arg(long, default_value_t = true, action = clap::ArgAction::Set)]
        remove_self: bool,
        #[arg(long, num_args = 1.., default_values_t = [10, 100])]
        cutoffs: Vec<usize>,
        #[arg(long)]
        scored_bm25: bool,
        #[arg(long)]
        prune_bm25: bool,
        #[arg(long)]
        simd_scores: bool,
    },
}

#[derive(Deserialize)]
struct Document {
    #[serde(rename = "_id")]
    id: serde_json::Value,
    #[serde(default)]
    title: String,
    text: String,
}

fn export(input: &Path, output: &Path, token_limit: usize) -> Result<()> {
    let mut output = BufWriter::new(File::create(output)?);
    for line in BufReader::new(File::open(input)?).lines() {
        let doc: Document = serde_json::from_str(&line?)?;
        let text = format!("{} {}", doc.title, doc.text);
        let terms = analyze(text.trim(), token_limit);
        serde_json::to_writer(&mut output, &(doc.id, terms))?;
        writeln!(output)?;
    }
    output.flush()?;
    Ok(())
}

#[derive(Serialize)]
struct Host {
    load: [f64; 3],
    temp_c: f64,
}

fn observe(temperature: &Path) -> Result<Host> {
    let load = fs::read_to_string("/proc/loadavg")?;
    let mut parts = load.split_whitespace();
    let mut values = [0.0; 3];
    for value in &mut values {
        *value = parts.next().context("incomplete loadavg")?.parse()?;
    }
    ensure!(
        values[1] < 8.0
            || std::env::var_os("BRAIN_BENCH_SHARED_HOST").as_deref() == Some("1".as_ref()),
        "five-minute load is at least 8: {values:?}"
    );
    let temp_c = fs::read_to_string(temperature)?.trim().parse::<f64>()? / 1000.0;
    Ok(Host {
        load: values,
        temp_c,
    })
}

#[derive(Serialize)]
struct Pass {
    clients: usize,
    before: Host,
    after: Host,
    seconds: f64,
    milliseconds: Vec<f64>,
}

#[derive(Serialize)]
struct Evaluation {
    k: usize,
    rankings: Vec<Vec<u64>>,
    passes: Vec<Pass>,
}

fn measure(
    queries: &[String],
    temperature: &Path,
    cutoffs: Vec<usize>,
    remove_self: bool,
    search: impl Fn(&str, usize) -> Result<Vec<Ranked>> + Sync,
) -> Result<()> {
    ensure!(!queries.is_empty(), "empty query list");
    let mut results = Vec::new();
    for k in cutoffs {
        let search = |query: &str| search(query, k + usize::from(remove_self));
        observe(temperature)?;
        let rankings = queries
            .iter()
            .map(|query| Ok(search(query)?.into_iter().map(|hit| hit.id).collect()))
            .collect::<Result<_>>()?;
        let mut passes = Vec::new();
        for clients in [1, 8, 16] {
            for _ in 0..3 {
                let before = observe(temperature)?;
                let (seconds, milliseconds) = if clients == 1 {
                    let mut milliseconds = Vec::with_capacity(queries.len());
                    let start = Instant::now();
                    for query in queries {
                        let query_start = Instant::now();
                        let hits = search(query)?;
                        milliseconds.push(query_start.elapsed().as_secs_f64() * 1_000.0);
                        std::hint::black_box(hits);
                    }
                    (start.elapsed().as_secs_f64(), milliseconds)
                } else {
                    let ready = Barrier::new(clients + 1);
                    let start = OnceLock::new();
                    let seconds = thread::scope(|scope| -> Result<f64> {
                        let threads: Vec<_> = (0..clients)
                            .map(|client| {
                                let ready = &ready;
                                let search = &search;
                                scope.spawn(move || -> Result<()> {
                                    ready.wait();
                                    for query in queries.iter().skip(client).step_by(clients) {
                                        std::hint::black_box(search(query)?);
                                    }
                                    Ok(())
                                })
                            })
                            .collect();
                        start.set(Instant::now()).unwrap();
                        ready.wait();
                        for worker in threads {
                            worker.join().expect("query worker panicked")?;
                        }
                        Ok(start.get().unwrap().elapsed().as_secs_f64())
                    })?;
                    (seconds, Vec::new())
                };
                passes.push(Pass {
                    clients,
                    before,
                    after: observe(temperature)?,
                    seconds,
                    milliseconds,
                });
            }
        }
        results.push(Evaluation {
            k,
            rankings,
            passes,
        });
    }
    serde_json::to_writer(io::stdout().lock(), &results)?;
    Ok(())
}

fn main() -> Result<()> {
    match Args::parse().task {
        Task::BuildScored { index } => build_scored_bm25(&index),
        Task::Analyze {
            input,
            output,
            token_limit,
        } => export(&input, &output, token_limit),
        Task::Profile {
            index,
            queries,
            temperature,
            limit,
            scored_bm25,
            prune_bm25,
            simd_scores,
        } => {
            let queries: Vec<String> =
                serde_json::from_reader(BufReader::new(File::open(queries)?))?;
            let keyword =
                open_keyword(&index, scored_bm25, prune_bm25)?.with_simd_scores(simd_scores);
            observe(&temperature)?;
            for query in &queries {
                std::hint::black_box(keyword.search(query, limit)?);
            }
            let before = observe(&temperature)?;
            let mut totals = BTreeMap::new();
            for query in &queries {
                let mut last = Instant::now();
                std::hint::black_box(keyword.search_profiled(
                    query,
                    limit,
                    Lexical::default(),
                    |stage| {
                        let now = Instant::now();
                        *totals.entry(stage).or_insert(0) += now.duration_since(last).as_nanos();
                        last = Instant::now();
                    },
                )?);
            }
            serde_json::to_writer(
                io::stdout().lock(),
                &serde_json::json!({
                    "before": before,
                    "after": observe(&temperature)?,
                    "queries": queries.len(),
                    "limit": limit,
                    "nanoseconds": totals,
                }),
            )?;
            Ok(())
        }
        Task::Search {
            mode,
            index,
            queries,
            temperature,
            model,
            remove_self,
            cutoffs,
            scored_bm25,
            prune_bm25,
            simd_scores,
        } => {
            let queries: Vec<String> =
                serde_json::from_reader(BufReader::new(File::open(queries)?))?;
            let keyword =
                open_keyword(&index, scored_bm25, prune_bm25)?.with_simd_scores(simd_scores);
            let method = |query: &str, limit: usize| match mode {
                Mode::Bm25 => keyword.search_with(query, limit, Lexical::BM25),
                _ => keyword.search(query, limit),
            };
            if matches!(mode, Mode::Hybrid) {
                let encoder = Encoder::open(&model.context("the hybrid mode requires --model")?)?;
                let neighbors = Neighbors::open(&index.join(VECTOR_FILE), SEARCH_EXPANSION)?;
                let hybrid = Hybrid {
                    keyword: &keyword,
                    encoder: &encoder,
                    neighbors: &neighbors,
                };
                measure(
                    &queries,
                    &temperature,
                    cutoffs,
                    remove_self,
                    |query, limit| hybrid.search(query, limit, Fusion::default()),
                )
            } else {
                measure(&queries, &temperature, cutoffs, remove_self, method)
            }
        }
    }
}

fn open_keyword(index: &Path, scored_bm25: bool, prune_bm25: bool) -> Result<Keyword> {
    if prune_bm25 {
        Keyword::open_pruned_bm25(index)
    } else if scored_bm25 {
        Keyword::open_scored_bm25(index)
    } else {
        Keyword::open(index)
    }
}
