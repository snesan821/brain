use std::sync::LazyLock;

use chrono::NaiveDate;
use regex::Regex;

use crate::settings::{ParseSettings, is_decimal, whitespace};

static DATE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"[0-9]{4}-[0-9]{2}-[0-9]{2}").unwrap());
static HEADING: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$").unwrap());
static FENCE: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^ {0,3}(`{3,}|~{3,})(.*)$").unwrap());
static LINK: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"\[\[([^\]\n|]+)(?:\|[^\]\n]*)?\]\]|\[[^\]\n]+\]\(([^)\n]+)\)").unwrap()
});

pub struct Passage<'a> {
    pub line: usize,
    pub end: usize,
    pub heading: &'a str,
    pub date: Option<NaiveDate>,
    pub decision: bool,
    pub text: String,
}

pub fn date_in(text: &str) -> Option<NaiveDate> {
    if !text.as_bytes().contains(&b'-') {
        return None;
    }
    let mut offset = 0;
    while let Some(m) = DATE.find_at(text, offset) {
        if text[..m.start()]
            .chars()
            .next_back()
            .is_some_and(is_decimal)
            || text[m.end()..].chars().next().is_some_and(is_decimal)
        {
            offset = m.start() + 1;
            continue;
        }
        if !m.as_str().starts_with("0000")
            && let Ok(date) = NaiveDate::parse_from_str(m.as_str(), "%Y-%m-%d")
        {
            return Some(date);
        }
        offset = m.end();
    }
    None
}

/// The first ISO date under the first listed key in a leading --- frontmatter block.
pub fn frontmatter_date(text: &str, keys: &[String]) -> Option<NaiveDate> {
    if keys.is_empty() {
        return None;
    }
    let mut lines = text.strip_suffix('\n').unwrap_or(text).split('\n');
    if lines.next()?.trim_end_matches(whitespace) != "---" {
        return None;
    }
    let mut block = Vec::new();
    let mut closed = false;
    for line in lines {
        if matches!(line.trim_end_matches(whitespace), "---" | "...") {
            closed = true;
            break;
        }
        block.push(line);
    }
    if !closed {
        return None;
    }
    for key in keys {
        for line in &block {
            if let Some(rest) = line.strip_prefix(key.as_str())
                && let Some(value) = rest.trim_start_matches([' ', '\t']).strip_prefix(':')
            {
                if let Some(date) = date_in(value) {
                    return Some(date);
                }
                break;
            }
        }
    }
    None
}

fn fence_marker(line: &str) -> Option<(&str, &str)> {
    let start = line.trim_start_matches(' ');
    if !start.starts_with(['`', '~']) {
        return None;
    }
    let (_, [marker, tail]) = FENCE.captures(line)?.extract();
    Some((marker, tail))
}

struct Block<'a> {
    lines: Vec<&'a str>,
    characters: usize,
    start: usize,
    date: Option<NaiveDate>,
    decision: bool,
}

impl<'a> Block<'a> {
    fn flush(&mut self, headings: &[Heading<'a>], file_date: Option<NaiveDate>) -> Passage<'a> {
        let passage = Passage {
            line: self.start,
            end: self.start + self.lines.len() - 1,
            heading: headings.last().map_or("", |h| h.label),
            date: self
                .date
                .or_else(|| headings.iter().rev().find_map(|h| h.date))
                .or(file_date),
            decision: self.decision || headings.iter().any(|h| h.decision),
            text: self.lines.join("\n"),
        };
        self.lines.clear();
        self.characters = 0;
        self.date = None;
        self.decision = false;
        passage
    }
}

struct Heading<'a> {
    level: usize,
    label: &'a str,
    date: Option<NaiveDate>,
    decision: bool,
}

pub fn parse<'a, E>(
    text: &'a str,
    file_date: Option<NaiveDate>,
    settings: &ParseSettings,
    mut emit: impl FnMut(Passage<'a>) -> Result<(), E>,
    mut link: impl FnMut(usize, &'a str) -> Result<(), E>,
) -> Result<(), E> {
    let mut headings: Vec<Heading<'_>> = Vec::new();
    let mut block = Block {
        lines: Vec::new(),
        characters: 0,
        start: 0,
        date: None,
        decision: false,
    };
    let mut fence: Option<&str> = None;

    for (offset, line) in text
        .strip_suffix('\n')
        .unwrap_or(text)
        .split('\n')
        .enumerate()
    {
        let number = offset + 1;
        let marker = fence_marker(line);
        let heading = if fence.is_none() && line.trim_start_matches(' ').starts_with('#') {
            HEADING.captures(line).map(|c| c.extract().1)
        } else {
            None
        };
        let blank = line.trim_matches(whitespace).is_empty();
        let len = if line.is_ascii() {
            line.len()
        } else {
            line.chars().count()
        };
        if !block.lines.is_empty()
            && (heading.is_some()
                || (blank && fence.is_none())
                || block.lines.len() >= settings.max_lines
                || block.characters + len > settings.max_chars)
        {
            emit(block.flush(&headings, file_date))?;
        }
        if let Some([marks, label]) = heading {
            while headings.last().is_some_and(|h| h.level >= marks.len()) {
                headings.pop();
            }
            headings.push(Heading {
                level: marks.len(),
                label,
                date: date_in(label),
                decision: settings.is_decision(label),
            });
        }
        let prose = fence.is_none() && marker.is_none();
        if !blank || fence.is_some() {
            if block.lines.is_empty() {
                block.start = number;
            }
            block.lines.push(line);
            block.characters += len;
            if prose {
                block.date = block.date.or_else(|| date_in(line));
                block.decision |= settings.is_decision(line);
            }
        }

        match (fence, marker) {
            (None, Some((mark, _))) => fence = Some(mark),
            (Some(start), Some((mark, tail)))
                if mark.starts_with(start) && tail.trim_matches(whitespace).is_empty() =>
            {
                fence = None;
            }
            (None, None) if line.as_bytes().contains(&b'[') => {
                let mut offset = 0;
                while let Some(found) = LINK.captures_at(line, offset) {
                    let matched = found.get(0).unwrap();
                    if found.get(1).is_none()
                        && matched
                            .start()
                            .checked_sub(1)
                            .is_some_and(|previous| line.as_bytes()[previous] == b'!')
                    {
                        offset = matched.start() + 1;
                        continue;
                    }
                    let target = found.get(1).or_else(|| found.get(2)).unwrap();
                    link(number, target.as_str().trim_matches(whitespace))?;
                    offset = matched.end();
                }
            }
            _ => {}
        }
    }
    if !block.lines.is_empty() {
        emit(block.flush(&headings, file_date))?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::date_in;

    #[test]
    fn validates_dates_and_decimal_boundaries() {
        assert_eq!(date_in("٢٠2026-01-01 and 0000-01-01 and 2026-02-29"), None);
        assert_eq!(
            date_in("2026-11-2026-12-04").unwrap().to_string(),
            "2026-12-04"
        );
    }
}
