#[cfg(unix)]
mod markdown;
#[cfg(unix)]
mod notes;
mod printable;
mod query_unicode;
mod redact;
mod search;
mod settings;
mod snapshot;
mod store;

use std::{
    borrow::Cow,
    fs,
    io::{self, Write},
    process::ExitCode,
};

use std::path::{Path, PathBuf};

use anyhow::{Result, bail};
use clap::{Parser, Subcommand};
use serde::Serialize;
use serde_json::{Value, json, ser::Formatter};

use search::Hit;
use settings::{ConfigError, DEFAULT_WEIGHTS, Flags, Paths, Settings, decimal_value, whitespace};
use store::Open;

#[derive(Parser)]
#[command(
    name = "brain",
    about = "Search local Markdown notes with line citations.",
    disable_help_subcommand = true,
    infer_long_args = true,
    args_override_self = true
)]
struct Cli {
    #[command(flatten)]
    paths: Paths,
    /// Print versioned JSON
    #[arg(long, global = true)]
    json: bool,
    #[command(subcommand)]
    command: Command,
}

#[derive(Subcommand)]
enum Command {
    /// Update the index from added, edited, and deleted notes.
    #[command(args_override_self = true, infer_long_args = true)]
    Index {
        /// Drop every entry and index again with current settings
        #[arg(long)]
        rebuild: bool,
        /// Refresh only the SQLite FTS5 index
        #[arg(long)]
        legacy_fts5: bool,
        /// Build the scored BM25 query index
        #[arg(long, conflicts_with = "legacy_fts5")]
        scored_bm25: bool,
        #[arg(long, hide = true, conflicts_with = "legacy_fts5")]
        fast: bool,
    },
    /// Find passages ranked by BM25.
    #[command(args_override_self = true, infer_long_args = true)]
    #[command(group(clap::ArgGroup::new("scored_reader").multiple(true)))]
    Find {
        /// Words to search for
        #[arg(allow_negative_numbers = true)]
        query: String,
        /// Maximum hits (default [search] limit, 10)
        #[arg(short = 'n', long, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: Option<u16>,
        /// Require a current embedded BM25 index
        #[arg(long, conflicts_with_all = ["hybrid", "legacy_fts5"])]
        fast: bool,
        /// Search the SQLite FTS5 index
        #[arg(long, conflicts_with = "hybrid")]
        legacy_fts5: bool,
        /// Use the scored BM25 query index
        #[arg(long, conflicts_with = "legacy_fts5", group = "scored_reader")]
        scored_bm25: bool,
        /// Use observed BM25 score bounds on the scored index
        #[arg(long, conflicts_with = "legacy_fts5", group = "scored_reader")]
        prune_bm25: bool,
        /// Compare four stored BM25 scores at once during single-term scans
        #[arg(long, requires = "scored_reader")]
        simd_scores: bool,
        /// Combine embedded BM25 and local Potion vectors
        #[arg(long, overrides_with = "no_hybrid")]
        hybrid: bool,
        /// BM25 only, even if [search] hybrid is on
        #[arg(long = "no-hybrid", overrides_with = "hybrid")]
        no_hybrid: bool,
        /// Directory containing the pinned Potion tokenizer and weights
        #[arg(long, requires = "hybrid")]
        model_dir: Option<PathBuf>,
    },
    /// Find evidence and identify the newest dated hit.
    #[command(args_override_self = true, infer_long_args = true)]
    Ask {
        /// Question or topic
        #[arg(allow_negative_numbers = true)]
        query: String,
        /// Maximum hits
        #[arg(short = 'n', long, default_value_t = 8, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: u16,
    },
    /// Find evidence with decisions first.
    #[command(args_override_self = true, infer_long_args = true)]
    Why {
        /// Decision or topic
        #[arg(allow_negative_numbers = true)]
        query: String,
        /// Maximum hits
        #[arg(short = 'n', long, default_value_t = 10, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: u16,
    },
    /// List dated passages, newest first.
    #[command(args_override_self = true, infer_long_args = true)]
    Recent {
        /// Optional topic
        #[arg(allow_negative_numbers = true)]
        query: Option<String>,
        /// Maximum hits
        #[arg(short = 'n', long, default_value_t = 20, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: u16,
        /// Days back from today
        #[arg(long, default_value_t = 30, value_parser = parse_days, allow_negative_numbers = true)]
        days: u64,
    },
    /// Show index counts, dates, and embedding coverage.
    #[command(args_override_self = true, infer_long_args = true)]
    Stats,
    /// Prepare local Potion embeddings for hybrid search.
    #[command(args_override_self = true, infer_long_args = true)]
    Embed {
        /// Directory containing the pinned Potion tokenizer and weights
        #[arg(long)]
        model_dir: Option<PathBuf>,
    },
    /// Show every setting, its value, and where it came from.
    #[command(args_override_self = true, infer_long_args = true)]
    Config,
    /// Create a notes folder, save it in the user config, and index it.
    #[command(args_override_self = true, infer_long_args = true)]
    Init {
        /// Notes folder to create or use
        #[arg(value_name = "DIR")]
        directory: PathBuf,
    },
    /// Serve the notes to agents over MCP (Python only).
    #[command(disable_help_flag = true)]
    Mcp {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true, hide = true)]
        rest: Vec<String>,
    },
    /// Print each agent's command to register brain mcp (Python only).
    #[command(disable_help_flag = true)]
    Setup {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true, hide = true)]
        rest: Vec<String>,
    },
    /// Append a dated entry to the inbox and index it (Python only).
    #[command(disable_help_flag = true)]
    Remember {
        #[arg(trailing_var_arg = true, allow_hyphen_values = true, hide = true)]
        rest: Vec<String>,
    },
    /// Index and search the bundled sample notes in a temporary directory.
    #[command(args_override_self = true, infer_long_args = true)]
    Demo {
        /// Words to search for
        #[arg(default_value = "greenhouse irrigation", allow_negative_numbers = true)]
        query: String,
        /// Maximum hits
        #[arg(short = 'n', long, default_value_t = 10, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: u16,
    },
}

