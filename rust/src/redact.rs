//! Replace keys and passwords with [redacted], keeping every line, by the same rules as the Python
//! CLI (src/brain_cli/redact.py). Both CLIs apply them before indexing, so the index never
//! stores what they replace, and again to everything they print.

use std::{borrow::Cow, ops::Range, sync::LazyLock};

use regex::Regex;
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const REDACTED: &str = "[redacted]";

/// A key with a common beginning must start at a word edge, so text such as "risk-1026-notes" is left
/// alone. The others are hidden after any character, as in _ghp_..._ or after the \n of a JSON string.
static TOKENS: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"(?-u:\b{start-half})(?:",
        r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
        r"|hf_[A-Za-z0-9]{30,}",
        r"|xai-[A-Za-z0-9]{20,}",
        r"|npm_[A-Za-z0-9]{30,}",
        r"|[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
        ")",
        r"|AIza[0-9A-Za-z_-]{30,}",
        r"|gh[pousr]_[A-Za-z0-9]{30,}",
        r"|github_pat_[A-Za-z0-9_]{30,}",
        r"|glpat-[A-Za-z0-9_-]{20,}",
        r"|xox[abprs]-[A-Za-z0-9-]{10,}",
        r"|(?:AKIA|ASIA)[0-9A-Z]{16}",
    ))
    .expect("valid token pattern")
});
// Built from parts so this file does not look like a key block itself. PGP armor adds " BLOCK",
// and PGP 2 wrote SECRET for PRIVATE. SSH2 keys have four dashes and spaces, and an editor may have
// joined dashes into longer ones.
static BLOCK_START: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        "[-\u{2013}\u{2014}]{2} ?",
        "BEGIN",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?[-\u{2013}\u{2014}]{2}"
    ))
    .expect("valid pattern")
});
static BLOCK_END: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        "[-\u{2013}\u{2014}]{2} ?",
        "END",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?[-\u{2013}\u{2014}]{2}"
    ))
    .expect("valid pattern")
});
static FENCE: LazyLock<Regex> =
    LazyLock::new(|| Regex::new("^ {0,3}(?:```|~~~)").expect("valid pattern"));

