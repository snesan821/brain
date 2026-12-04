use std::{collections::HashSet, sync::LazyLock};

use chrono::{Days, Local, NaiveDate};
use regex::Regex;
use rusqlite::{Connection, Row, Statement, params};
use serde::Serialize;
use unicode_normalization::UnicodeNormalization;

static TOKEN: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[\p{L}\p{N}]+").unwrap());

const COLUMNS: &str = "n.path, c.line, c.end, c.heading, c.date, c.decision, c.text";

fn match_expression(query: &str) -> String {
    let normalized;
    let query = if query.is_ascii() {
        query
    } else {
        normalized = query.nfc().collect::<String>();
        &normalized
    };
    let mut words = HashSet::new();
    TOKEN
        .find_iter(query)
        .map(|word| word.as_str())
        .filter(|word| words.insert(word.to_lowercase()))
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
    let file: String = row.get(0)?;
    let line = row.get(1)?;
    let cite = format!("{file}:{line}");
    Ok(Hit {
        file,
        line,
        end: row.get(2)?,
        heading: row.get(3)?,
        date: row.get(4)?,
        decision: row.get(5)?,
        text: row.get(6)?,
        cite,
        score: rank.map(|score| -score),
    })
}

pub fn lexical(
    db: &Connection,
    query: &str,
    limit: u16,
    decisions: bool,
) -> rusqlite::Result<Vec<Hit>> {
    let expression = match_expression(query);
    if expression.is_empty() {
        return Ok(Vec::new());
    }
    let sql = if decisions {
        format!(
            "SELECT {COLUMNS}, bm25(search_text, 1.0, 0.6, 0.3) AS rank
             FROM search_text JOIN chunks c ON c.id = search_text.rowid
             JOIN notes n ON n.id = c.note
             WHERE search_text MATCH ?
             ORDER BY c.decision DESC, rank, c.id LIMIT ?"
        )
    } else {
        // Rank and limit inside FTS5 before fetching the passage bodies.
        format!(
            "WITH ranked AS MATERIALIZED (
                SELECT rowid, bm25(search_text, 1.0, 0.6, 0.3) AS rank
                FROM search_text WHERE search_text MATCH ?
                ORDER BY rank, rowid LIMIT ?
             ) SELECT {COLUMNS}, ranked.rank
               FROM ranked JOIN chunks c ON c.id = ranked.rowid JOIN notes n ON n.id = c.note
               ORDER BY ranked.rank, ranked.rowid"
        )
    };
    db.prepare(&sql)?
        .query_map(params![expression, limit], |row| hit(row, row.get(7)?))?
        .collect()
}

#[derive(Serialize)]
pub struct Recent<'a> {
    query: Option<&'a str>,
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
        query,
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
}