fn parse_count(value: &str) -> Option<u64> {
    let value = value.trim_matches(whitespace);
    let negative = value.starts_with('-');
    let digits = value.strip_prefix(['+', '-']).unwrap_or(value);
    let mut number = 0_u64;
    for group in digits.split('_') {
        if group.is_empty() {
            return None;
        }
        for digit in group.chars() {
            number = number
                .saturating_mul(10)
                .saturating_add(decimal_value(digit)?);
        }
    }
    (!negative || number == 0).then_some(number)
}

fn parse_limit(value: &str) -> Result<u16, &'static str> {
    parse_count(value)
        .filter(|limit| (1..=1000).contains(limit))
        .map(|limit| limit as u16)
        .ok_or("must be between 1 and 1000")
}

fn parse_days(value: &str) -> Result<u64, &'static str> {
    // Any value above u64::MAX still clamps to the first date.
    parse_count(value).ok_or("must be a nonnegative integer")
}

#[derive(Serialize)]
struct Output<T> {
    schema_version: u8,
    command: &'static str,
    #[serde(flatten)]
    payload: T,
}

struct JsonFormat;

impl Formatter for JsonFormat {
    fn begin_array_value<W: Write + ?Sized>(
        &mut self,
        writer: &mut W,
        first: bool,
    ) -> io::Result<()> {
        if first {
            Ok(())
        } else {
            writer.write_all(b", ")
        }
    }

    fn begin_object_key<W: Write + ?Sized>(
        &mut self,
        writer: &mut W,
        first: bool,
    ) -> io::Result<()> {
        if first {
            Ok(())
        } else {
            writer.write_all(b", ")
        }
    }

    fn begin_object_value<W: Write + ?Sized>(&mut self, writer: &mut W) -> io::Result<()> {
        writer.write_all(b": ")
    }

    fn write_string_fragment<W: Write + ?Sized>(
        &mut self,
        writer: &mut W,
        string: &str,
    ) -> io::Result<()> {
        for part in string.split_inclusive(|ch: char| ch >= '\u{7f}') {
            if let Some((position, character)) = part.char_indices().next_back()
                && character >= '\u{7f}'
            {
                writer.write_all(&part.as_bytes()[..position])?;
                for unit in character.encode_utf16(&mut [0; 2]) {
                    write!(writer, "\\u{unit:04x}")?;
                }
            } else {
                writer.write_all(part.as_bytes())?;
            }
        }
        Ok(())
    }
}

fn json(out: &mut impl Write, command: &'static str, payload: impl Serialize) -> Result<()> {
    let output = Output {
        schema_version: 1,
        command,
        payload,
    };
    output.serialize(&mut serde_json::Serializer::with_formatter(
        &mut *out, JsonFormat,
    ))?;
    writeln!(out)?;
    Ok(())
}

#[derive(Serialize)]
struct Find<'a> {
    query: Cow<'a, str>,
    mode: &'static str,
    hits: Vec<Hit>,
}

#[derive(Serialize)]
struct Evidence<'a> {
    query: Cow<'a, str>,
    hits: &'a [Hit],
}

