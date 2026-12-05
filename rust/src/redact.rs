//! Replace key-shaped strings with [redacted], line by line, by the same rules as the Python
//! CLI (src/brain_cli/redact.py). Both CLIs apply them before indexing, so the index never
//! stores what they replace, and again to search results from older indexes.

use std::{borrow::Cow, sync::LazyLock};

use regex::Regex;

pub const REDACTED: &str = "[redacted]";

static TOKENS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        "(?:",
        r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
        r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
        r"|AIza[0-9A-Za-z_-]{30,}",
        r"|hf_[A-Za-z0-9]{30,}",
        r"|xai-[A-Za-z0-9]{20,}",
        r"|gh[pousr]_[A-Za-z0-9]{30,}",
        r"|github_pat_[A-Za-z0-9_]{30,}",
        r"|glpat-[A-Za-z0-9_-]{20,}",
        r"|npm_[A-Za-z0-9]{30,}",
        r"|xox[abprs]-[A-Za-z0-9-]{10,}",
        r"|(?:AKIA|ASIA)[0-9A-Z]{16}",
        ")"
    ))
    .expect("valid token pattern")
});
// Built from parts so this file does not look like a key block itself.
static BLOCK_START: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!("-----", "BEGIN", " [A-Z0-9 ]*PRIVATE KEY-----")).expect("valid pattern")
});
static BLOCK_END: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!("-----", "END", " [A-Z0-9 ]*PRIVATE KEY-----")).expect("valid pattern")
});
static FENCE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^ {0,3}(?:```|~~~)").expect("valid pattern"));

/// Every key pattern needs at least this many characters in a row from [A-Za-z0-9_-].
const SHORTEST_KEY: usize = 15;

/// Whether the text could hold a key or the first line of a key block. Most text has neither,
/// and this check is far cheaper than compiling the patterns, which a search would otherwise do
/// just to print plain passages.
fn may_hold_key(text: &str) -> bool {
    if text.contains(concat!("PRIVATE KEY", "-----")) {
        return true;
    }
    let mut run = 0;
    text.bytes().any(|byte| {
        run = if byte.is_ascii_alphanumeric() || matches!(byte, b'_' | b'-') {
            run + 1
        } else {
            0
        };
        run >= SHORTEST_KEY
    })
}

fn word_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_'
}

/// Replace the keys in one line. A key must start at a word edge, like Python's
/// (?<![A-Za-z0-9_]) lookbehind, so text such as "risk-1026-notes" is left alone.
fn tokens(line: &str) -> (Cow<'_, str>, usize) {
    let mut output = String::new();
    let mut copied = 0;
    let mut start = 0;
    let mut count = 0;
    while let Some(found) = TOKENS.find_at(line, start) {
        let at = found.start();
        if at > 0 && word_byte(line.as_bytes()[at - 1]) {
            start = at + line[at..].chars().next().map_or(1, char::len_utf8);
            continue;
        }
        output.push_str(&line[copied..at]);
        output.push_str(REDACTED);
        copied = found.end();
        start = copied;
        count += 1;
    }
    if count == 0 {
        return (Cow::Borrowed(line), 0);
    }
    output.push_str(&line[copied..]);
    (Cow::Owned(output), count)
}

fn blank(line: &str) -> bool {
    line.trim_matches([' ', '\t']).is_empty()
}

/// For each line, the index of the last line of a key block that starts there. A complete block
/// runs through its end line, as long as no blank line comes first, even past a stray code fence.
/// A block with no end line stops before the next blank line or code fence. Built in one backward
/// pass, so many block starts in one note never cost more than one scan.
fn block_ends(lines: &[&str]) -> Vec<usize> {
    let size = lines.len();
    let (mut blank_at, mut end_at, mut fence_at) = (size, size, size);
    let mut ends = vec![0; size];
    for (index, line) in lines.iter().enumerate().rev() {
        let is_end = BLOCK_END.is_match(line);
        ends[index] = if is_end {
            index
        } else if end_at < blank_at {
            end_at
        } else {
            blank_at.min(fence_at) - 1
        };
        if blank(line) {
            blank_at = index;
        }
        if is_end {
            end_at = index;
        }
        if FENCE.is_match(line) {
            fence_at = index;
        }
    }
    ends
}

/// Each line with keys replaced, and how many replacements each line got. A private key block is
/// replaced line by line from its first line through its end line. When the end line is missing,
/// it stops at the next blank line or code fence, which stays as it is. Each block line counts once.
pub fn redact_lines<'a>(lines: impl IntoIterator<Item = &'a str>) -> Vec<(Cow<'a, str>, usize)> {
    let lines: Vec<&str> = lines.into_iter().collect();
    let mut output = Vec::with_capacity(lines.len());
    let mut ends = None;
    let mut index = 0;
    while index < lines.len() {
        let line = lines[index];
        if BLOCK_START.is_match(line) {
            let last = ends.get_or_insert_with(|| block_ends(&lines))[index].max(index);
            output.extend((index..=last).map(|_| (Cow::Borrowed(REDACTED), 1)));
            index = last + 1;
            continue;
        }
        output.push(tokens(line));
        index += 1;
    }
    output
}

/// The text with keys replaced, borrowed when nothing changed.
pub fn redact_text(text: &str) -> Cow<'_, str> {
    if !may_hold_key(text) || (!TOKENS.is_match(text) && !BLOCK_START.is_match(text)) {
        return Cow::Borrowed(text);
    }
    let lines = redact_lines(text.split('\n'));
    Cow::Owned(
        lines
            .iter()
            .map(|(line, _)| line.as_ref())
            .collect::<Vec<_>>()
            .join("\n"),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_quick_check_lets_the_shortest_keys_through() {
        for (prefix, length) in [
            ("sk-", 20),
            ("rk_test_", 16),
            ("AIza", 30),
            ("hf_", 30),
            ("xai-", 20),
            ("ghs_", 30),
            ("github_pat_", 30),
            ("glpat-", 20),
            ("npm_", 30),
            ("xoxb-", 10),
            ("ASIA", 16),
        ] {
            let key = format!("{prefix}{}", "A".repeat(length));
            assert_eq!(
                redact_text(&format!("a {key} b")),
                "a [redacted] b",
                "{prefix}"
            );
            let short = format!("a {prefix}{} b", "A".repeat(length - 1));
            assert_eq!(redact_text(&short), short, "{prefix}");
        }
        assert!(!may_hold_key(&format!(
            "{} {}",
            "a-".repeat(7),
            "b_".repeat(7)
        )));
        assert!(may_hold_key(&"a-".repeat(8)));
        let begin = concat!("-----", "BEGIN", " RSA PRIVATE KEY-----");
        assert_eq!(
            redact_text(&format!("x\n{begin}\nAB\n\ny")),
            "x\n[redacted]\n[redacted]\n\ny"
        );
    }

    #[test]
    fn keys_need_a_word_edge_and_blocks_redact_every_line() {
        let key = format!("gh{}_{}", "p", "Q7".repeat(18));
        let text = format!("a {key} b\nx{key}\nrisk-1026-notes\nfoo/{key}");
        assert_eq!(
            redact_text(&text),
            format!("a [redacted] b\nx{key}\nrisk-1026-notes\nfoo/[redacted]")
        );
        let begin = concat!("-----", "BEGIN", " OPENSSH PRIVATE KEY-----");
        let end = concat!("-----", "END", " OPENSSH PRIVATE KEY-----");
        let lines = redact_lines([
            begin, "AAAA", end, "after", begin, "BBBB", " ", "free", "```", begin, "CCCC", "  ```",
            "out", "", begin, "DDDD", "```", "EEEE", end, "tail",
        ]);
        let counts: Vec<_> = lines.iter().map(|(_, count)| *count).collect();
        assert_eq!(
            counts,
            [1, 1, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0, 0, 0, 1, 1, 1, 1, 1, 0]
        );
        assert_eq!(lines[3].0, "after");
        assert_eq!(lines[7].0, "free");
        assert_eq!(lines[11].0, "  ```");
        assert_eq!(lines[12].0, "out");
        // A complete block stays redacted past a stray fence line.
        assert_eq!(lines[16].0, "[redacted]");
        assert_eq!(lines[17].0, "[redacted]");
        assert_eq!(lines[19].0, "tail");
    }
}
