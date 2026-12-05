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
// Built from parts so this file does not look like a key block itself. PGP armor adds " BLOCK",
// and PGP 2 wrote SECRET for PRIVATE.
static BLOCK_START: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        "-----",
        "BEGIN",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
    ))
    .expect("valid pattern")
});
static BLOCK_END: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        "-----",
        "END",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----"
    ))
    .expect("valid pattern")
});
static FENCE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^ {0,3}(?:```|~~~)").expect("valid pattern"));

/// Every key pattern needs at least this many characters in a row from [A-Za-z0-9_-].
const SHORTEST_KEY: usize = 15;

/// Whether the text could hold a key or the first line of a key block. Most text has neither,
/// and this check is far cheaper than compiling the patterns, which a search would otherwise do
/// just to print plain passages.
fn may_hold_key(text: &str) -> bool {
    // Every key block start line holds one of these, with or without PGP's " BLOCK" after it.
    if text.contains("PRIVATE KEY") || text.contains("SECRET KEY") {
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

/// The line without the spaces, tabs and quote marks that indent a key in a list or blockquote.
fn unindented(line: &str) -> &str {
    line.trim_start_matches([' ', '\t', '>'])
}

/// An armor header line, such as "Version: GnuPG" in a PGP key or "Proc-Type: 4,ENCRYPTED" in
/// PEM: a letter, then letters, digits or hyphens, then ": ", also when the key is indented.
fn armor_header(line: &str) -> bool {
    let bytes = unindented(line).as_bytes();
    let name = bytes
        .iter()
        .take_while(|byte| byte.is_ascii_alphanumeric() || **byte == b'-')
        .count();
    bytes.first().is_some_and(u8::is_ascii_alphabetic) && bytes[name..].starts_with(b": ")
}

/// A line of key data: at least 16 base64 characters, with nothing else but indentation.
fn key_data(line: &str) -> bool {
    let data = unindented(line).trim_end_matches([' ', '\t']);
    data.len() >= 16
        && data
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || matches!(byte, b'+' | b'/' | b'='))
}

/// For each line, the index of the last line of a key block that starts there. A complete block
/// runs through its end line, as long as no blank line comes first, even past a stray code fence.
/// A block with no end line stops before the next blank line or code fence. The blank line right
/// after the start line, or after armor header lines that follow it, is part of the block when a
/// line of key data follows it: PGP and encrypted PEM keys put one between their headers and the
/// key data. Prose after a start line keeps its blank line and stays. Built in one backward pass,
/// so many block starts in one note never cost more than one scan.
fn block_ends(lines: &[&str]) -> Vec<usize> {
    let size = lines.len();
    // For the lines after index: the next blank line, the blank line after that, the next blank
    // line reached through armor header lines only (or size), the next end line and code fence,
    // whether key data follows the next blank line, and whether the next line is key data.
    let (mut blank_at, mut after_blank, mut header_blank) = (size, size, size);
    let (mut end_at, mut fence_at) = (size, size);
    let (mut data_after_blank, mut next_is_data) = (false, false);
    let mut ends = vec![0; size];
    for (index, line) in lines.iter().enumerate().rev() {
        let stop = if header_blank == blank_at && blank_at < size && data_after_blank {
            after_blank
        } else {
            blank_at
        };
        let is_end = BLOCK_END.is_match(line);
        ends[index] = if is_end {
            index
        } else if end_at < stop {
            end_at
        } else {
            stop.min(fence_at) - 1
        };
        if blank(line) {
            after_blank = blank_at;
            blank_at = index;
            header_blank = index;
            data_after_blank = next_is_data;
        } else if !armor_header(line) {
            header_blank = size;
        }
        next_is_data = key_data(line);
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
/// it stops at the next blank line or code fence, which stays as it is. A blank line that only
/// follows the start line and its armor headers, and comes before key data, does not end a block.
/// Each block line counts once.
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

/// The text with keys replaced, borrowed when nothing changed. A final newline ends the last
/// line, as it does for the indexers, instead of adding an empty one.
pub fn redact_text(text: &str) -> Cow<'_, str> {
    if !may_hold_key(text) || (!TOKENS.is_match(text) && !BLOCK_START.is_match(text)) {
        return Cow::Borrowed(text);
    }
    let body = text.strip_suffix('\n').unwrap_or(text);
    let lines = redact_lines(body.split('\n'));
    let mut redacted = lines
        .iter()
        .map(|(line, _)| line.as_ref())
        .collect::<Vec<_>>()
        .join("\n");
    redacted.push_str(&text[body.len()..]);
    Cow::Owned(redacted)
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
    fn pgp_and_encrypted_pem_blocks_keep_their_header_blank_line() {
        let pgp_begin = concat!("-----", "BEGIN", " PGP PRIVATE KEY BLOCK-----");
        let pgp_end = concat!("-----", "END", " PGP PRIVATE KEY BLOCK-----");
        let begin = concat!("-----", "BEGIN", " RSA PRIVATE KEY-----");
        let texts = |lines: &[&str]| -> Vec<String> {
            redact_lines(lines.iter().copied())
                .into_iter()
                .map(|(line, _)| line.into_owned())
                .collect()
        };
        let r = REDACTED;
        assert_eq!(
            texts(&[
                "intro",
                pgp_begin,
                "",
                "lQVYBGkilnABCDEFGH",
                "=Ab12",
                pgp_end,
                "after"
            ]),
            ["intro", r, r, r, r, r, "after"]
        );
        // Armor headers, then the blank line; the next blank line still ends a block with no end.
        let headers = [
            begin,
            "Proc-Type: 4,ENCRYPTED",
            "DEK-Info: AES-128-CBC,00",
            "",
        ];
        assert_eq!(
            texts(&[&headers[..], &["MIIEkilnABCD+/EFGH==", "", "after"]].concat()),
            [r, r, r, r, r, "", "after"]
        );
        // Indented by a list or a blockquote, PGP 2's SECRET markers, and key data after the blank.
        let secret_begin = concat!("-----", "BEGIN", " PGP SECRET KEY BLOCK-----");
        let secret_end = concat!("-----", "END", " PGP SECRET KEY BLOCK-----");
        for indent in ["    ", "  ", "> ", "\t", " > "] {
            let lines = [
                format!("{indent}{begin}"),
                format!("{indent}Proc-Type: 4,ENCRYPTED"),
                format!("{indent}DEK-Info: AES-128-CBC,00"),
                indent.trim_end().to_string(),
                format!("{indent}MIIEkilnABCD+/EFGH=="),
                format!("{indent}MIIEkilnABCD"),
                String::new(),
                "after".to_string(),
            ];
            let lines: Vec<&str> = lines.iter().map(String::as_str).collect();
            assert_eq!(texts(&lines), [r, r, r, r, r, r, "", "after"], "{indent:?}");
        }
        assert_eq!(
            texts(&[
                secret_begin,
                "Version: 2.6.3i",
                "",
                "lQVYBGkilnABCDEFGH",
                secret_end,
                "after"
            ]),
            [r, r, r, r, r, "after"]
        );
        assert!(may_hold_key(secret_begin) && !may_hold_key("a secret key"));
        // A start line written in prose: the paragraph after its blank line is not key data.
        let kiln = "The kiln schedule moved to Tuesday. It needs two people.";
        assert_eq!(
            texts(&["Keys start with", begin, "", kiln, "", "end"]),
            ["Keys start with", r, "", kiln, "", "end"]
        );
        assert_eq!(
            texts(&[pgp_begin, "Comment: x", "", "kiln", "", "end"]),
            [r, r, "", "kiln", "", "end"]
        );
        assert!(key_data("  > lQVYBGkilnABCDEFGH ") && key_data("MIIEkilnABCD+/EFGH=="));
        assert!(!key_data("lQVYBGkilnABCDE") && !key_data("The kiln schedule moved"));
        // After a line that is not a header, a blank line ends the block as before.
        assert_eq!(
            texts(&[pgp_begin, "lQVY", "", "after", pgp_end]),
            [r, r, "", "after", pgp_end]
        );
        assert!(may_hold_key(pgp_begin));
        // A final newline ends the last line; it does not add a blank line to the block.
        assert_eq!(redact_text(&format!("{pgp_begin}\n")), format!("{r}\n"));
        assert!(armor_header("Version: GnuPG") && armor_header("DEK-Info: x"));
        assert!(armor_header("    Comment: x") && armor_header("> Version: x"));
        assert!(!armor_header("9x: y") && !armor_header("Version:x") && !armor_header(": x"));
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