#[derive(Serialize)]
struct Ask<'a> {
    #[serde(flatten)]
    evidence: Evidence<'a>,
    latest: Option<&'a Hit>,
}

fn display_hits(out: &mut impl Write, hits: &[Hit], latest: Option<&Hit>) -> io::Result<()> {
    if hits.is_empty() {
        writeln!(out, "No matching passages.")?;
    }
    // Note text and file names are untrusted: escape terminal control characters.
    for hit in hits {
        write!(out, "{}", printable::line(&hit.cite))?;
        match (&hit.date, hit.decision) {
            (Some(date), true) => write!(out, " ({} · decision)", printable::line(date))?,
            (Some(date), false) => write!(out, " ({})", printable::line(date))?,
            (None, true) => write!(out, " (decision)")?,
            (None, false) => {}
        }
        writeln!(out, "\n{}\n", printable::text(&hit.text))?;
    }
    if let Some(hit) = latest {
        writeln!(
            out,
            "Newest dated hit: {} ({})",
            printable::line(&hit.cite),
            printable::line(hit.date.as_deref().unwrap())
        )?;
    }
    Ok(())
}

fn run_demo<'a>(paths: &Paths, query: &'a str, limit: u16) -> Result<Find<'a>> {
    if paths.provided() {
        bail!(
            "brain demo uses the bundled notes; use brain index and brain find for a custom corpus"
        );
    }
    static NOTES: &[(&str, &[u8])] = include!(concat!(env!("OUT_DIR"), "/demo_notes.rs"));
    let tmp = tempfile::tempdir()?;
    let corpus = tmp.path().join("notes");
    fs::create_dir(&corpus)?;
    for (name, contents) in NOTES {
        fs::write(corpus.join(name), contents)?;
    }
    let settings = Settings::demo(corpus.canonicalize()?, tmp.path().join("demo.sqlite3"));
    store::index(&settings, false)?;
    let hits = store::database(&settings, Open::Read, |db| {
        Ok(search::lexical(db, query, limit, false, settings.weights)?)
    })?;
    Ok(Find {
        query: redact::redact_text(query),
        mode: "bm25",
        hits,
    })
}

/// JSON with the separators Python's json.dumps uses, leaving non-ASCII text as is.
fn plain_json(value: &Value) -> String {
    struct Plain;
    impl Formatter for Plain {
        fn begin_array_value<W: Write + ?Sized>(
            &mut self,
            writer: &mut W,
            first: bool,
        ) -> io::Result<()> {
            if first {
                Ok(())
            } else {
                writer.write_all(b", ")
            }
        }
        fn begin_object_key<W: Write + ?Sized>(
            &mut self,
            writer: &mut W,
            first: bool,
        ) -> io::Result<()> {
            if first {
                Ok(())
            } else {
                writer.write_all(b", ")
            }
        }
        fn begin_object_value<W: Write + ?Sized>(&mut self, writer: &mut W) -> io::Result<()> {
            writer.write_all(b": ")
        }
    }
    let mut bytes = Vec::new();
    value
        .serialize(&mut serde_json::Serializer::with_formatter(
            &mut bytes, Plain,
        ))
        .expect("serialize a JSON value");
    String::from_utf8(bytes).expect("JSON is UTF-8")
}

fn display_config(out: &mut impl Write, report: &Value) -> Result<()> {
    for entry in report["settings"].as_array().into_iter().flatten() {
        let origin = entry["from"]
            .as_str()
            .map(|from| format!(" {from}"))
            .unwrap_or_default();
        writeln!(
            out,
            "{} = {}  ({}{})",
            entry["key"].as_str().unwrap_or_default(),
            printable::line(&plain_json(&entry["value"])),
            entry["source"].as_str().unwrap_or_default(),
            printable::line(&origin)
        )?;
    }
    for entry in report["imports"].as_array().into_iter().flatten() {
        writeln!(
            out,
            "import {} from {}  ({} {})",
            entry["kind"].as_str().unwrap_or_default(),
            printable::line(&plain_json(&entry["from"])),
            entry["source"].as_str().unwrap_or_default(),
            printable::line(entry["file"].as_str().unwrap_or_default())
        )?;
    }
    for (label, name) in [("project config", "project"), ("user config", "user")] {
        let file = report["files"][name]
            .as_str()
            .map_or("—".into(), printable::line);
        writeln!(out, "{label}: {file}")?;
    }
    Ok(())
}

#[derive(Serialize)]
struct Init {
    corpus: String,
    config: String,
    created_corpus: bool,
    created_config: bool,
    index: store::IndexCounts,
}

