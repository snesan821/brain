use std::{borrow::Cow, collections::HashSet};

use crate::{query_unicode, redact};
use chrono::{Days, Local, NaiveDate};
use rusqlite::{Connection, Row, Statement, params};
use serde::Serialize;

const COLUMNS: &str = "n.path, c.line, c.end, c.heading, c.date, c.decision, c.text";

fn match_expression(query: &str) -> String {
    if query.is_ascii() {
        return quote_words(
            query.split(|ch: char| !ch.is_ascii_alphanumeric()),
            str::to_ascii_lowercase,
        );
    }
    let normalized = query_unicode::normalize(query);
    quote_words(
        normalized.split(|ch| !query_unicode::is_word(ch)),
        query_unicode::lowercase,
    )
}

fn quote_words<'a>(
    tokens: impl Iterator<Item = &'a str>,
    lowercase: impl Fn(&str) -> String,
) -> String {
    let mut words = HashSet::new();
    tokens
        .filter(|word| !word.is_empty() && words.insert(lowercase(word)))
        .take(64)
        .map(|word| format!("\"{word}\""))
        .collect::<Vec<_>>()
        .join(" OR ")
}

#[derive(Clone, Serialize)]
pub struct Hit {
    file: String,
    line: i64,
    end: i64,
    heading: String,
    pub date: Option<String>,
    pub decision: bool,
    pub text: String,
    pub cite: String,
    score: Option<f64>,
}

fn hit(row: &Row<'_>, rank: Option<f64>) -> rusqlite::Result<Hit> {
    // The index holds redacted text and headings; this is a second look. Paths are stored as they are.
    let file = redact::redact_path(&row.get::<_, String>(0)?).into_owned();
    let line = row.get(1)?;
    let cite = format!("{file}:{line}");
    Ok(Hit {
        file,
        line,
        end: row.get(2)?,
        heading: redact::redact_text(&row.get::<_, String>(3)?).into_owned(),
        date: row.get(4)?,
        decision: row.get(5)?,
        text: redact::redact_text(&row.get::<_, String>(6)?).into_owned(),
        cite,
        score: rank.map(|score| -score),
    })
}

pub fn lexical(
    db: &Connection,
    query: &str,
    limit: u16,
    decisions: bool,
    weights: [f64; 3],
) -> rusqlite::Result<Vec<Hit>> {
    let expression = match_expression(query);
    if expression.is_empty() {
        return Ok(Vec::new());
    }
    let sql = if decisions {
        format!(
            "SELECT {COLUMNS}, bm25(search_text, ?, ?, ?) AS rank
             FROM search_text JOIN chunks c ON c.id = search_text.rowid
             JOIN notes n ON n.id = c.note
             WHERE search_text MATCH ?
             ORDER BY c.decision DESC, rank, c.id LIMIT ?"
        )
    } else {
        // Rank and limit inside FTS5 before fetching the passage bodies.
        format!(
            "WITH ranked AS MATERIALIZED (
                SELECT rowid, bm25(search_text, ?, ?, ?) AS rank
                FROM search_text WHERE search_text MATCH ?
                ORDER BY rank, rowid LIMIT ?
             ) SELECT {COLUMNS}, ranked.rank
               FROM ranked JOIN chunks c ON c.id = ranked.rowid JOIN notes n ON n.id = c.note
               ORDER BY ranked.rank, ranked.rowid"
        )
    };
    db.prepare(&sql)?
        .query_map(
            params![weights[0], weights[1], weights[2], expression, limit],
            |row| hit(row, row.get(7)?),
        )?
        .collect()
}

pub fn materialize(
    db: &Connection,
    ranking: Vec<brain_notes_cli::fast::Ranked>,
) -> anyhow::Result<Vec<Hit>> {
    let mut statement = db.prepare(&format!(
        "SELECT {COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note WHERE c.id = ?"
    ))?;
    ranking
        .into_iter()
        .map(|entry| {
            Ok(statement.query_row([i64::try_from(entry.id)?], |row| {
                hit(row, Some(-f64::from(entry.score)))
            })?)
        })
        .collect()
}

