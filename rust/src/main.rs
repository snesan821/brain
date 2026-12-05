#[cfg(unix)]
mod markdown;
#[cfg(unix)]
mod notes;
mod printable;
mod query_unicode;
mod search;
mod settings;
mod store;

use std::{
    fs,
    io::{self, Write},
    process::ExitCode,
};

use anyhow::{Result, bail};
use clap::{Parser, Subcommand};
use serde::Serialize;
use serde_json::ser::Formatter;

use search::Hit;
use settings::{Paths, Settings, decimal_value, whitespace};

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
    Index,
    /// Find passages ranked by BM25.
    #[command(args_override_self = true, infer_long_args = true)]
    Find {
        /// Words to search for
        #[arg(allow_negative_numbers = true)]
        query: String,
        /// Maximum hits
        #[arg(short = 'n', long, default_value_t = 10, value_parser = parse_limit, allow_negative_numbers = true)]
        limit: u16,
        /// Combine BM25 and local embeddings (Python only)
        #[arg(long)]
        hybrid: bool,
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
    /// Compute missing local embeddings for hybrid search (Python only).
    #[command(args_override_self = true, infer_long_args = true)]
    Embed,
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
    query: &'a str,
    mode: &'static str,
    hits: Vec<Hit>,
}

#[derive(Serialize)]
struct Evidence<'a> {
    query: &'a str,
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
    let settings = Settings {
        corpus: corpus.canonicalize()?,
        database: tmp.path().join("demo.sqlite3"),
        private: false,
    };
    store::index(&settings)?;
    let hits = store::database(&settings, false, |db| {
        Ok(search::lexical(db, query, limit, false)?)
    })?;
    Ok(Find {
        query,
        mode: "bm25",
        hits,
    })
}

fn run(cli: Cli, out: &mut impl Write) -> Result<()> {
    match &cli.command {
        Command::Find { hybrid: true, .. } | Command::Embed => {
            bail!("hybrid search and embeddings are Python-only; use the Python brain CLI");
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
    let settings = Settings::load(cli.paths)?;
    if matches!(cli.command, Command::Index) {
        let counts = store::index(&settings)?;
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

    let why = matches!(&cli.command, Command::Why { .. });
    store::database(&settings, false, |db| match cli.command {
        Command::Find { query, limit, .. } => {
            let hits = search::lexical(db, &query, limit, false)?;
            if cli.json {
                json(
                    out,
                    "find",
                    Find {
                        query: &query,
                        mode: "bm25",
                        hits,
                    },
                )
            } else {
                Ok(display_hits(out, &hits, None)?)
            }
        }
        Command::Ask { query, limit } | Command::Why { query, limit } => {
            let hits = search::lexical(db, &query, limit, why)?;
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
                    query: &query,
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
    let cli = Cli::parse();
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    match run(cli, &mut stdout).and_then(|()| Ok(stdout.flush()?)) {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("brain: {error:#}");
            ExitCode::FAILURE
        }
    }
}