fn run_init(paths: Paths, directory: &Path) -> Result<Init> {
    let target = std::env::current_dir()?.join(settings::expand(directory)?);
    let mut created_corpus = false;
    if !target.exists() {
        fs::create_dir_all(&target)?;
        created_corpus = true;
    } else if !target.is_dir() {
        bail!("{} exists and is not a folder", target.display());
    }
    let target = settings::resolve(&target)?;
    let mut path = settings::user_config_path()?;
    let mut created_config = false;
    if path.is_file() {
        path = settings::resolve(&path)?;
        if settings::configured_corpus(&path)?.as_ref() != Some(&target) {
            bail!(
                "user config {} already exists; set corpus under [brain] there instead",
                path.display()
            );
        }
    } else {
        fs::create_dir_all(path.parent().unwrap())?;
        let contents = format!(
            "# brain user settings. Run brain config to see every setting and where it comes from.
[brain]
corpus = {}
",
            settings::toml_string(&target.to_string_lossy())
        );
        let mut file = match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&path)
        {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => bail!(
                "user config {} appeared while writing it; run brain init again",
                path.display()
            ),
            Err(error) => return Err(error.into()),
        };
        file.write_all(contents.as_bytes())?;
        path = settings::resolve(&path)?;
        created_config = true;
    }
    let flags = Flags {
        values: vec![("brain.corpus", json!(target.to_string_lossy()), "init")],
    };
    let settings = Settings::load(paths, flags)?;
    let index = store::index(&settings, false)?;
    snapshot::build(&settings, None, false)?;
    Ok(Init {
        corpus: redact::redact_text(&target.to_string_lossy()).into_owned(),
        config: redact::redact_text(&path.to_string_lossy()).into_owned(),
        created_corpus,
        created_config,
        index,
    })
}

