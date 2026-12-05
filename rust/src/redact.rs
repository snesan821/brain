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

/// Each line with keys replaced, and how many replacements each line got. A private key
/// block is replaced line by line from its first line through its end line, or, when the end
/// line is missing, up to the next blank line or code fence, which stays as it is. Each block
/// line counts once.
pub fn redact_lines<'a>(lines: impl IntoIterator<Item = &'a str>) -> Vec<(Cow<'a, str>, usize)> {
    let mut output = Vec::new();
    let mut inside = false;
    for line in lines {
        if inside {
            if blank(line) || FENCE.is_match(line) {
                inside = false;
            } else {
                output.push((Cow::Borrowed(REDACTED), 1));
                inside = !BLOCK_END.is_match(line);
                continue;
            }
        }
        if BLOCK_START.is_match(line) {
            output.push((Cow::Borrowed(REDACTED), 1));
            inside = !BLOCK_END.is_match(line);
            continue;
        }
        output.push(tokens(line));
    }
    output
}

/// The text with keys replaced, borrowed when nothing changed.
pub fn redact_text(text: &str) -> Cow<'_, str> {
    if !TOKENS.is_match(text) && !BLOCK_START.is_match(text) {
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
            "out",
        ]);
        let counts: Vec<_> = lines.iter().map(|(_, count)| *count).collect();
        assert_eq!(counts, [1, 1, 1, 0, 1, 1, 0, 0, 0, 1, 1, 0, 0]);
        assert_eq!(lines[3].0, "after");
        assert_eq!(lines[7].0, "free");
        assert_eq!(lines[11].0, "  ```");
        assert_eq!(lines[12].0, "out");
    }
}