/// A secret that only its name gives away: "password: X", "the password for the gate is X",
/// "API key = X". One line break may stand where a space can. The same pattern as in redact.py.
static SECRET: LazyLock<Regex> = LazyLock::new(|| {
    const GAP: &str = r"(?:[ \t]+(?:\n[ \t>]*)?|\n[ \t>]*)";
    Regex::new(&[
        r"((?i-u:password|passwd|passphrase|passcode|pwd|pass|pw",
        r"|(?:api|access|secret|auth|private|client|signing|encryption|webhook|bearer|account)[ _-]?(?:key|token|secret)",
        r#"|bearer|secret|token))[sS]?["'`*_]{0,3}"#,
        &format!(r"(?:{GAP}(?i-u:for|of|on|at|to|in)(?:{GAP}[^ \t\n:=|]{{1,30}}){{1,5}}?)?"),
        &format!(r#"([ \t]*(?:=>|->|:=|[:=|])["*_]{{0,3}}{GAP}?|[ \t]+--?>?[ \t]+"#),
        &format!(
            r"|{GAP}(?i-u:is|was|are|were|became|(?:(?:is|was|has been|got)[ \t]+)?(?:changed|set|reset|updated|rotated)?[ \t]*to)"
        ),
        &format!(r"(?:{GAP}(?i-u:now|still|currently|just|set to|changed to))?{GAP}|{GAP})"),
        r#"[*_=~]{0,3}("[^"\n]{4,200}"|'[^'\n]{4,200}'|`[^`\n]{4,200}`|[^ \t\n\r"'`][^ \t\n\r"`]{5,199})"#,
    ]
    .concat())
    .expect("valid secret pattern")
});
const PASSWORDS: [&str; 7] = [
    "password",
    "passwd",
    "passphrase",
    "passcode",
    "pwd",
    "pass",
    "pw",
];
/// Names that are also parts of other words, such as compass.
const SHORT_NAMES: [&str; 6] = ["pwd", "pass", "pw", "secret", "token", "bearer"];
/// scheme://user:password@host
static LOGIN: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r#"://[^ \t\n\r/:@"'<>]*:([^ \t\n\r/@]+)@"#).expect("valid pattern")
});
/// What a note writes after "password is" and the like that is no secret, though it has digits or
/// symbols: a date, a version, "16-character", an e-mail address, a file name, a variable, a
/// function call.
static PLAIN: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(concat!(
        r"^(?:[0-9]{4}-[0-9]{2}(?:-[0-9]{2}.*)?|v?[0-9]+(?:\.[0-9]+)+|[0-9]{1,3}-?[a-z]+(?:-[a-z]+)*",
        r"|[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+|[A-Za-z0-9_./-]+\.[a-z]{2,4}",
        r"|\$[A-Z_][A-Z0-9_]*|[<\[{].*|\$[{(].*|.*://.*|[A-Za-z_][A-Za-z0-9_.]*\(.*)$"
    ))
    .expect("valid pattern")
});
static LONG_RUN: LazyLock<Regex> = LazyLock::new(|| {
    Regex::new(r"[A-Za-z0-9+/]{16,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
        .expect("valid pattern")
});
/// What can follow a value in a sentence, a list or a table.
const TRAILING: &[char] = &[
    '.', ',', ';', ':', ')', ']', '}', '>', '|', '*', '_', '=', '~',
];
const HINTS: [&[u8]; 7] = [
    b"pass", b"pw", b"secret", b"token", b"key", b"bearer", b"://",
];

/// Every key pattern needs at least this many characters in a row from [A-Za-z0-9_-], not counting
/// a line end inside a broken one.
const SHORTEST_KEY: usize = 15;

/// Whether the text could hold a key or the first line of a key block. Most text has neither,
/// and this check is far cheaper than compiling the patterns, which a search would otherwise do
/// just to print plain passages.
fn may_hold_key(text: &str) -> bool {
    // Every key block start line holds one of these, also when it was wrapped.
    if text.contains("PRIVATE") || text.contains("SECRET") {
        return true;
    }
    // A line end inside a broken token does not end the run, nor do the spaces and marks around it.
    let (mut run, mut spaced, mut broken) = (0, false, false);
    text.bytes().any(|byte| {
        match byte {
            b'\n' => (spaced, broken) = (false, true),
            b' ' | b'\t' | b'>' if broken => {}
            b' ' | b'\t' | b'\\' => spaced = true,
            _ if token_byte(byte) => {
                run = if spaced { 1 } else { run + 1 };
                (spaced, broken) = (false, false);
            }
            _ => (run, spaced, broken) = (0, false, false),
        }
        run >= SHORTEST_KEY
    })
}

fn may_name_secret(text: &str) -> bool {
    let bytes = text.as_bytes();
    bytes.iter().enumerate().any(|(index, byte)| {
        HINTS.iter().any(|hint| {
            hint[0] == byte.to_ascii_lowercase()
                && bytes[index..]
                    .get(..hint.len())
                    .is_some_and(|word| word.eq_ignore_ascii_case(hint))
        })
    })
}

fn token_byte(byte: u8) -> bool {
    word_byte(byte) || byte == b'-'
}

fn word_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_'
}

/// The next key at or after a position.
fn next_token(line: &str, from: usize) -> Option<Range<usize>> {
    TOKENS.find_at(line, from).map(|found| found.range())
}

/// The text with the given parts, in order, replaced.
fn without(text: &str, parts: &[Range<usize>]) -> String {
    let mut output = String::with_capacity(text.len());
    let mut copied = 0;
    for part in parts {
        output.push_str(&text[copied..part.start]);
        output.push_str(REDACTED);
        copied = part.end;
    }
    output.push_str(&text[copied..]);
    output
}

/// Replace the keys in one line and return how many there were.
fn hide_tokens(line: &mut Cow<'_, str>) -> usize {
    let mut found = Vec::new();
    while let Some(token) = next_token(line, found.last().map_or(0, |last: &Range<usize>| last.end))
    {
        found.push(token);
    }
    if !found.is_empty() {
        *line = Cow::Owned(without(line, &found));
    }
    found.len()
}

fn digit(text: &str) -> bool {
    text.bytes().any(|byte| byte.is_ascii_digit())
}

fn capital_inside(text: &str) -> bool {
    text.as_bytes()
        .windows(2)
        .any(|pair| pair[0].is_ascii_lowercase() && pair[1].is_ascii_uppercase())
}

/// Whether text has a digit and a letter, as nearly every key has and few words do.
fn mixed(text: &str) -> bool {
    digit(text) && text.bytes().any(|byte| byte.is_ascii_alphabetic())
}