fn run(cli: Cli, out: &mut impl Write) -> Result<()> {
    match &cli.command {
        Command::Embed { model_dir: None } => {
            bail!("BGE embeddings are Python-only; Rust hybrid search requires --model-dir DIR");
        }
        Command::Mcp { .. } | Command::Setup { .. } | Command::Remember { .. } => {
            bail!("this command is Python-only; use the Python brain CLI");
        }
        Command::Init { directory } => {
            let directory = directory.clone();
            let result = run_init(cli.paths, &directory)?;
            if cli.json {
                return json(out, "init", result);
            }
            writeln!(
                out,
                "notes folder: {}{}
user config: {} ({})
indexed: {} notes, {} passages",
                printable::line(&result.corpus),
                if result.created_corpus {
                    " (created)"
                } else {
                    ""
                },
                printable::line(&result.config),
                if result.created_config {
                    "written"
                } else {
                    "unchanged"
                },
                result.index.notes,
                result.index.chunks
            )?;
            return Ok(());
        }
        Command::Demo { query, limit } => {
            let result = run_demo(&cli.paths, query, *limit)?;
            return if cli.json {
                json(out, "demo", result)
            } else {
                Ok(display_hits(out, &result.hits, None)?)
            };
        }
        _ => {}
    }
    let mut flags = Flags::default();
    if let Command::Find {
        limit,
        hybrid,
        no_hybrid,
        legacy_fts5,
        ..
    } = &cli.command
    {
        if let Some(limit) = limit {
            flags.values.push(("search.limit", json!(limit), "--limit"));
        }
        if *hybrid {
            flags
                .values
                .push(("search.hybrid", json!(true), "--hybrid"));
        } else if *legacy_fts5 {
            flags
                .values
                .push(("search.hybrid", json!(false), "--legacy-fts5"));
        } else if *no_hybrid {
            flags
                .values
                .push(("search.hybrid", json!(false), "--no-hybrid"));
        }
    }
    let settings = Settings::load(cli.paths, flags)?;
    if matches!(cli.command, Command::Config) {
        let mut report = serde_json::to_value(&settings.report)?;
        redact::redact_all(&mut report);
        if cli.json {
            return json(out, "config", report);
        }
        return display_config(out, &report);
    }
    if matches!(
        cli.command,
        Command::Find {
            model_dir: None,
            ..
        }
    ) && settings.hybrid
    {
        bail!("BGE embeddings are Python-only; Rust hybrid search requires --model-dir DIR");
    }
    if let Command::Index {
        rebuild,
        legacy_fts5,
        scored_bm25,
        ..
    } = cli.command
    {
        let counts = store::index(&settings, rebuild)?;
        if !legacy_fts5 {
            snapshot::build(&settings, None, scored_bm25)?;
        }
        if cli.json {
            return json(out, "index", counts);
        }
        writeln!(
            out,
            "added: {}\nupdated: {}\nremoved: {}\nunchanged: {}\nskipped: {}\nskipped_folders: {}\nnotes: {}\nchunks: {}",
            counts.added,
            counts.updated,
            counts.removed,
            counts.unchanged,
            counts.skipped,
            counts.skipped_folders,
            counts.notes,
            counts.chunks
        )?;
        return Ok(());
    }
    if let Command::Embed {
        model_dir: Some(model),
    } = cli.command
    {
        let result = snapshot::build(&settings, Some(&model), false)?;
        if cli.json {
            return json(out, "embed", result);
        }
        writeln!(out, "Hybrid index ready")?;
        return Ok(());
    }

    let why = matches!(&cli.command, Command::Why { .. });
    let weights = settings.weights;
    let search_limit = settings.search_limit;
    store::database(&settings, Open::Read, |db| match cli.command {
        Command::Find {
            query,
            limit,
            legacy_fts5,
            fast,
            scored_bm25,
            prune_bm25,
            simd_scores,
            model_dir,
            ..
        } => {
            let scored_bm25 = scored_bm25 || prune_bm25;
            let limit = limit.unwrap_or(search_limit);
            let (mode, hits) = if fast || scored_bm25 || model_dir.is_some() {
                let mode = if model_dir.is_some() {
                    "potion-hybrid"
                } else if scored_bm25 {
                    "scored-bm25"
                } else {
                    "embedded-bm25"
                };
                let hits = snapshot::search(
                    db,
                    &settings,
                    &query,
                    limit.into(),
                    model_dir.as_deref(),
                    scored_bm25,
                    prune_bm25,
                    simd_scores,
                )?;
                (mode, hits)
            } else if legacy_fts5 || weights != DEFAULT_WEIGHTS {
                ("fts5", search::lexical(db, &query, limit, false, weights)?)
            } else if let Some(hits) =
                snapshot::search_default(db, &settings, &query, limit.into())?
            {
                ("embedded-bm25", hits)
            } else {
                let hits = search::lexical(db, &query, limit, false, weights)?;
                eprintln!("brain: run brain index to rebuild the fast index");
                ("fts5", hits)
            };
            if cli.json {
                json(
                    out,
                    "find",
                    Find {
                        query: redact::redact_text(&query),
                        mode,
                        hits,
                    },
                )
            } else {
                Ok(display_hits(out, &hits, None)?)
            }
        }
        Command::Ask { query, limit } | Command::Why { query, limit } => {
            let hits = search::lexical(db, &query, limit, why, weights)?;
            let latest = hits
                .iter()
                .filter(|hit| hit.date.is_some())
                .reduce(|first, later| {
                    if first.date >= later.date {
                        first
                    } else {
                        later
                    }
                });
            if !cli.json {
                Ok(display_hits(out, &hits, if why { None } else { latest })?)
            } else {
                let evidence = Evidence {
                    query: redact::redact_text(&query),
                    hits: &hits,
                };
                if why {
                    json(out, "why", evidence)
                } else {
                    json(out, "ask", Ask { evidence, latest })
                }
            }
        }
        Command::Recent { query, limit, days } => {
            let recent = search::recent(db, query.as_deref(), days, limit)?;
            if cli.json {
                json(out, "recent", recent)
            } else {
                Ok(display_hits(out, &recent.hits, None)?)
            }
        }
        Command::Stats => {
            let stats = store::stats(db)?;
            if cli.json {
                return json(out, "stats", stats);
            }
            writeln!(
                out,
                "notes: {}\nchunks: {}\ndecisions: {}\nlinks: {}\nnewest_note: {}\nindexed_at: {}\nembeddings:\n  model: {}\n  embedded: {}\n  pending: {}",
                stats.notes,
                stats.chunks,
                stats.decisions,
                stats.links,
                printable::line(stats.newest_note.as_deref().unwrap_or("—")),
                printable::line(stats.indexed_at.as_deref().unwrap_or("—")),
                stats.embeddings.model,
                stats.embeddings.embedded,
                stats.embeddings.pending
            )?;
            Ok(())
        }
        _ => unreachable!(),
    })
}

fn main() -> ExitCode {
    let cli = Cli::try_parse().unwrap_or_else(|error| {
        if error.use_stderr() {
            // What was typed at the wrong place can be a key.
            eprint!("{}", redact::redact_text(&error.to_string()));
            std::process::exit(2);
        }
        error.exit()
    });
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    match run(cli, &mut stdout).and_then(|()| Ok(stdout.flush()?)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("brain: {}", redact::redact_text(&format!("{error:#}")));
            if error.downcast_ref::<ConfigError>().is_some() {
                ExitCode::from(2)
            } else {
                ExitCode::FAILURE
            }
        }
    }
}