#[derive(Serialize)]
pub struct Recent<'a> {
    query: Option<Cow<'a, str>>,
    since: String,
    through: String,
    pub hits: Vec<Hit>,
}

pub fn recent<'a>(
    db: &Connection,
    query: Option<&'a str>,
    days: u64,
    limit: u16,
) -> rusqlite::Result<Recent<'a>> {
    let today = Local::now().date_naive();
    let earliest = NaiveDate::from_ymd_opt(1, 1, 1).unwrap();
    let since = today
        .checked_sub_days(Days::new(days))
        .unwrap_or(earliest)
        .max(earliest);
    let through = today.to_string();
    let since = since.to_string();
    let mut result = Recent {
        query: query.map(redact::redact_text),
        since,
        through,
        hits: Vec::new(),
    };
    let collect = |mut statement: Statement<'_>, args: &[&dyn rusqlite::ToSql]| {
        statement
            .query_map(args, |row| hit(row, None))?
            .collect::<rusqlite::Result<_>>()
    };
    result.hits = if let Some(query) = query {
        let expression = match_expression(query);
        if expression.is_empty() {
            return Ok(result);
        }
        collect(
            db.prepare(&format!(
                "SELECT {COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note
                 JOIN search_text ON search_text.rowid = c.id
                 WHERE c.date BETWEEN ? AND ? AND search_text MATCH ?
                 ORDER BY c.date DESC, n.path, c.line LIMIT ?"
            ))?,
            &[&result.since, &result.through, &expression, &limit],
        )?
    } else {
        collect(
            db.prepare(&format!(
                "SELECT {COLUMNS} FROM chunks c JOIN notes n ON n.id = c.note
                 WHERE c.date BETWEEN ? AND ?
                 ORDER BY c.date DESC, n.path, c.line LIMIT ?"
            ))?,
            &[&result.since, &result.through, &limit],
        )?
    };
    Ok(result)
}

#[cfg(test)]
mod tests {
    use super::match_expression;

    #[test]
    fn quotes_tokens_after_nfc_and_deduplicates_case() {
        assert_eq!(
            match_expression("cafe\u{301} CAFÉ -trail_42: \"OR\""),
            "\"café\" OR \"trail\" OR \"42\" OR \"OR\""
        );
        let long = (0..100)
            .map(|n| format!("item{n}"))
            .collect::<Vec<_>>()
            .join(" ");
        assert_eq!(match_expression(&long).split(" OR ").count(), 64);
    }

    #[test]
    fn all_unicode_scalars_match_python() {
        use sha2::{Digest, Sha256};
        use std::{path::Path, process::Command};

        let mut digest = Sha256::new();
        for scalar in (0..=0x10ffff).filter_map(char::from_u32) {
            digest.update(match_expression(scalar.encode_utf8(&mut [0; 4])));
            digest.update(b"\n");
        }
        for query in [
            "cafe\u{301} CAFÉ",
            "AΣ Aς Aσ",
            "AΣʰ Aςʰ",
            "AΣʰA AσʰA",
            "İ i I",
            "ẞ ß SS",
            "A\u{1c89}B",
            "A\u{11f41}\u{301}",
            "\u{1100}\u{1161}\u{11a8} 각",
        ] {
            digest.update(match_expression(query));
            digest.update(b"\n");
        }
        let root = Path::new(env!("CARGO_MANIFEST_DIR"))
            .parent()
            .expect("repository root");
        let result = Command::new("python3")
            .arg(root.join("tests/query_unicode_sweep.py"))
            .env("PYTHONPATH", root.join("src"))
            .output()
            .expect("run the Python Unicode sweep");
        assert!(
            result.status.success(),
            "{}",
            String::from_utf8_lossy(&result.stderr)
        );
        assert_eq!(
            format!("{:x}", digest.finalize()),
            String::from_utf8_lossy(&result.stdout).trim()
        );
    }
}