/// Where the next line carries on a token that a line end broke, also quoted or indented.
fn rest_of_token(line: &str) -> Option<Range<usize>> {
    let start = line.len() - unindented(line).len();
    let bytes = &line.as_bytes()[start..];
    let dash = usize::from(bytes.first() == Some(&b'-'));
    if !bytes.get(dash).is_some_and(|byte| word_byte(*byte)) {
        return None;
    }
    let length = bytes.iter().take_while(|byte| token_byte(**byte)).count();
    Some(start..start + length)
}

/// Replace a token that starts on this line and goes on after its line end, and count each part.
/// A backslash may stand before the line end. A token that is already complete on its first line
/// takes in the start of the next one only if that has 8 characters with a digit and a letter, so
/// that no word is hidden.
fn hide_broken_token(lines: &mut [Cow<'_, str>], counts: &mut [usize], mut index: usize) {
    const LINE_END: [char; 3] = [' ', '\t', '\\'];
    if index + 1 == lines.len() {
        return;
    }
    let line = lines[index].trim_end_matches(LINE_END);
    let word = line.rfind([' ', '\t']).map_or(0, |space| space + 1);
    let edge = line.len() - word;
    let Some(mut rest) = rest_of_token(&lines[index + 1]).filter(|_| edge > 0) else {
        return;
    };
    if edge + rest.len() < SHORTEST_KEY || BLOCK_START.is_match(&lines[index + 1]) {
        return;
    }
    let joined = [&line[word..], &lines[index + 1][rest.clone()]].concat();
    let mut token = 0..0;
    while token.end <= edge {
        let Some(next) = next_token(&joined, token.end) else {
            return;
        };
        token = next;
    }
    if token.start >= edge {
        return;
    }
    let (whole, part) = (&joined[token.clone()], &joined[edge..token.end]);
    if next_token(&joined[..edge], token.start).is_some() {
        if part.len() < 8 || !mixed(part) {
            return;
        }
    } else if !digit(whole)
        && !capital_inside(whole)
        && whole.bytes().any(|byte| byte.is_ascii_lowercase())
    {
        return; // words with hyphens, such as "sk-learn" before a line that starts with a long word
    }
    let fixed_length = whole.starts_with("AKIA") || whole.starts_with("ASIA");
    rest.end = rest.start + part.len();
    let first = format!("{}{REDACTED}", &line[..word + token.start]);
    lines[index] = Cow::Owned(first);
    counts[index] += 1;
    loop {
        index += 1;
        let ended = !lines[index][rest.end..].trim_matches(LINE_END).is_empty();
        lines[index] = Cow::Owned(without(&lines[index], &[rest]));
        counts[index] += 1;
        // A long token can fill more lines. An AWS key ID has a fixed length, so it cannot.
        if ended || fixed_length || index + 1 == lines.len() {
            return;
        }
        let next = &lines[index + 1];
        match rest_of_token(next) {
            Some(range)
                if range.len() >= 8
                    && mixed(&next[range.clone()])
                    && !BLOCK_START.is_match(next) =>
            {
                rest = range;
            }
            _ => return,
        }
    }
}

/// Whether the text after a secret's name looks like the secret and not like a word about it.
fn secret_value(name: &str, value: &str) -> bool {
    if PLAIN.is_match(value) {
        return false;
    }
    if PASSWORDS.contains(&name) {
        let symbol_inside = value
            .as_bytes()
            .windows(2)
            .any(|pair| b"!@#$%^&*+=?~".contains(&pair[0]) && pair[1].is_ascii_alphanumeric());
        return value.chars().count() >= 6
            && (mixed(value) || symbol_inside || value.bytes().all(|byte| byte.is_ascii_digit()));
    }
    LONG_RUN.find(value).is_some_and(|run| {
        let run = run.as_str();
        mixed(run) && (!run.contains('/') || run.bytes().any(|byte| byte.is_ascii_uppercase()))
    })
}

/// Where the text holds passwords and keys that only their name or place gives away, in order.
fn named_secrets(text: &str) -> Vec<Range<usize>> {
    if !may_name_secret(text) {
        return Vec::new();
    }
    let mut spans: Vec<Range<usize>> = LOGIN
        .captures_iter(text)
        .filter_map(|found| found.get(1))
        .filter(|password| !password.as_str().starts_with("[redacted"))
        .map(|password| password.range())
        .collect();
    let mut start = 0;
    while let Some(found) = SECRET.captures_at(text, start) {
        let mut value = found.get(3).expect("the value always takes part").range();
        start = value.start;
        let name = found[1].to_ascii_lowercase();
        let name = name.as_str();
        let joint = found[2].trim_matches([' ', '\t', '\n', '>']);
        let at = found.get(0).map_or(0, |all| all.start());
        let inside_word = at > 0 && {
            let before = text.as_bytes()[at - 1];
            before.is_ascii_digit() || SHORT_NAMES.contains(&name) && before.is_ascii_alphabetic()
        };
        let quoted = text[value.start..].starts_with(['"', '\'', '`']);
        if inside_word
            // No "is" or ":" in between, as in "password reset2026". A quoted value needs none.
            || joint.is_empty() && name != "bearer" && !(quoted && PASSWORDS.contains(&name))
            || ["pass", "pw", "secret", "token"].contains(&name) && !joint.contains([':', '=', '|'])
        {
            continue;
        }
        let secret = if quoted {
            value = value.start + 1..value.end - 1;
            text[value.clone()]
                .split([' ', '\t'])
                .any(|word| secret_value(name, word.trim_end_matches(TRAILING)))
        } else {
            let secret = secret_value(name, text[value.clone()].trim_end_matches(TRAILING));
            if secret {
                // SECRET takes 200 characters, so that no text makes it scan in circles.
                let rest = &text[value.end..];
                value.end += rest
                    .find([' ', '\t', '\n', '\r', '"', '`'])
                    .unwrap_or(rest.len());
                value.end = value.start + text[value.clone()].trim_end_matches(TRAILING).len();
            }
            secret
        };
        if secret {
            start = value.end;
            spans.push(value);
        }
    }
    spans.sort_by_key(|span| (span.start, span.end));
    let mut end = 0;
    spans.retain(|span| {
        let clear = span.start >= end;
        if clear {
            end = span.end;
        }
        clear
    });
    spans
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

/// The base64 word that a line holds with nothing else but an indent, a list or table mark.
fn key_word(line: &str) -> Option<&str> {
    let mut data = unindented(line);
    let unmarked = data.trim_start_matches(['-', '*', '#', '|']);
    let digits = data.bytes().take_while(u8::is_ascii_digit).count();
    if unmarked.len() < data.len() {
        data = unmarked.trim_start_matches([' ', '\t']);
    } else if (1..=4).contains(&digits)
        && let Some(rest) = data[digits..].strip_prefix(['.', ')'])
        && rest.starts_with([' ', '\t'])
    {
        data = rest.trim_start_matches([' ', '\t']);
    }
    let data = data.trim_end_matches([' ', '\t', '|']);
    let base64 = |byte: u8| byte.is_ascii_alphanumeric() || matches!(byte, b'+' | b'/' | b'=');
    (!data.is_empty() && data.bytes().all(base64)).then_some(data)
}

/// Whether a key block starts on this line, also when its start line was wrapped onto the next one.
fn block_starts(lines: &[Cow<'_, str>], index: usize) -> bool {
    let line = &lines[index];
    if !line.contains("BEGIN") {
        return false;
    }
    BLOCK_START.is_match(line)
        || index + 1 < lines.len()
            && BLOCK_START.is_match(&format!(
                "{} {}",
                line.trim_end_matches([' ', '\t']),
                unindented(&lines[index + 1])
            ))
}

/// For each line, the index of the last line of a key block that starts there. A complete block
/// runs through its end line, as long as no blank line ends it first, even past a stray code fence.
/// A block with no end line stops before that blank line or the next code fence. A blank line ends a
/// block unless the key goes on after it: with a line of 16 or more base64 characters, with a
/// shorter one that only others and the end line follow, with the end line, or with armor header
/// lines before any of these. So a key keeps the blank line that PGP and encrypted PEM put after
/// their headers, and the ones that pasting put between its lines, and prose after a start line
/// stays. Built in one backward pass, so many block starts in one note never cost more than one
/// scan.
fn block_ends(lines: &[Cow<'_, str>]) -> Vec<usize> {
    let size = lines.len();
    // For the lines after index: the next blank line that ends a block, the next end line and code
    // fence, and whether the next line with text carries on a key or is among the last of one.
    let (mut blank_at, mut end_at, mut fence_at) = (size, size, size);
    let (mut goes_on, mut closes) = (false, false);
    let mut ends = vec![0; size];
    for (index, line) in lines.iter().enumerate().rev() {
        let is_end = BLOCK_END.is_match(line);
        ends[index] = if is_end {
            index
        } else if end_at < blank_at {
            end_at
        } else {
            (blank_at.min(fence_at)).saturating_sub(1)
        };
        if blank(line) {
            if !goes_on {
                blank_at = index;
            }
            continue;
        }
        // Base64 mixes digits, signs and capitals into its words, unlike "internationalization".
        let word = key_word(line).filter(|word| {
            word.bytes()
                .any(|byte| byte.is_ascii_digit() || matches!(byte, b'+' | b'/' | b'='))
                || capital_inside(word)
        });
        closes = is_end || word.is_some() && closes;
        goes_on =
            closes || word.is_some_and(|word| word.len() >= 16) || goes_on && armor_header(line);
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
/// it stops at the next blank line or code fence, which stays as it is. A blank line with more of the
/// key after it does not end a block; see block_ends().
/// Each block line counts once, and so does each part of a token broken over lines.
fn redact_lines<'a>(lines: impl IntoIterator<Item = &'a str>) -> Vec<(Cow<'a, str>, usize)> {
    let mut lines: Vec<Cow<'a, str>> = lines.into_iter().map(Cow::Borrowed).collect();
    let mut counts = vec![0; lines.len()];
    let mut ends = None;
    let mut index = 0;
    while index < lines.len() {
        if block_starts(&lines, index) {
            let last = ends.get_or_insert_with(|| block_ends(&lines))[index].max(index);
            for line in index..=last {
                lines[line] = Cow::Borrowed(REDACTED);
                counts[line] = 1;
            }
            index = last;
        } else {
            hide_broken_token(&mut lines, &mut counts, index);
            counts[index] += hide_tokens(&mut lines[index]);
        }
        index += 1;
    }
    let text = lines.join("\n");
    let spans = named_secrets(&text);
    if !spans.is_empty() {
        let (mut line, mut end) = (0, 0);
        for span in &spans {
            line += text[end..span.start].matches('\n').count();
            counts[line] += 1;
            end = span.end;
        }
        let clean = without(&text, &spans);
        lines = clean
            .split('\n')
            .map(|line| Cow::Owned(line.into()))
            .collect();
    }
    lines.into_iter().zip(counts).collect()
}

/// The text with keys replaced, borrowed when nothing changed. A final newline ends the last
/// line, as it does for the indexers, instead of adding an empty one.
pub fn redact_text(text: &str) -> Cow<'_, str> {
    if !may_hold_key(text) && !may_name_secret(text) {
        return Cow::Borrowed(text);
    }
    let body = text.strip_suffix('\n').unwrap_or(text);
    let lines = redact_lines(body.split('\n'));
    if lines.iter().all(|(_, count)| *count == 0) {
        return Cow::Borrowed(text);
    }
    let mut redacted = lines
        .iter()
        .map(|(line, _)| line.as_ref())
        .collect::<Vec<_>>()
        .join("\n");
    redacted.push_str(&text[body.len()..]);
    Cow::Owned(redacted)
}

/// The path as results show it. A key in it is replaced, with six digits of the path's hash, so that
/// two such files keep different cites and the Python CLI's read_note and recall find them again.
pub fn redact_path(path: &str) -> Cow<'_, str> {
    match redact_text(path) {
        Cow::Borrowed(path) => Cow::Borrowed(path),
        Cow::Owned(masked) => {
            let digest = format!("{:x}", Sha256::digest(path));
            Cow::Owned(masked.replace(REDACTED, &format!("[redacted-{}]", &digest[..6])))
        }
    }
}

/// Redact every text in a JSON value.
pub fn redact_all(value: &mut Value) {
    match value {
        Value::String(text) => {
            if let Cow::Owned(clean) = redact_text(text) {
                *text = clean;
            }
        }
        Value::Array(values) => values.iter_mut().for_each(redact_all),
        Value::Object(fields) => fields.values_mut().for_each(redact_all),
        _ => {}
    }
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
        assert_eq!(key_word("  > lQVYBGkiln "), Some("lQVYBGkiln"));
        assert_eq!(key_word("12. MIIE+/=="), Some("MIIE+/=="));
        assert_eq!(key_word("| - MIIE |"), None);
        assert_eq!(key_word("The kiln schedule moved"), None);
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
        let common = format!("s{}-{}", "k", "Q7".repeat(18));
        let text = format!("a {key} b\nx{common}\nrisk-1026-notes\nfoo/{key}\n_{key}_");
        assert_eq!(
            redact_text(&text),
            format!("a [redacted] b\nx{common}\nrisk-1026-notes\nfoo/[redacted]\n_[redacted]_")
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
