//! Replace passwords, keys and codes with [redacted], keeping every line, by the same rules as the Python
//! CLI (src/brain_cli/redact.py), function by function: what each one is for is written there. Both CLIs read the
//! words and patterns from src/brain_cli/redact_rules.txt, apply them before indexing, so the index never stores
//! what they replace, and again to everything they print. Places are bytes here and characters there; where a rule
//! counts characters, back(), ahead() and size() do it.

use std::{
    borrow::Cow,
    collections::{BTreeSet, HashMap, HashSet},
    ops::Range,
    sync::{
        LazyLock, OnceLock,
        atomic::{AtomicBool, Ordering},
    },
};

use aho_corasick::{AhoCorasick, AhoCorasickKind};
use regex_automata::{Anchored, Input, meta, util::captures::Captures};
use serde_json::Value;
use sha2::{Digest, Sha256};

pub const REDACTED: &str = "[redacted]";
const RULES: &str = include_str!("../../src/brain_cli/redact_rules.txt");

/// A pattern that is compiled when it is first used, since most text needs few of them.
struct Lazy {
    source: String,
    part: OnceLock<meta::Regex>,
    whole: OnceLock<meta::Regex>,
}

/// Where a pattern matched, with its groups.
struct Found {
    groups: Captures,
}

impl Found {
    fn range(&self, group: usize) -> Range<usize> {
        self.groups
            .get_group(group)
            .map_or(0..0, |span| span.start..span.end)
    }
    fn has(&self, group: usize) -> bool {
        self.groups.get_group(group).is_some()
    }
    fn start(&self) -> usize {
        self.range(0).start
    }
    fn end(&self) -> usize {
        self.range(0).end
    }
    fn text<'a>(&self, text: &'a str, group: usize) -> &'a str {
        &text[self.range(group)]
    }
}

impl Lazy {
    fn new(source: impl Into<String>) -> Self {
        Self {
            source: source.into(),
            part: OnceLock::new(),
            whole: OnceLock::new(),
        }
    }

    fn compile(source: &str) -> meta::Regex {
        let source = source.replace(r"\b", r"(?-u:\b)").replace(r"\Z", r"\z");
        meta::Regex::builder()
            .configure(meta::Config::new().nfa_size_limit(Some(100 << 20)))
            .build(&source)
            .expect("valid pattern")
    }

    fn part(&self) -> &meta::Regex {
        self.part.get_or_init(|| Self::compile(&self.source))
    }

    fn run(regex: &meta::Regex, text: &str, from: usize, to: usize, at: Anchored) -> Option<Found> {
        if from > to {
            return None;
        }
        let mut groups = regex.create_captures();
        let input = Input::new(&text[..to]).range(from..).anchored(at);
        regex.search_captures(&input, &mut groups);
        groups.is_match().then_some(Found { groups })
    }

    /// The first match in a part of the text; the text ends for it where the part ends.
    fn search(&self, text: &str, from: usize, to: usize) -> Option<Found> {
        Self::run(self.part(), text, from, to, Anchored::No)
    }

    fn at(&self, text: &str, from: usize, to: usize) -> Option<Found> {
        Self::run(self.part(), text, from, to, Anchored::Yes)
    }

    fn is_in(&self, text: &str) -> bool {
        self.part().is_match(text)
    }

    fn is_whole(&self, text: &str) -> bool {
        self.whole
            .get_or_init(|| Self::compile(&format!(r"\A(?:{})\z", self.source)))
            .is_match(text)
    }

    fn all(&self, text: &str, from: usize, to: usize) -> Vec<Found> {
        let (mut out, mut place) = (Vec::new(), from);
        while let Some(found) = self.search(text, place, to) {
            place = found.end();
            if found.start() == place {
                match text[place..to].chars().next() {
                    Some(letter) => place += letter.len_utf8(),
                    None => {
                        out.push(found);
                        break;
                    }
                }
            }
            out.push(found);
        }
        out
    }

    fn ranges(&self, text: &str) -> Vec<Range<usize>> {
        self.part()
            .find_iter(text)
            .map(|found| found.range())
            .collect()
    }
}

struct Token {
    beginning: &'static str,
    edged: bool,
    pattern: Lazy,
}

struct Command {
    doubtful: bool,
    /// The line must not speak of prices or postal codes.
    wary: bool,
    /// In which lines it is looked for: '#' with a number, '%' with letters and digits in one word, ' ' in all.
    lines: char,
    words: Vec<String>,
    pattern: Lazy,
}

struct Rules {
    words: HashMap<&'static str, HashSet<&'static str>>,
    patterns: HashMap<&'static str, Lazy>,
    /// Longest first.
    names: Vec<(String, char)>,
    tokens: Vec<Token>,
    commands: Vec<Command>,
    /// The first part of a token's beginning, with what must follow.
    halves: HashMap<&'static str, Vec<&'static str>>,
}

static ALL: LazyLock<Rules> = LazyLock::new(|| {
    let mut words: HashMap<&str, HashSet<&str>> = HashMap::new();
    let mut sources: HashMap<&str, String> = HashMap::new();
    let (mut names, mut tokens, mut commands) = (Vec::new(), Vec::new(), Vec::new());
    let (mut section, mut key) = ("", "");
    for line in RULES.split('\n') {
        if line.is_empty() || line.starts_with("# ") {
            continue;
        }
        if let Some(head) = line
            .strip_prefix('[')
            .and_then(|line| line.strip_suffix(']'))
        {
            let (kind, rest) = head.split_once(' ').unwrap_or((head, ""));
            if ["words", "pattern", "names", "tokens", "commands"].contains(&kind) {
                section = kind;
                key = rest.strip_suffix(" low").unwrap_or(rest);
                continue;
            }
        }
        match section {
            "words" => words
                .entry(key)
                .or_default()
                .extend(line.split_whitespace()),
            "names" => names.extend(
                line.split_whitespace()
                    .map(|name| (name.replace('_', " "), key.chars().next().unwrap_or('P'))),
            ),
            "pattern" => sources.entry(key).or_default().push_str(line),
            "tokens" => {
                let mut parts = line.splitn(3, ' ');
                let (beginning, edge) = (parts.next(), parts.next());
                tokens.push(Token {
                    beginning: beginning.unwrap_or_default(),
                    edged: edge == Some("e"),
                    pattern: Lazy::new(parts.next().unwrap_or_default()),
                });
            }
            _ => {
                let (needles, source) = line.split_once(' ').unwrap_or((line, ""));
                commands.push((needles, source));
            }
        }
    }
    let known = sources.clone();
    let whole = |source: &mut String| {
        while let Some(start) = source.find("{{") {
            let end = source[start..]
                .find("}}")
                .map_or(source.len(), |at| start + at);
            let inner = known[&source[start + 2..end]].clone();
            *source = format!("{}{}{}", &source[..start], inner, &source[end + 2..]);
        }
    };
    sources.values_mut().for_each(whole);
    let commands = commands
        .into_iter()
        .map(|(needles, source)| {
            let words = needles.trim_start_matches(['?', '~', '!', '#', '%']);
            let marks = &needles[..needles.len() - words.len()];
            let mut source = source.to_string();
            whole(&mut source);
            Command {
                doubtful: marks.contains('?'),
                wary: marks.contains('!'),
                lines: (marks.chars().next_back())
                    .filter(|mark| "#%".contains(*mark))
                    .unwrap_or(' '),
                words: (words.split(','))
                    .map(|word| word.replace("{{SPACE}}", " "))
                    .collect(),
                pattern: Lazy::new(source),
            }
        })
        .collect();
    names.sort_by_key(|(name, _)| (std::cmp::Reverse(name.chars().count()), name.clone()));
    let mut halves: HashMap<&str, Vec<&str>> = HashMap::new();
    for beginning in tokens
        .iter()
        .map(|token| token.beginning)
        .collect::<BTreeSet<_>>()
    {
        for size in 2..beginning.len() {
            halves
                .entry(&beginning[..size])
                .or_default()
                .push(&beginning[size..]);
        }
    }
    Rules {
        words,
        patterns: sources
            .into_iter()
            .map(|(key, source)| (key, Lazy::new(source)))
            .collect(),
        names,
        tokens,
        commands,
        halves,
    }
});

/// Set where many texts follow, as when notes are indexed: then one pattern for "any of these is in the text" pays for
/// the time that it takes to build. A search that prints ten passages looks for each word instead.
static MANY: AtomicBool = AtomicBool::new(false);

pub fn expect_many() {
    MANY.store(true, Ordering::Relaxed);
}

/// Whether one of the words may be in the text.
fn maybe(words: &LazyLock<AhoCorasick>, text: &str) -> bool {
    !MANY.load(Ordering::Relaxed) || words.is_match(text)
}

/// Whether so many letters of one kind stand in a row somewhere.
fn has_run(text: &str, least: usize, kind: impl Fn(u8) -> bool) -> bool {
    let mut run = 0;
    text.bytes().any(|byte| {
        run = if kind(byte) { run + 1 } else { 0 };
        run >= least
    })
}

/// A search for all of some words at once.
fn one_of<'a>(words: impl Iterator<Item = &'a str>) -> AhoCorasick {
    AhoCorasick::builder()
        .kind(Some(AhoCorasickKind::ContiguousNFA))
        .build(words)
        .expect("valid words")
}

static ANY_TOKEN: LazyLock<AhoCorasick> =
    LazyLock::new(|| one_of(ALL.tokens.iter().map(|token| token.beginning)));
static ANY_NAME: LazyLock<AhoCorasick> =
    LazyLock::new(|| one_of(ALL.names.iter().map(|(name, _)| name.as_str())));
/// For each command, whether one of its words is in the text: all of them in one pass.
static COMMAND_WORDS: LazyLock<(AhoCorasick, Vec<usize>)> = LazyLock::new(|| {
    let words = || {
        (ALL.commands.iter().enumerate())
            .flat_map(|(at, command)| command.words.iter().map(move |word| (at, word.as_str())))
    };
    (
        one_of(words().map(|(_, word)| word)),
        words().map(|(at, _)| at).collect(),
    )
});

/// The names that can be in the text.
fn names_in(text: &str) -> Vec<&'static (String, char)> {
    if !MANY.load(Ordering::Relaxed) {
        return ALL.names.iter().collect();
    }
    let mut found = vec![false; ALL.names.len()];
    for word in ANY_NAME.find_overlapping_iter(&lowered(text)) {
        found[word.pattern().as_usize()] = true;
    }
    (ALL.names.iter().zip(found))
        .filter_map(|(name, found)| found.then_some(name))
        .collect()
}

/// The commands of which a word is in the text.
fn commands_in(lower: &str) -> Vec<&'static Command> {
    let found: Vec<bool> = if MANY.load(Ordering::Relaxed) {
        let mut found = vec![false; ALL.commands.len()];
        for word in COMMAND_WORDS.0.find_overlapping_iter(lower) {
            found[COMMAND_WORDS.1[word.pattern().as_usize()]] = true;
        }
        found
    } else {
        (ALL.commands.iter())
            .map(|command| (command.words.iter()).any(|word| lower.contains(word.as_str())))
            .collect()
    };
    (ALL.commands.iter().zip(found))
        .filter_map(|(command, found)| found.then_some(command))
        .collect()
}

/// Words that a text is asked for all at once.
struct Words {
    list: Vec<&'static str>,
    any: OnceLock<AhoCorasick>,
}

impl Words {
    fn new(list: impl Iterator<Item = &'static str>) -> Self {
        Self {
            list: list.collect(),
            any: OnceLock::new(),
        }
    }

    fn are_in(&self, lower: &str) -> bool {
        if MANY.load(Ordering::Relaxed) {
            (self.any)
                .get_or_init(|| one_of(self.list.iter().copied()))
                .is_match(lower)
        } else {
            self.list.iter().any(|word| lower.contains(word))
        }
    }
}

/// What asks for the words of some lists and of the commands that are looked for in one kind of lines; door() in redact.py
/// says which are left out and why.
fn door(lists: &[&str], names: bool, lines: char) -> Words {
    let listed = lists
        .iter()
        .flat_map(|list| ALL.words[list].iter().copied());
    let named = (ALL.names.iter().filter(|_| names)).map(|(name, _)| name.as_str());
    let asked = (ALL.commands.iter().filter(|command| command.lines == lines))
        .flat_map(|command| command.words.iter().map(String::as_str))
        .filter(|word| size(word) > 1 && *word != "-p ");
    Words::new(listed.chain(named).chain(asked))
}
static DOORS: LazyLock<Words> = LazyLock::new(|| {
    let lists = ["LOGIN_NEAR", "USER_NEAR", "CALL_NEAR", "WALLET_NEAR"];
    door(&lists, true, ' ')
});
static NUMBER_DOORS: LazyLock<Words> = LazyLock::new(|| door(&["PLACES"], false, '#'));
static MINGLED_DOORS: LazyLock<Words> = LazyLock::new(|| door(&[], false, '%'));
static ANY_NOUN: LazyLock<Words> =
    LazyLock::new(|| Words::new(ALL.words["NOUN_STEMS"].iter().copied()));
static ANY_PLACE: LazyLock<Words> =
    LazyLock::new(|| Words::new(ALL.words["PLACES"].iter().copied()));

fn p(name: &str) -> &'static Lazy {
    &ALL.patterns[name]
}

fn among(list: &str, word: &str) -> bool {
    ALL.words[list].contains(word)
}

macro_rules! pattern {
    ($name:ident, $source:expr) => {
        static $name: LazyLock<Lazy> = LazyLock::new(|| Lazy::new($source));
    };
}

// Built from parts so this file does not look like a key block itself.
pattern!(
    BLOCK_START,
    concat!(
        "[-\u{2013}\u{2014}]{2} ?",
        "BEGIN",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?[-\u{2013}\u{2014}]{2}"
    )
);
pattern!(
    BLOCK_END,
    concat!(
        "[-\u{2013}\u{2014}]{2} ?",
        "END",
        " [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?[-\u{2013}\u{2014}]{2}"
    )
);
pattern!(
    OPEN_BLOCK,
    "[-\u{2013}\u{2014}]{2} ?(BEGIN|END) [A-Z0-9 ]*(?:CERTIFICATE|PUBLIC KEY|MESSAGE|SIGNATURE|REQUEST|CRL|PARAMETERS)[A-Z0-9 ]* ?[-\u{2013}\u{2014}]{2}"
);
pattern!(PUTTY, r"[ \t>]*Private-Lines: ?([0-9]{1,4})[ \t]*\z");
pattern!(FENCE, r" {0,3}(?:```|~~~)");
pattern!(ANY_FENCE, r"[ \t>]*(?:```|~~~)"); // also of a block in a list
pattern!(COMMENT, r"[ \t>]*<!--.*-->[ \t]*");
pattern!(QUOTE_END, r#"["'`][ \t]*[+.&]?\z"#);
pattern!(LINE_BEGIN, r#"[ \t>]*(?:[+.&][ \t]*)?["'`]?"#);
pattern!(REST_OF_LINE, r#"[A-Za-z0-9_./+=:$-]+[ \t\\"'`+.&]*"#);
pattern!(REST, r"-?[A-Za-z0-9_][A-Za-z0-9_-]*");

const INVISIBLE: &[char] = &[
    '\0', '\u{ad}', '\u{180e}', '\u{200b}', '\u{200c}', '\u{200d}', '\u{200e}', '\u{200f}',
    '\u{202a}', '\u{202b}', '\u{202c}', '\u{202d}', '\u{202e}', '\u{2060}', '\u{2061}', '\u{2062}',
    '\u{2063}', '\u{2064}', '\u{2066}', '\u{2067}', '\u{2068}', '\u{2069}', '\u{feff}',
];
const SPACES: &[char] = &[
    '\r', '\u{a0}', '\u{2002}', '\u{2003}', '\u{2004}', '\u{2005}', '\u{2006}', '\u{2007}',
    '\u{2008}', '\u{2009}', '\u{200a}', '\u{202f}', '\u{3000}',
];
/// What a backslash can stand before without being meant.
const ESCAPED: &str = "\\`*_{}[]()#+-.!|&$~<>\"'/:=@%?;,^";
/// What can follow a value in a sentence, a list or a table.
const TRAILING: &str = ".,;:)]}>|*_=~\\\u{2026}\u{3002}\u{ff0c}\u{ff1b}";
const CLOSING: [(char, char); 7] = [
    ('"', '"'),
    ('\'', '\''),
    ('`', '`'),
    ('\u{201c}', '\u{201d}'),
    ('\u{201e}', '\u{201d}'),
    ('\u{2018}', '\u{2019}'),
    ('\u{ab}', '\u{bb}'),
];

/// Whether a reader does not see a character as it is written.
fn is_picture(letter: char) -> bool {
    // But not the keys, which can stand for the word.
    matches!(letter, '\u{1f000}'..='\u{1f50f}' | '\u{1f512}'..='\u{1f5dc}' | '\u{1f5de}'..='\u{1faff}'
        | '\u{2600}'..='\u{27bf}' | '\u{2b00}'..='\u{2bff}' | '\u{fe0f}')
}

/// Letters that Python and Rust pair with others where capitals do not count.
fn folded(letter: char) -> Option<&'static str> {
    match letter {
        '\u{17f}' => Some("s"),
        '\u{212a}' => Some("k"),
        '\u{130}' => Some("I"),
        '\u{131}' => Some("i"),
        _ => None,
    }
}

fn is_odd(letter: char) -> bool {
    if letter.is_ascii() {
        return matches!(letter, '\\' | '\0' | '\r');
    }
    INVISIBLE.contains(&letter)
        || SPACES.contains(&letter)
        || is_picture(letter)
        || folded(letter).is_some()
}

fn is_any(letters: &str) -> impl Fn(char) -> bool + '_ {
    move |letter| letters.contains(letter)
}

fn next_char(text: &str, place: usize) -> Option<char> {
    text.get(place..)?.chars().next()
}

fn char_before(text: &str, place: usize) -> Option<char> {
    text[..place].chars().next_back()
}

/// The place some characters before another one.
fn back(text: &str, place: usize, count: usize) -> usize {
    if count == 0 {
        return place;
    }
    text[..place]
        .char_indices()
        .rev()
        .nth(count - 1)
        .map_or(0, |(at, _)| at)
}

/// The place some characters behind another one.
fn ahead(text: &str, place: usize, count: usize) -> usize {
    text[place..]
        .char_indices()
        .nth(count)
        .map_or(text.len(), |(at, _)| place + at)
}

fn size(text: &str) -> usize {
    if text.is_ascii() {
        text.len()
    } else {
        text.chars().count()
    }
}

/// The text in small letters, each at the same place: A to Z, and the capitals of other European alphabets whose small
/// letter takes as many bytes.
fn lowered(text: &str) -> String {
    let mut lower = text.to_ascii_lowercase();
    let range = |letter: &char| matches!(letter, '\u{c0}'..'\u{250}' | '\u{370}'..'\u{530}');
    if text.is_ascii()
        || !text
            .chars()
            .any(|letter| range(&letter) && letter.to_lowercase().next() != Some(letter))
    {
        return lower;
    }
    lower.clear();
    for letter in text.chars() {
        let mut small = letter.to_lowercase();
        match (small.next(), small.next()) {
            (Some(one), None) if range(&letter) && one.len_utf8() == 2 => lower.push(one),
            _ => lower.push(letter.to_ascii_lowercase()),
        }
    }
    lower
}

fn word_character(letter: Option<char>) -> bool {
    letter.is_some_and(|letter| letter.is_ascii_alphanumeric() || letter == '_')
}

fn mixed(text: &str) -> bool {
    text.bytes().any(|byte| byte.is_ascii_digit())
        && text.bytes().any(|byte| byte.is_ascii_alphabetic())
}

fn blank(line: &str) -> bool {
    line.trim_matches([' ', '\t']).is_empty()
}

fn unindented(line: &str) -> &str {
    line.trim_start_matches([' ', '\t', '>'])
}

/// Digits, signs or a capital inside, as base64 has in its words, unlike "internationalization".
fn coded_word(text: &str) -> bool {
    text.bytes()
        .any(|byte| byte.is_ascii_digit() || b"+/=".contains(&byte))
        || text
            .as_bytes()
            .windows(2)
            .any(|pair| pair[0].is_ascii_lowercase() && pair[1].is_ascii_uppercase())
}

fn no_small(text: &str) -> bool {
    !text.bytes().any(|byte| byte.is_ascii_lowercase())
}

fn all_digits(text: &str) -> bool {
    !text.is_empty() && text.bytes().all(|byte| byte.is_ascii_digit())
}

fn digits_in(text: &str) -> usize {
    text.bytes().filter(u8::is_ascii_digit).count()
}

// Key blocks

/// An armor header line, such as "Version: GnuPG" in a PGP key or "Proc-Type: 4,ENCRYPTED" in PEM: a letter, then
/// letters, digits or hyphens, then ": ", also when the key is indented.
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
fn block_starts(lines: &[&str], index: usize) -> bool {
    let line = lines[index];
    if !line.contains("BEGIN") {
        return false;
    }
    BLOCK_START.is_in(line)
        || index + 1 < lines.len()
            && BLOCK_START.is_in(&format!(
                "{} {}",
                line.trim_end_matches([' ', '\t']),
                unindented(lines[index + 1])
            ))
}

/// For each line, the index of the last line of a key block that starts there; see block_ends() in redact.py.
fn block_ends(lines: &[&str]) -> Vec<usize> {
    let size = lines.len();
    // For the lines after index: the next blank line that ends a block, the next end line and code
    // fence, and whether the next line with text carries on a key or is among the last of one.
    let (mut blank_at, mut end_at, mut fence_at) = (size, size, size);
    let (mut goes_on, mut closes) = (false, false);
    let mut ends = vec![0; size];
    for (index, line) in lines.iter().enumerate().rev() {
        let is_end = line.contains("END") && BLOCK_END.is_in(line);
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
        let word = key_word(line).filter(|word| coded_word(word));
        closes = is_end || word.is_some() && closes;
        goes_on =
            closes || word.is_some_and(|word| word.len() >= 16) || goes_on && armor_header(line);
        if is_end {
            end_at = index;
        }
        if FENCE.at(line, 0, line.len()).is_some() {
            fence_at = index;
        }
    }
    ends
}

/// The lines of private key blocks, each as (first, last).
fn blocks(lines: &[&str]) -> Vec<(usize, usize)> {
    let (mut out, mut ends, mut index) = (Vec::new(), None, 0);
    while index < lines.len() {
        let mut last = None;
        if block_starts(lines, index) {
            last = Some(ends.get_or_insert_with(|| block_ends(lines))[index].max(index));
        } else if lines[index].contains("Private-Lines")
            && let Some(found) = PUTTY.at(lines[index], 0, lines[index].len())
        {
            let count: usize = found.text(lines[index], 1).parse().unwrap_or(0);
            let end = (index + count).min(lines.len() - 1);
            let mac = lines
                .get(end + 1)
                .is_some_and(|line| line.contains("Private-MAC:"));
            last = Some(end + usize::from(mac));
        }
        match last {
            Some(last) => {
                out.push((index, last));
                index = last + 1;
            }
            None => index += 1,
        }
    }
    out
}

// Tokens with a known shape

/// The next token of one shape at or after a place. Where the shape asks for it, it starts at a word edge.
fn token_in(text: &str, mut start: usize, token: &Token) -> Option<Range<usize>> {
    if !token.edged {
        let found = token.pattern.search(text, start, text.len())?;
        return Some(found.range(0));
    }
    while let Some(size) = text[start..].find(token.beginning) {
        start += size;
        if !word_character(char_before(text, start))
            && let Some(found) = token.pattern.at(text, start, text.len())
        {
            return Some(found.range(0));
        }
        start += 1;
    }
    None
}

type Spans = Vec<(usize, usize)>;

/// Tokens of a known shape, each part of one that line ends broke by itself.
fn tokens(text: &str, spans: &mut Spans) {
    let mut joined = None;
    let cut = if text.contains('\n') {
        half_beginnings(text)
    } else {
        HashSet::new()
    };
    if cut.is_empty() && !maybe(&ANY_TOKEN, text) {
        return;
    }
    for token in &ALL.tokens {
        let halved = cut.contains(token.beginning);
        if !halved && !text.contains(token.beginning) {
            continue;
        }
        let mut start = 0;
        while let Some(found) = token_in(text, start, token) {
            let word = &text[found.clone()];
            start = found.end;
            if token.edged && !coded_word(word) && !no_small(word) {
                continue; // words with hyphens
            }
            let mut first = found.start;
            if token.beginning.contains("hooks") {
                first += word.rfind('/').map_or(0, |at| at + 1); // of such an address only the end is secret
            }
            spans.push((first, found.end));
        }
        if halved || at_line_end(text, token.beginning, token.edged) {
            let lines = joined.get_or_insert_with(|| join_lines(text));
            broken(lines, token, spans);
        }
    }
}

const LINE_END: [char; 9] = [' ', '\t', '\\', '"', '\'', '`', '+', '.', '&'];

/// The beginnings of tokens that a line end cuts, such as gh at the end of one line and p_ at the start of the next.
fn half_beginnings(text: &str) -> HashSet<String> {
    let (mut out, mut before) = (HashSet::new(), "");
    for line in text.split('\n') {
        if !before.is_empty()
            && let Some(rests) = ALL.halves.get(before)
        {
            let line = line.trim_start_matches([' ', '\t', '>', '"', '\'', '`', '+', '.', '&']);
            for rest in rests.iter().filter(|rest| line.starts_with(**rest)) {
                out.insert(format!("{before}{rest}"));
            }
        }
        let end = line.trim_end_matches(LINE_END);
        let end = &end[back(end, end.len(), 16)..];
        let word = |letter: char| letter.is_ascii_alphanumeric() || "_$.-".contains(letter);
        before = &end[end.trim_end_matches(word).len()..];
    }
    out
}

/// Whether the word of a token's beginning runs to the end of its line.
fn at_line_end(text: &str, beginning: &str, edged: bool) -> bool {
    for (at, _) in text.match_indices(beginning) {
        if edged && word_character(char_before(text, at)) {
            continue;
        }
        let Some(stop) = text[at..].find('\n').map(|size| at + size) else {
            return false;
        };
        let rest = &text[at + beginning.len()..stop];
        if REST_OF_LINE.is_whole(&text[at..stop])
            && (beginning.len() > 3
                || beginning.ends_with(['-', '_', '.'])
                || rest.trim_matches([' ', '\t', '\\']).is_empty()
                || coded_word(rest))
        {
            return true;
        }
    }
    false
}

/// The text without its line ends, and for each of its parts where that begins, there and in the text.
fn join_lines(text: &str) -> (String, Vec<(usize, usize)>) {
    let (mut joined, mut starts, mut at) = (String::with_capacity(text.len()), Vec::new(), 0);
    while let Some(size) = text[at..].find('\n') {
        let place = at + size;
        let space = [' ', '\t'];
        let line = text[at..place].trim_end_matches(space);
        let line = line
            .strip_suffix('\\')
            .unwrap_or(line)
            .trim_end_matches(space);
        let line = QUOTE_END
            .search(line, back(line, line.len(), 12), line.len())
            .map_or(line, |quote| line[..quote.start()].trim_end_matches(space));
        starts.push((joined.len(), at));
        joined.push_str(line);
        at = LINE_BEGIN
            .at(text, place + 1, text.len())
            .map_or(place + 1, |found| found.end());
    }
    starts.push((joined.len(), at));
    joined.push_str(&text[at..]);
    (joined, starts)
}

/// Tokens of one shape that go on after a line end.
fn broken((joined, starts): &(String, Vec<(usize, usize)>), token: &Token, spans: &mut Spans) {
    let begin_of = |line: usize| starts.get(line).map_or(joined.len(), |start| start.0);
    let more = |rest: &str| rest.len() >= 8 && (mixed(rest) || random_word(rest, 3.0));
    let mut place = 0;
    while let Some(found) = token.pattern.search(joined, place, joined.len()) {
        let (start, mut end) = (found.start(), found.end());
        let whole = found.text(joined, 0);
        let part = starts.partition_point(|line| line.0 <= start) - 1;
        let edge = begin_of(part + 1);
        place = start + 1;
        if end <= edge
            || token.edged && start > starts[part].0 && word_character(char_before(joined, start))
        {
            continue;
        }
        let rest = &joined[edge..end.min(begin_of(part + 2))];
        if token.pattern.at(joined, start, edge).is_some() {
            // It takes in the start of the next line only if that looks like more of it and not like a word.
            if !more(rest) {
                continue;
            }
        } else if !coded_word(whole) && !no_small(whole) {
            place = end;
            continue; // words with hyphens, such as "sk-learn" before a line that starts with a long word
        }
        let (begin, at) = starts[part];
        spans.push((start - begin + at, edge - begin + at));
        let mut line = part + 1;
        loop {
            let (begin, at) = starts[line];
            let stop = begin_of(line + 1);
            let upto = end.min(stop);
            spans.push((at, at + upto - begin));
            // A long token can fill more lines. An AWS key ID has a fixed length, so it cannot.
            if upto < stop
                || line + 1 == starts.len()
                || ["AKIA", "ASIA", "ABIA", "ACCA"].contains(&token.beginning)
            {
                break;
            }
            line += 1;
            match REST.at(joined, starts[line].0, begin_of(line + 1)) {
                Some(word) if more(word.text(joined, 0)) => end = end.max(word.end()),
                _ => break,
            }
        }
        place = place.max(end);
    }
}

// Whether a value is a secret

fn words_of(text: &str) -> impl Iterator<Item = &str> {
    text.split([' ', '\t', '\n'])
        .filter(|word| !word.is_empty())
}

/// How many runs of letters or digits a text has, a capital before small letters counted with them, and their length.
fn chunks(text: &str) -> (usize, usize) {
    let bytes = text.as_bytes();
    let (mut at, mut count, mut length) = (0, 0, 0);
    let run = |mut at: usize, kind: fn(&u8) -> bool| {
        while bytes.get(at).is_some_and(kind) {
            at += 1;
        }
        at
    };
    while at < bytes.len() {
        let begin = at;
        let small = run(
            at + usize::from(bytes[at].is_ascii_uppercase()),
            u8::is_ascii_lowercase,
        );
        at = if small > at + usize::from(bytes[at].is_ascii_uppercase()) {
            small
        } else if bytes[at].is_ascii_uppercase() {
            run(at, u8::is_ascii_uppercase)
        } else {
            run(at, u8::is_ascii_digit)
        };
        if at == begin {
            at += 1;
        } else {
            count += 1;
            length += at - begin;
        }
    }
    (count, length)
}

/// Whether letters and digits change so often that no name reads like that.
fn random_word(text: &str, most: f64) -> bool {
    let (count, length) = chunks(text);
    count > 0 && (length as f64) < most * count as f64
}

fn same(text: &str) -> bool {
    let mut letters = text.chars();
    letters
        .next()
        .is_none_or(|first| letters.all(|letter| letter == first))
}

/// Whether a value names, describes or stands for something instead of being it.
fn reference(value: &str, joint: &str) -> bool {
    let bare = value.trim_matches(is_any("\"'`*_.,;:!?()<>{}|\\ "));
    let (small, whole) = (bare.to_lowercase(), value.to_lowercase());
    if let Some(front) = p("FRONT").at(value, 0, value.len())
        && p("CODEY").is_whole(&value[front.end() - 1..])
    {
        return true;
    }
    small.is_empty()
        || among("STATES", &small)
        || small.contains("[redacted")
        || value.starts_with("AAAA") && size(value) > 40
        || value.starts_with('<') && value.ends_with('>') && !mixed(value)
        || same(&small)
        || small
            .strip_suffix('s')
            .is_some_and(|one| among("STATES", one))
        || p("PLAIN").is_whole(&whole)
        || p("PLAIN").is_whole(&small)
        || p("FILE").is_whole(&whole)
        || p("DOTTED_NAME").is_whole(value)
        || p("DOTTED_CODE").is_whole(value)
        || p("VARIABLE").is_whole(value) && (joint != "is" || value == value.to_uppercase())
        || p("LISTED").is_whole(&small)
        || p("NAMED_VALUE").is_whole(&small)
}

fn wordy(value: &str) -> bool {
    let parts: Vec<&str> = value.split(['-', '_', '.', '/', ':']).collect();
    parts.len() > 1 && parts.iter().all(|part| p("WORDY").is_whole(part)) && !grouped(value)
}

fn grouped(value: &str) -> bool {
    value.contains('-')
        && p("GROUPS").is_whole(value)
        && value.split('-').map(str::len).collect::<HashSet<_>>().len() == 1
        && mixed(value)
}

fn signed(value: &str) -> bool {
    p("SIGN_INSIDE").is_in(value) || p("SIGN_FIRST").at(value, 0, value.len()).is_some()
}

fn assigned(value: &str) -> bool {
    p("ASSIGNED").at(value, 0, value.len()).is_some()
}

fn both_cases(value: &str) -> bool {
    value.bytes().any(|byte| byte.is_ascii_lowercase())
        && value.bytes().any(|byte| byte.is_ascii_uppercase())
}

fn striking(value: &str) -> bool {
    if size(value) < 6
        || wordy(value)
        || p("CODE_NAME").is_whole(value)
        || p("CODEY").is_whole(value)
        || p("SHORT_HEX").is_whole(value)
        || assigned(value)
    {
        return false;
    }
    if !mixed(value) {
        return signed(value)
            && !value.contains('=')
            && value
                .bytes()
                .any(|byte| byte.is_ascii_digit() || byte.is_ascii_uppercase());
    }
    unspeakable(value) || signed(value) || both_cases(value) || chunks(value).0 > 2
}

/// Whether a value is a word or two with a number behind, as people choose where they must: harbour79, BlueKiln42!
fn human(value: &str) -> bool {
    let word = value
        .strip_prefix(|letter: char| letter.is_ascii_digit())
        .unwrap_or(value);
    let letters = word.bytes().take_while(u8::is_ascii_alphabetic).count();
    p("HUMAN").is_whole(value)
        && !p("ISSUE").is_whole(value)
        && !among("NUMBERED_NAMES", &word[..letters].to_ascii_lowercase())
        && !p("YEAR_NAME").is_whole(value)
        && !p("CODE_NAME").is_whole(value)
}

fn chosen(value: &str) -> bool {
    striking(value) || human(value)
}

fn shaped(value: &str) -> bool {
    size(value) > 6
        && digits_in(value) > 2
        && both_cases(value)
        && !p("YEAR_NAME").is_whole(value)
        && !value.contains(['/', '\\', ':', '=', '@', '.'])
        && striking(value)
        && !reference(value, "sign")
}

fn unspeakable(value: &str) -> bool {
    value
        .split(|letter: char| !letter.is_ascii_lowercase())
        .any(|run| {
            run.len() >= 5
                && 6 * run.bytes().filter(|byte| b"aeiouy".contains(byte)).count() <= run.len()
        })
}

fn passes(value: &str, joint: &str, name: &str) -> bool {
    if reference(value, joint) {
        return false;
    }
    if joint.is_empty() {
        return chosen(value);
    }
    let long = size(value);
    if all_digits(value) {
        return long >= if name == "pass" { 6 } else { 4 };
    }
    if mixed(value) {
        return long >= 4
            && (name != "pass" || long >= 6 || joint == "sign" && !value.contains(['/', '%']));
    }
    long >= 4 && signed(value)
        || long >= 6 && value.ends_with(is_any("!@#$%^&*+?~")) && joint == "sign"
}

fn opens(value: &str, joint: &str, sure: bool) -> bool {
    let long = size(value);
    if long < 8
        || reference(value, "sign")
        || p("CODE_NAME").is_whole(value)
        || p("PRINT").is_whole(value)
        || !p("KEY_LETTERS").is_whole(value)
    {
        return false;
    }
    if all_digits(value) {
        return sure && joint == "sign" && long >= 10;
    }
    if grouped(value) || p("UUID").is_whole(&value.to_lowercase()) {
        return sure || joint == "sign";
    }
    if !mixed(value) {
        return long >= 14 && random_word(value, 3.0) && both_cases(value);
    }
    if wordy(value) {
        return false;
    }
    if joint == "sign" {
        return sure || long >= 12 || striking(value);
    }
    if long >= 32 && p("HEX").is_whole(value) || sure && p("BASE32").is_whole(value) {
        return true;
    }
    long >= if sure { 12 } else { 16 }
        && (random_word(value, 4.0)
            || long >= if sure { 16 } else { 24 } && random_word(value, 5.0))
}

fn words_only(text: &str) -> bool {
    words_of(text).count() >= 3
        && words_of(text).all(|word| {
            word.len() >= 3
                && word.bytes().all(|byte| byte.is_ascii_lowercase())
                && !among("SPOKEN", word)
                && !among("STATES", word)
        })
}

/// Whether what stands in quotes behind a password's name is a phrase as people choose them, "Purple otters never sleep", and
/// no remark and no text of a form, such as "must have 8 characters". `lower`: the same in small letters. `least`: how many
/// words it has to have.
fn chosen_phrase(raw: &str, lower: &str, least: usize) -> bool {
    let words: Vec<&str> = words_of(lower)
        .map(|word| word.trim_matches(is_any("\"'`*_.,;:!?()-")))
        .collect();
    (least..=8).contains(&words.len())
        && size(raw) <= 80
        && words.iter().filter(|word| size(word) > 2).count() > 1
        && words.iter().all(|word| {
            let number = all_digits(word) && word.len() <= 4;
            let letters = !word.is_empty()
                && word.chars().all(|letter| {
                    letter.is_ascii_lowercase()
                        || letter == '\''
                        || letter == '-'
                        || !letter.is_ascii()
                });
            (number || letters) && !among("REMARKS", word)
        })
        && (words.len() > 2
            || !words
                .iter()
                .any(|word| among("STATES", word) || among("SPOKEN", word)))
}

// Reading a value

const LONGEST: usize = 400;

/// The value that starts at a place, as (start, end, quoted).
fn value_at(note: &Note, mut start: usize, ends: &str) -> (usize, usize, bool) {
    let text = note.text;
    if text[start..].starts_with("[redacted") {
        return (start, start, false);
    }
    if let Some(marks) = p("MARKS").at(&note.lower, start, text.len())
        && next_char(text, marks.end()).is_some_and(|letter| !" \t\n".contains(letter))
    {
        start = marks.end();
    }
    let Some(first) = next_char(text, start).filter(|letter| *letter != '\n') else {
        return (start, start, false);
    };
    if let Some((open, close)) = CLOSING.iter().find(|(open, _)| *open == first) {
        while text[start..].starts_with("``") {
            start += 1;
        }
        let inner = start + open.len_utf8();
        let limit = line_end(text, start).min(ahead(text, start, LONGEST));
        if let Some(size) = text.get(inner..limit).and_then(|part| part.find(*close)) {
            return (inner, inner + size, true);
        }
        start = inner;
    }
    let limit = ahead(text, start, LONGEST);
    let mut stop = start;
    for (at, letter) in text[start..limit].char_indices() {
        let at = start + at;
        stop = at;
        let next = next_char(text, at + letter.len_utf8());
        if " \t\n\"`".contains(letter)
            || ends.contains(letter)
            || letter == '<'
                && at > start
                && next.is_some_and(|next| next == '/' || next == '!' || next.is_ascii_alphabetic())
            || ",;&".contains(letter) && p("ASSIGNED").at(text, at + 1, text.len()).is_some()
            || letter == ']' && at > start && next.is_some_and(|next| next == '[' || next == '(')
            || letter == '\'' && next.is_none_or(|next| " \t\n,;)}]".contains(next))
        {
            return (start, stop, false);
        }
        stop = at + letter.len_utf8();
    }
    (start, stop, false)
}

fn whole_value(text: &str, start: usize, mut stop: usize, ends: &str) -> usize {
    if size(&text[start..stop]) >= LONGEST {
        stop += text[stop..]
            .find(|letter: char| " \t\n\"`".contains(letter) || ends.contains(letter))
            .unwrap_or(text.len() - stop);
    }
    let first = ahead(text, start, 1);
    first
        + text[first..stop.max(first)]
            .trim_end_matches(is_any(TRAILING))
            .len()
}

fn trimmed(text: &str) -> &str {
    text.trim_end_matches(is_any(TRAILING))
}

fn lower_plural(note: &Note, label: &Label) -> bool {
    note.lower[..label.stop].ends_with('s') && !label.name.ends_with('s')
}

fn line_start(text: &str, place: usize) -> usize {
    text[..place].rfind('\n').map_or(0, |at| at + 1)
}

fn line_end(text: &str, place: usize) -> usize {
    text[place..].find('\n').map_or(text.len(), |at| place + at)
}

fn line_after(text: &str, place: usize) -> &str {
    let stop = line_end(text, place);
    if stop < text.len() {
        &text[stop + 1..line_end(text, stop + 1)]
    } else {
        ""
    }
}

/// The place behind the last space before another place, at most some characters back; the start of that part if there is none.
fn word_start(text: &str, place: usize, most: usize, spaces: &str) -> usize {
    let from = back(text, place, most);
    text[from..place]
        .char_indices()
        .rev()
        .find(|(_, letter)| spaces.contains(*letter))
        .map_or(from, |(at, letter)| from + at + letter.len_utf8())
}

/// The part of the text that is the secret of a label, if a value starts at this place and is one.
fn judge(
    note: &Note,
    label: &Label,
    start: usize,
    joint: &str,
    ends: &str,
) -> Option<(usize, usize)> {
    let (text, end) = (note.text, note.text.len());
    let (mut first, last, quoted) = value_at(note, start, ends);
    if last <= first {
        return None;
    }
    if !joint.is_empty()
        && let Some(front) = p("FRONT").at(text, first, last)
    {
        first = front.end() - 1;
    }
    let raw = &text[first..last];
    let value = if trimmed(raw).is_empty() {
        raw
    } else {
        trimmed(raw)
    };
    let padded = raw.ends_with('=') && size(raw).is_multiple_of(4) && size(raw) > 11;
    if raw.ends_with([':', '=']) && !quoted && !padded && !mixed(raw.trim_end_matches('='))
        || raw.ends_with('(')
    {
        return None; // another name
    }
    let (mut kind, name) = (label.kind, label.name);
    if quoted && raw.contains(' ') {
        let found = if kind == 'P' {
            words_of(raw)
                .map(trimmed)
                .any(|word| passes(word, joint, name) && !all_digits(word))
                || words_only(raw)
                || (label.full || name == "pwd" && joint == "sign")
                    && chosen_phrase(
                        raw,
                        &note.lower[first..last],
                        match joint {
                            "sign" => 2,
                            "" => 4,
                            _ => 3,
                        },
                    )
        } else {
            kind == 'K'
                && words_of(raw).any(|word| {
                    opens(
                        trimmed(word).rsplit('=').next().unwrap_or_default(),
                        "is",
                        label.sure,
                    )
                })
        };
        return found.then_some((first, last));
    }
    if kind == 'K'
        && joint == "sign"
        && (label.env || quoted && name == "secret")
        && !(all_digits(value) && value.len() < 10)
    {
        kind = 'P'; // JWT_SECRET=X, API_TOKEN=X
    }
    let behind = if quoted {
        ahead(text, last, 1)
    } else {
        first + value.len()
    };
    let rest = || &note.lower[behind..ahead(text, behind, 60).min(line_end(text, behind))];
    let alone = || p("ALONE").at(rest(), 0, rest().len()).is_some();
    let found = if kind == 'W' {
        !reference(value, "sign")
            && !p("BAND").is_in(value)
            && (["sign", "is"].contains(&joint) && chosen(value)
                || joint == "sign" && mixed(value) && size(value) >= 8
                || joint.is_empty() && (shaped(value) || size(value) > 7 && human(value)))
    } else if kind == 'P' {
        let mut found = passes(value, joint, name);
        if !found && !joint.is_empty() && joint != "cell" && label.full && !reference(value, "sign")
        {
            let word = value.strip_suffix(['!', '?']).unwrap_or(value);
            if word.len() >= 4 && word.bytes().all(|byte| byte.is_ascii_alphabetic())
                || !value.is_ascii() && size(value) >= 4 && value.chars().all(char::is_alphabetic)
            {
                found = quoted
                    || if joint == "sign" {
                        let before = &note.lower[line_start(text, label.start).max(back(
                            text,
                            label.start,
                            300,
                        ))..label.start];
                        p("CODE_LINE").at(before, 0, before.len()).is_none()
                            && !p("IN_CALL").is_in(before)
                            && !next_char(text, behind).is_some_and(|next| {
                                "([;".contains(next)
                                    || next == '.'
                                        && next_char(text, behind + 1)
                                            .is_some_and(|letter| letter.is_ascii_alphabetic())
                            })
                            && alone()
                    } else {
                        let said = words_of(&text[back(text, first, 8)..first]).last();
                        label.plain
                            && !lower_plural(note, label)
                            && (matches!(said, Some("word" | "phrase"))
                                || p("CLOSED").at(rest(), 0, rest().len()).is_some()
                                    && !p("STATELY").is_in(value))
                    };
            }
            if !found
                && !quoted
                && let Some(phrase) = p("PHRASE").at(&note.lower, first, end)
            {
                let least = if ["passphrase", "pass phrase", "pass-phrase"].contains(&name) {
                    2
                } else {
                    3
                };
                let (mut stop, mut count) = (first, 0);
                for word in p("PHRASE_WORD").all(text, first, phrase.end()) {
                    // up to a word that belongs to a sentence
                    let part = word.text(text, 0);
                    if part.len() < 3
                        || part.bytes().any(|byte| byte.is_ascii_uppercase())
                        || among("SPOKEN", part)
                        || among("STATES", part)
                    {
                        break;
                    }
                    (stop, count) = (word.end(), count + 1);
                }
                if count > least
                    && !next_char(text, stop).is_some_and(|next| next.is_ascii_alphabetic())
                {
                    return Some((first, stop));
                }
            }
        }
        found
    } else {
        opens(value, joint, label.sure)
            || ["token", "secret"].contains(&name) && p("UUID").is_whole(&value.to_lowercase())
            || label.sure
                && joint == "sign"
                && value.len() >= 12
                && value.bytes().all(|byte| byte.is_ascii_lowercase())
                && alone()
                && !reference(value, "sign")
    };
    if !found
        || !joint.is_empty()
            && joint != "cell"
            && all_digits(value)
            && unit_behind(note, first + value.len(), end)
    {
        return None;
    }
    Some(if quoted {
        (first, last)
    } else {
        (first, whole_value(text, first, last, ends))
    })
}

fn unit_behind(note: &Note, place: usize, end: usize) -> bool {
    p("UNIT")
        .at(&note.lower, place, end)
        .is_some_and(|unit| among("UNITS", unit.text(&note.lower, 1)))
}

// Names in a text

/// A text, the same with A to Z in small letters, and the names of secrets in it.
struct Note<'a> {
    text: &'a str,
    lower: String,
    names: Vec<&'static (String, char)>,
    labels: Vec<Label>,
    numbered: Vec<(usize, usize)>,
    mingled: Vec<(usize, usize)>,
}

/// The name of a secret in a text.
#[derive(Clone)]
struct Label {
    kind: char,
    name: &'static str,
    start: usize,
    stop: usize,
    /// For a password: no short word that means other things too.
    full: bool,
    /// For a key: said to be a secret one.
    sure: bool,
    /// Written as a variable: JWT_SECRET.
    env: bool,
    /// Behind "is" an ordinary word counts too.
    plain: bool,
    /// In a line that speaks of it, such as "How to change the password".
    talk: bool,
    before: String,
}

impl<'a> Note<'a> {
    fn new(text: &'a str, names: &[&'static (String, char)]) -> Self {
        let lower = lowered(text);
        let names: Vec<_> = if maybe(&ANY_NAME, &lower) {
            names
                .iter()
                .copied()
                .filter(|name| lower.contains(&name.0))
                .collect()
        } else {
            Vec::new()
        };
        let mut note = Self {
            text,
            lower,
            names,
            labels: Vec::new(),
            numbered: Vec::new(),
            mingled: Vec::new(),
        };
        note.labels = labels(&note);
        note
    }
}

fn parts_of(text: &str) -> Vec<String> {
    let (mut out, mut word, mut before) = (Vec::new(), String::new(), ' ');
    let mut letters = text.chars().peekable();
    while let Some(letter) = letters.next() {
        if !letter.is_ascii_alphanumeric() {
            if !word.is_empty() {
                out.push(std::mem::take(&mut word));
            }
            before = ' ';
            continue;
        }
        let small_next = letters.peek().is_some_and(char::is_ascii_lowercase);
        if !word.is_empty()
            && (letter.is_ascii_digit() != before.is_ascii_digit()
                || letter.is_ascii_uppercase()
                    && (before.is_ascii_lowercase() || before.is_ascii_uppercase() && small_next))
        {
            out.push(std::mem::take(&mut word));
        }
        word.push(letter.to_ascii_lowercase());
        before = letter;
    }
    if !word.is_empty() {
        out.push(word);
    }
    out
}

fn labels(note: &Note) -> Vec<Label> {
    let mut places = Vec::new();
    for name in &note.names {
        for (at, _) in note.lower.match_indices(name.0.as_str()) {
            places.push((at, std::cmp::Reverse(size(&name.0)), &name.0, name));
        }
    }
    places.sort_unstable_by_key(|(at, size, name, _)| (*at, *size, *name));
    let (mut end, mut out) = (0, Vec::new());
    for (at, _, name, found) in places {
        if at >= end
            && let Some(label) = label_at(note, found, at)
        {
            end = at + name.len();
            out.push(label);
        }
    }
    out
}

fn is_word_letter(letter: Option<char>) -> bool {
    letter.is_some_and(|letter| !letter.is_ascii() && letter.is_alphabetic())
}

fn label_at(note: &Note, (name, kind): &'static (String, char), at: usize) -> Option<Label> {
    let (text, lower) = (note.text, note.lower.as_str());
    let (mut start, mut stop) = (at, at + name.len());
    let mut taken = 0;
    while start > 0 && taken < 60 {
        let letter = char_before(text, start);
        let earlier = start - letter.map_or(0, char::len_utf8);
        if !(word_character(letter)
            || letter.is_some_and(|letter| ".$-".contains(letter))
                && word_character(char_before(text, earlier)))
        {
            break;
        }
        start = earlier;
        taken += 1;
    }
    let before = &text[start..at];
    let loose = among("UNCASED", name); // a script without spaces
    let next = next_char(text, stop);
    if char_before(text, start).is_some_and(|letter| "+/".contains(letter))
        || next.is_some_and(|letter| "+/".contains(letter))
        || word_character(next)
        || size(before) > 20
    {
        // In the middle of base64?
        let base64 = |letter: &char| letter.is_ascii_alphanumeric() || "+/".contains(*letter);
        let (from, to) = (back(text, at, 100), ahead(text, at, 100));
        let left = text[from..at].chars().rev().take_while(base64).count();
        let right = text[at..to].chars().take_while(base64).count();
        if left + right >= 32 && random_word(&text[at - left..at + right], 3.3) {
            return None;
        }
    }
    let last = before.chars().next_back();
    if last.is_some_and(|last| !"_.$-".contains(last)) {
        let part = parts_of(before).pop().unwrap_or_default();
        if among("GLUED", name) {
            if !name.is_ascii()
                && !loose
                && char_before(text, at).is_some_and(|letter| letter.is_ascii_alphabetic())
            {
                return None;
            }
        } else if !(next_char(text, at).is_some_and(char::is_uppercase)
            && !last.is_some_and(char::is_uppercase))
            && !among("BEFORE_SHORT", &part)
            && !all_digits(&part)
        {
            return None;
        }
    } else if before.is_empty() && is_word_letter(char_before(text, start)) && !loose {
        return None;
    }
    if *kind != 'S' && lower[stop..].starts_with('s') {
        let behind = next_char(text, stop + 1);
        let small = text.as_bytes()[stop].is_ascii_lowercase();
        if !word_character(behind)
            || small && behind.is_some_and(|letter| letter.is_ascii_uppercase())
        {
            stop += 1; // the plural
        }
    }
    let next = next_char(text, stop);
    if next.is_some_and(char::is_uppercase)
        && char_before(text, stop).is_some_and(char::is_uppercase)
    {
        return None; // PWWq
    }
    if word_character(next)
        || next.is_some_and(|letter| "-.".contains(letter))
            && word_character(next_char(text, stop + 1))
    {
        if next.is_some_and(|letter| letter.is_ascii_lowercase() || letter == '.') {
            return None; // another word, such as "passwordless", or a part of one: password.length
        }
        let after = p("SUFFIX_OF")
            .at(text, stop, text.len())
            .map_or(stop + 1, |found| found.end());
        let after = &text[stop..after.min(ahead(text, stop, 60))];
        let words = parts_of(after);
        let small = next == Some('-')
            && next_char(text, stop + 1).is_some_and(|letter| letter.is_ascii_lowercase());
        if (small || words.iter().any(|word| among("OTHER_THING", word)))
            && !words.last().is_some_and(|word| among("SUFFIX", word))
            || after.contains('.')
        {
            return None;
        }
        stop += after.len();
    } else if is_word_letter(next) && !loose {
        return None;
    }
    let written = &text[start..stop];
    let mut label = Label {
        kind: *kind,
        name,
        start,
        stop,
        full: true,
        sure: false,
        env: written == written.to_uppercase()
            && written != written.to_lowercase()
            && (written.contains('_') || !before.is_empty()),
        plain: !among("FOREIGN", name) && name != "mot de passe",
        talk: false,
        before: String::new(),
    };
    let earlier = parts_of(before);
    let previous = if earlier.is_empty() {
        let part = &lower[back(lower, at, 24)..at];
        p("SPACED_WORD")
            .search(part, 0, part.len())
            .map_or(String::new(), |found| found.text(part, 1).to_string())
    } else {
        String::new()
    };
    let word = earlier.last().unwrap_or(&previous).as_str();
    match (*kind, name.as_str()) {
        ('P', name) => {
            label.full =
                !["pass", "pwd", "psk", "clave"].contains(&name) || label.env || !before.is_empty();
            if name == "pass" && among("NO_PASS", &previous) {
                return None;
            }
        }
        (_, "key") => {
            let public = ["public", "publishable", "pub", "primary", "foreign"];
            if among("NO_KEY", word) || earlier.iter().any(|part| public.contains(&part.as_str())) {
                return None;
            }
            if among("WIFI_KEYS", word) {
                label.kind = 'P';
            } else {
                label.sure = among("KEY_OF", word);
                label.env &= label.sure;
            }
        }
        (_, "totp" | "2fa seed" | "totp seed" | "otp seed") => label.sure = true,
        ('K', name) if name.ends_with(" code") => label.sure = true,
        (_, "secret" | "token") => {
            label.sure = among("KEY_OF", word) || name == "token" && among("TOKEN_OF", word);
        }
        ('K', name) => label.env &= ["credential", "creds", "auth"].contains(&name),
        _ => {}
    }
    Some(label)
}

/// Secrets that stand beside their name.
fn named(note: &Note, spans: &mut Spans) {
    let mut read = 0; // how far in_line() has looked
    for label in &note.labels {
        match label.kind {
            'N' => code(note, label, spans),
            'L' => in_line(note, label, &mut read, spans),
            'S' => {
                if let Some(found) = p("SEED_WORDS").at(note.text, label.stop, note.text.len())
                    && words_of(found.text(note.text, 1))
                        .filter(|word| among("SPOKEN", word))
                        .count()
                        < 3
                {
                    push(spans, found.range(1));
                }
            }
            _ => {
                beside(note, label, spans);
                let line = line_start(note.text, label.start).max(back(note.text, label.start, 80));
                if label.kind == 'P' && label.full
                    || label.kind == 'W'
                    || ["credential", "creds"].contains(&label.name)
                    || label.name == "key"
                        && p("NETWORK")
                            .search(&note.lower, line, label.start)
                            .is_some()
                {
                    in_line(note, label, &mut read, spans);
                }
            }
        }
    }
}

fn push(spans: &mut Spans, range: Range<usize>) {
    spans.push((range.start, range.end));
}

fn in_line(note: &Note, label: &Label, read: &mut usize, spans: &mut Spans) {
    let text = note.text;
    let first = line_start(text, label.start)
        .max(back(text, label.start, 200))
        .max(*read);
    let last = line_end(text, label.stop).min(ahead(text, label.stop, 200));
    if label.kind != 'W' {
        *read = last.max(first); // behind "wifi" fewer words count than behind "password"
    }
    for found in p("LINE_WORD").all(text, first, last) {
        let word = found
            .text(text, 0)
            .trim_end_matches(|letter| TRAILING.contains(letter) || letter == '!' || letter == '?');
        if shaped(word) && (label.kind != 'W' || human(word))
            || (size(word) > 11 && word.bytes().any(|byte| byte.is_ascii_uppercase())
                || "PL".contains(label.kind)
                    && !p("COUNTED").is_in(word)
                    && p("PLACED")
                        .search(
                            &note.lower,
                            first.max(back(text, found.start(), 16)),
                            found.start(),
                        )
                        .is_none())
                && human(word)
                && !reference(word, "sign")
            || ["login", "log in"].contains(&label.name)
                && size(word) > 23
                && !p("UUID").is_whole(&word.to_lowercase())
                && opens(word, "is", true)
        {
            spans.push((found.start(), found.start() + word.len()));
        }
    }
    if let Some(could) = p("COULD_BE").at(&note.lower, label.stop, text.len()) {
        let value = trimmed(could.text(text, 1));
        if striking(value) && !reference(value, "sign") {
            spans.push((could.range(1).start, could.range(1).start + value.len()));
        }
    }
}

fn beside(note: &Note, label: &Label, spans: &mut Spans) {
    let (text, lower, after, end) = (note.text, note.lower.as_str(), label.stop, note.text.len());
    let before = char_before(text, label.start);
    let in_query = before.is_some_and(|letter| "?&".contains(letter));
    let ends = if in_query {
        "&#\"')>"
    } else if lower[after..].starts_with("%3d") || lower[after..].starts_with("%3a") {
        "&%"
    } else if p("IN_ADDRESS").is_in(&text[word_start(text, label.start, 300, " \t\n")..label.start])
    {
        "@/&#"
    } else {
        ""
    };
    let used = before.is_some_and(|letter| "${".contains(letter)); // $API_KEY
    let line_from = |most: usize| line_start(text, label.start).max(back(text, label.start, most));
    let mut found = None;
    if let Some(joint) = p("SIGN").at(lower, after, end) {
        let sign = joint.text(lower, 1);
        let none = sign == "|" && p("DELIMITER").is_whole(line_after(text, after))
            || sign.ends_with('>')
                && !sign.starts_with(['=', '-', '<'])
                && !text[line_from(300)..label.start].contains('<')
            || sign == "/" && label.kind != 'P'
            || sign == "|" && used
            || sign.starts_with('?') && before.is_some_and(|letter| "?&/".contains(letter));
        if !none {
            let how = if sign == "|"
                && next_char(text, joint.end()).is_some_and(|next| "'\"".contains(next))
            {
                "cell" // 'secret' | 'select'
            } else if !sign.is_empty()
                && !sign.starts_with(['?', '/', '<', '.', '\u{2026}'])
                && sign != "::"
                || joint.has(2) && label.kind == 'P' && label.full
            {
                "sign"
            } else if joint.has(2) {
                "is"
            } else if sign.starts_with('<') {
                "cell"
            } else {
                ""
            };
            found = judge(note, label, joint.end(), how, ends);
            if found.is_none() && sign == "|" {
                found = next_cells(note, label, joint.end());
            }
            if found.is_none() && label.kind == 'K' {
                found = headed(note, label, joint.end(), spans);
            }
        }
    }
    if found.is_none()
        && text[after..].starts_with(',')
        && let Some(joint) = p("BESIDE").at(lower, after, end)
    {
        // "Her password, X, still works"
        found = judge(note, label, joint.end(), "", "");
        if found.is_none()
            && label.kind == 'P'
            && label.full
            && let Some(word) = p("BETWEEN").at(text, after, end)
        {
            let value = word.text(text, 1);
            if mixed(value) && !reference(value, "sign") && !wordy(value) {
                found = Some((word.range(1).start, word.range(1).end));
            }
        }
    }
    if found.is_none()
        && !used
        && let Some(joint) = p("COPULA").at(lower, after, end)
        && !joint.text(lower, 0).contains("[redacted")
    {
        let middle = joint.text(lower, 0);
        let bare = p("FROM").is_in(middle)
            || p("BARE_TO").is_in(middle)
                && p("CHANGED")
                    .search(lower, line_from(60), joint.end())
                    .is_none();
        found = judge(note, label, joint.end(), if bare { "" } else { "is" }, "");
        if found.is_some()
            && label.kind == 'P'
            && let Some(old) = p("FROM_TO").search(middle, 0, middle.len())
        {
            // "from X to Y"
            let (first, last) = (
                joint.start() + old.range(1).start,
                joint.start() + old.range(1).end,
            );
            if striking(&text[first..last]) && !reference(&text[first..last], "sign") {
                spans.push((first, last));
            }
        }
    }
    if found.is_none()
        && !used
        && !text[after..].starts_with("](")
        && let Some(joint) = p("BESIDE").at(lower, after, end)
    {
        let value = joint.end();
        let broken = joint.text(lower, 0).contains('\n');
        let flag = label.start > 1
            && before == Some('-')
            && text[..label.start]
                .trim_end_matches('-')
                .chars()
                .next_back()
                .is_none_or(|letter| " \t\n'\"([".contains(letter))
            && !broken
            && !text[value..].starts_with('-');
        if label.kind != 'K'
            || [
                "key",
                "token",
                "secret",
                "bearer",
                "credential",
                "creds",
                "jwt",
            ]
            .contains(&label.name)
            || label.name.ends_with(" code")
        {
            let code = ["passcode", "pass code"].contains(&label.name)
                && next_char(text, value).is_some_and(|letter| letter.is_ascii_digit());
            found = judge(
                note,
                label,
                value,
                if flag || code { "sign" } else { "" },
                "",
            );
        }
        if found.is_none()
            && label.kind == 'P'
            && label.full
            && let Some(number) = p("PLAIN_NUMBER").at(text, after, end)
        {
            found = Some((number.range(1).start, number.range(1).end)); // voicemail password 482133
        }
        if broken
            && found.is_some_and(|(first, last)| text[first..last].contains([',', ';', '\t', '|']))
        {
            found = None; // the next row of a table without lines
        }
        if found.is_none()
            && label.kind == 'P'
            && (label.name == "requirepass"
                || text[value..].starts_with(['\'', '"'])
                    && ["password", "identified by"].contains(&label.name)
                    && p("SQL")
                        .search(
                            lower,
                            line_start(text, label.start).max(back(text, label.stop, 200)),
                            label.stop,
                        )
                        .is_some()
                || label.name == "password"
                    && p("NETRC")
                        .search(lower, back(text, label.start, 120), label.start)
                        .is_some())
        {
            found = judge(note, label, value, "sign", ""); // IDENTIFIED BY 'X', and "login ann password X" of a .netrc file
        }
    }
    if found.is_none()
        && ["passphrase", "pass phrase", "pass-phrase", "unlock phrase"].contains(&label.name)
        && let Some(phrase) = p("PHRASE_LINE").at(text, after, end)
    {
        let words: Vec<&str> = words_of(phrase.text(text, 1)).collect();
        if words.len() > 3
            && words_only(phrase.text(text, 1))
            && !among("OTHER_THING", words[0])
            && !among("VERBS", words[0])
        {
            found = Some((phrase.range(1).start, phrase.range(1).end));
        }
    }
    if found.is_none()
        && label.name == "secret"
        && label.sure
        && let Some(joint) = p("BESIDE").at(lower, after, end)
    {
        let (first, last, _) = value_at(note, joint.end(), "");
        if shaped(trimmed(&text[first..last])) {
            found = Some((first, whole_value(text, first, last, "")));
        }
    }
    if let Some(found) = found {
        spans.push(found);
        chain(note, label, found.1, spans);
    } else if label.start > 0
        && label.full
        && !next_char(text, after).is_some_and(|letter| ":=".contains(letter))
        && !text[after..ahead(text, after, 80).min(line_end(text, after))].contains("[redacted")
    {
        reverse(note, label, spans);
    }
}

fn next_cells(note: &Note, label: &Label, mut start: usize) -> Option<(usize, usize)> {
    let text = note.text;
    let stop = line_end(text, start).min(ahead(text, start, LONGEST));
    for _ in 0..8 {
        start = start + text.get(start..stop)?.find('|')? + 1;
        start = stop - text[start..stop].trim_start_matches([' ', '\t']).len();
        let found = judge(note, label, start, "", "");
        if found.is_some() {
            return found;
        }
    }
    None
}

fn headed(note: &Note, label: &Label, start: usize, spans: &mut Spans) -> Option<(usize, usize)> {
    let text = note.text;
    if let Some(scheme) = p("SCHEME").at(&note.lower, start, text.len()) {
        let (first, last, _) = value_at(note, scheme.end(), "");
        let value = trimmed(&text[first..last]);
        if size(value) >= 8
            && !reference(value, "sign")
            && (mixed(value) || random_word(value, 3.5))
            && !wordy(value)
        {
            return Some((first, whole_value(text, first, last, "")));
        }
    }
    if label.name == "cookie" {
        for found in p("COOKIES").all(text, start, line_end(text, start)) {
            let value = found.text(text, 2);
            if mixed(value) && !reference(value, "sign") && !wordy(value) && random_word(value, 4.0)
            {
                push(spans, found.range(2));
            }
        }
    }
    None
}

fn chain(note: &Note, label: &Label, mut place: usize, spans: &mut Spans) {
    let text = note.text;
    for _ in 0..50 {
        let Some(joint) = p("CHAIN").at(&note.lower, place, text.len()) else {
            return;
        };
        let (first, last, quoted) = value_at(note, joint.end(), "");
        let value = trimmed(&text[first..last]);
        if value.is_empty()
            || text[..last].ends_with(':')
            || reference(value, "sign")
            || wordy(value)
            || assigned(value)
        {
            return;
        }
        if joint.text(text, 0).contains('\n') {
            let behind = if quoted { ahead(text, last, 1) } else { last };
            let line = text.get(behind..line_end(text, last)).unwrap_or("");
            if !blank(line.trim_matches(is_any("\"'`*_)|,;")))
                || size(value) < 8
                || !mixed(value)
                || !random_word(value, 4.0)
                || label.kind == 'P' && !striking(value)
            {
                return;
            }
        } else if label.kind == 'K' {
            if !opens(value, "is", false) {
                return;
            }
        } else if size(value) < 6 || !(mixed(value) || all_digits(value) || striking(value)) {
            return;
        }
        place = if quoted {
            last
        } else {
            whole_value(text, first, last, "")
        };
        spans.push((first, place));
    }
}

fn reverse(note: &Note, label: &Label, spans: &mut Spans) {
    let text = note.text;
    let begin = line_start(text, label.start).max(back(text, label.start, 140));
    if !text[begin..label.start].contains([' ', '\t', '<', '\u{2190}', '\u{21d0}', '(']) {
        return;
    }
    let Some(found) = p("REVERSE").search(text, begin, label.start) else {
        return;
    };
    let end = found.start();
    let start = begin
        + text[begin..end]
            .rfind([' ', '\t', '\n', '"', '\'', '`', '('])
            .map_or(0, |at| at + 1);
    if size(&text[start..end]) < 5 {
        return;
    }
    if let Some(following) = p("FOLLOWED").at(&note.lower, label.stop, text.len()) {
        let word = following.text(&note.lower, 1);
        if among("OTHER_THING", word) && !among("GOES_ON", word) {
            return;
        }
    }
    let kept = trimmed(&text[start..end]);
    let value = kept.trim_start_matches(['(', '<', '[', '*', '_']);
    let (first, last) = (start + kept.len() - value.len(), start + kept.len());
    let good = !value.is_empty()
        && !reference(value, "sign")
        && if "PW".contains(label.kind) {
            striking(value)
                || label.kind == 'P'
                    && mixed(value)
                    && !wordy(value)
                    && p("SAID_IS").at(text, last, text.len()).is_some()
        } else {
            opens(value, "is", false) && random_word(value, 3.6)
        };
    if good {
        spans.push((first, last));
    }
}

/// The words of small letters and digits in a text.
fn small_words(text: &str) -> HashSet<&str> {
    text.split(|letter: char| !(letter.is_ascii_lowercase() || letter.is_ascii_digit()))
        .filter(|word| !word.is_empty())
        .collect()
}

fn meets(words: &HashSet<&str>, list: &str) -> bool {
    words.iter().any(|word| among(list, word))
}

fn code_name(label: &Label) -> &'static str {
    match label.name {
        "pincode" | "pin code" | "duress" => "pin",
        name => name,
    }
}

fn code(note: &Note, label: &Label, spans: &mut Spans) {
    let (text, lower, name, end) = (
        note.text,
        note.lower.as_str(),
        code_name(label),
        note.text.len(),
    );
    let around = p("CODE_WORDS").search(lower, back(lower, label.start, 40), label.start);
    let mut earlier: Vec<&str> = around
        .as_ref()
        .map_or("", |found| found.text(lower, 1))
        .split([' ', '\t', '_'])
        .filter(|word| !word.is_empty())
        .map(|word| word.trim_end_matches([':', ',']))
        .collect();
    let mut last_word = earlier.last().copied().unwrap_or("");
    let written = &text[label.start..label.stop];
    let parts: Vec<&str> = p("LETTER_RUN")
        .all(written, 0, written.len())
        .iter()
        .map(|found| found.text(written, 0))
        .collect();
    let within = parts
        .len()
        .checked_sub(2)
        .map(|at| parts[at].to_ascii_lowercase());
    if name == "code"
        && let Some(within) = &within
    {
        (last_word, earlier) = (within, Vec::new()); // door_code, doorCode
    }
    if !among("LOCKS", last_word) && !among("LETTERED", last_word) {
        last_word = last_word.rsplit('-').next().unwrap_or("");
        if !among("NO_CODES", last_word) {
            last_word = earlier
                .iter()
                .copied()
                .find(|word| among("LOCKS", word))
                .unwrap_or(last_word); // "Locker 118, code 4821"
        }
    }
    let locks = among("LOCKS", last_word);
    let small = written.to_lowercase();
    if name == "code"
        && (among("NO_CODES", last_word) || parts.len() < 2 && small != "code" && small != "codes")
    {
        return;
    }
    if among("LETTERED", last_word)
        && ["code", "key", "otp"].contains(&name)
        && lettered(note, label, spans)
    {
        return;
    }
    let plural = written.ends_with(['s', 'S']);
    if (plural || lower[label.stop..].starts_with(" list"))
        && ["pin", "code"].contains(&name)
        && (name == "pin" || locks)
        && let Some(sign) = p("CODES_BEGIN").at(lower, label.stop, end)
        && let Some(said) = p("SAID").search(sign.text(lower, 0), 0, sign.text(lower, 0).len())
    {
        let said = said.text(sign.text(lower, 0), 0);
        for found in p("DIGIT_RUN").all(text, sign.end(), line_end(text, sign.end())) {
            // "PINs: visa 4821, debit 7730"
            let word = found.text(text, 0);
            let year = (word.starts_with("19") || word.starts_with("20"))
                && digits_in(word) == 4
                && ![":", "=", "|"].contains(&said);
            let before = char_before(text, found.start());
            if (4..=10).contains(&digits_in(word))
                && !year
                && !word_character(before)
                && !before.is_some_and(|letter| ".-".contains(letter))
                && next_char(text, found.end()).is_none_or(|letter| " ,;.)*\n".contains(letter))
            {
                push(spans, found.range(0));
            }
        }
        return;
    }
    if plural
        && name == "code"
        && p("CODES_FOR").at(lower, label.stop, end).is_some()
        && !["NO_CODES", "VERBS", "OTHER_THING"]
            .iter()
            .any(|list| among(list, last_word))
    {
        for found in p("DIGIT_RUN").all(text, label.stop, line_end(text, label.stop)) {
            // "codes for Ann 4821 and Tom 7730"
            if [4, 6].contains(&digits_in(found.text(text, 0)))
                && !p("YEAR").is_whole(found.text(text, 0))
                && !touched(text, found.start(), found.end())
                && p("CODE_ENDS").at(lower, found.end(), end).is_some()
            {
                push(spans, found.range(0));
            }
        }
        return;
    }
    if ["code", "pin", "combination"].contains(&name)
        && (locks || name == "pin")
        && let Some(change) = p("CODE_CHANGE").at(lower, label.stop, end)
        && digits_in(change.text(lower, 1)).min(digits_in(change.text(lower, 2))) > 3
    {
        push(spans, change.range(1)); // "changed from 4821 to 7730"
        push(spans, change.range(2));
        return;
    }
    let begin = line_start(text, label.start)
        .saturating_sub(1)
        .max(back(text, label.start, 80));
    if ["code", "pin", "combination", "combo", "unlock"].contains(&name)
        && let Some(found) = p("CODE_REVERSE").search(lower, begin, label.start)
    {
        let behind = lower[label.stop..ahead(lower, label.stop, 40)]
            .split('\n')
            .next()
            .unwrap_or("");
        if name != "code"
            || meets(
                &small_words(&format!("{} {behind}", &lower[begin..label.start])),
                "LOCKS",
            )
        {
            push(spans, found.range(1));
            return;
        }
    }
    let Some(found) = p("CODE_AFTER").at(lower, label.stop, end) else {
        return;
    };
    if !is_code(note, label, &found, last_word, written) {
        return;
    }
    let mut last = found.range(1).end;
    push(spans, found.range(1));
    while ["pin", "code", "combination"].contains(&name)
        && let Some(more) = p("MORE_CODES").at(lower, last, end)
    {
        last = more.range(2).end;
        let next = next_char(text, last);
        if more.has(1)
            && (among("NUMBERED", more.text(lower, 1))
                || p("CODE_ENDS").at(lower, last, end).is_none())
        {
            return; // "4821, unit 12"
        }
        if !(4..=8).contains(&digits_in(more.text(lower, 2)))
            || next.is_some_and(|letter| ":%".contains(letter))
            || word_character(next)
        {
            return;
        }
        push(spans, more.range(2));
    }
}

fn letter_at(text: &str, place: usize) -> bool {
    next_char(text, place).is_some_and(|letter| letter.is_ascii_alphabetic())
}

/// "till code: 4821", whatever it opens
fn any_code(note: &Note, found: &Found, last_word: &str, middle: &str) -> bool {
    let (lower, last) = (note.lower.as_str(), found.range(1).end);
    let digits = found.text(lower, 1);
    let size = digits_in(digits);
    if size != 4 && size != 6
        || p("YEAR").is_whole(digits)
        || !among("HAVING", last_word)
            && !among("SPOKEN", last_word)
            && ["NO_CODES", "VERBS", "OTHER_THING"]
                .iter()
                .any(|list| among(list, last_word))
    {
        return false;
    }
    let said = p("SAID").is_in(middle);
    let plain = last_word.is_empty()
        || among("SPOKEN", last_word) && !among("HAVING", last_word)
        || !last_word.bytes().all(|byte| byte.is_ascii_alphabetic()); // "the code", not "till code"
    let ends = p("CODE_ENDS").at(lower, last, lower.len()).is_some();
    !plain && (said || ends || size == 6)
        || ends && size == 6 && !digits.contains('-')
        || ends
            && !middle.contains('"')
            && (said || ["(", ","].contains(&middle.trim_matches([' ', '\t'])))
}

/// Whether the next line above without a number says that what stands below are prices, sizes or numbers of parts.
fn under_prices(note: &Note, place: usize) -> bool {
    let mut start = line_start(note.text, place);
    for _ in 0..12 {
        if start == 0 {
            return false;
        }
        let stop = start - 1;
        start = line_start(note.text, stop);
        let line = &note.lower[start..stop];
        if !line.trim_matches(is_any(" \t>|:`-")).is_empty() && digits_in(line) == 0 {
            return p("PRICES").is_in(line) && !p("CODE_NAMED").is_in(line);
        }
    }
    false
}

fn is_code(note: &Note, label: &Label, found: &Found, last_word: &str, written: &str) -> bool {
    let (text, lower, name) = (note.text, note.lower.as_str(), code_name(label));
    let (first, last) = (found.range(1).start, found.range(1).end);
    let (digits, middle) = (found.text(lower, 1), &lower[label.stop..first]);
    let following = next_char(text, last);
    let digit = |place: usize| next_char(text, place).is_some_and(|letter| letter.is_ascii_digit());
    if word_character(following)
        || following.is_some_and(|letter| {
            "%:/".contains(letter)
                || ".,".contains(letter) && digit(last + 1)
                || letter == '-' && letter_at(text, last + 1)
        })
        || p("UNIT").at(lower, last, lower.len()).is_some_and(|unit| {
            let unit = unit.text(lower, 1);
            among("UNITS", unit) || unit == "\u{20ac}" || unit == "$"
        })
        || p("DAY").is_whole(digits)
    {
        return false;
    }
    let (said, size) = (p("SAID").is_in(middle), digits_in(digits));
    if ["code", "pin"].contains(&name)
        && [4, 6].contains(&size)
        && !digits.contains('-')
        && !p("YEAR").is_whole(digits)
        && p("LINE_ENDS").at(text, last, text.len()).is_some()
        && p("LIST_MARK").is_whole(&text[line_start(text, label.start)..label.start])
    {
        return true; // "- code 4821" and nothing else in the line
    }
    let clock = size == 4 && digits < "2400" && digits.as_bytes()[2] < b'6';
    let locks = among("LOCKS", last_word);
    let sold = || {
        let begin = line_start(text, first).max(back(text, first, 60));
        p("MONEY").search(lower, begin, first).is_some() || under_prices(note, first)
    };
    match name {
        "lock" | "door" | "gate" | "garage" | "safe" | "alarm" | "alarm off" | "alarm on"
            if sold() =>
        {
            false // "the new door is 1890"
        }
        "code" if p("FAULT").is_in(middle) => false, // "the code review took 1200"
        "cvv" | "cvc" | "cv2" => size == 3 || size == 4,
        "ssn" | "social security number" | "social security no" => size == 9,
        "puk" => size >= 6,
        "pin" | "tan" | "otp" => {
            let capital = no_small(written.strip_suffix('s').unwrap_or(written));
            size >= 4
                && !middle.contains("gpio")
                && (capital
                    || name != "tan" && (said || locks || among("OWNERS", last_word))
                    || name == "otp" && size == 6
                    || name == "pin"
                        && (!last_word.is_empty()
                            || label.name != name
                            || text[..label.start].ends_with([' '])
                                && text[..label.start - 1].ends_with([',', ';', '.'])
                            || text[..label.start].ends_with('/'))
                        && !["NO_PASS", "SPOKEN", "VERBS"]
                            .iter()
                            .any(|list| among(list, last_word))
                        && ![
                            "please", "then", "user", "zip", "postal", "area", "post", "part",
                        ]
                        .contains(&last_word)
                        && !p("YEAR").is_whole(digits))
        }
        "geheimzahl" => size >= 4,
        "combination" | "combo" | "keypad" => {
            size >= 4 && !p("RATIO").is_whole(digits) && (said || name == "keypad" || locks)
        }
        "key box" | "keybox" | "lockbox" | "lock box" | "key safe" => (4..=8).contains(&size),
        "alarm" | "safe" | "door" | "gate" | "garage" | "alarm off" | "alarm on"
            if !middle.is_empty()
                && blank(middle)
                && following.is_none_or(|letter| " ,;.)\n".contains(letter)) =>
        {
            // "alarm 9328, safe 335387"
            let line = &lower[line_start(text, first).max(back(text, first, 200))
                ..line_end(text, first).min(ahead(text, first, 200))];
            (4..=8).contains(&size)
                && (["alarm", "safe", "alarm off", "alarm on"].contains(&name)
                    && !clock_like(digits)
                    || any_in(line, &["alarm", "keypad", "code", "pin"]) && p("SAID").is_in(line))
        }
        "locker" => p("TURNS").is_whole(digits),
        "lock" | "door" => {
            (4..=8).contains(&size)
                && !middle.contains(['|', '#'])
                && !middle
                    .split(|letter: char| !letter.is_ascii_lowercase())
                    .any(|word| among("NUMBERED", word))
                && (name == "lock" || said && !clock)
        }
        "unlock" | "alarm" | "gate" | "garage" | "safe" => {
            // "alarm: 9328", but not "alarm: 0645" unless the line speaks of a code
            (4..=8).contains(&size)
                && [":", "=", "\u{2013}", "\u{2014}"].contains(
                    &middle
                        .rsplit(')')
                        .next()
                        .unwrap_or("")
                        .trim_matches(is_any(" \t\n>*_")),
                )
                && (!clock
                    || lower[line_start(text, first).max(back(text, first, 200))
                        ..line_end(text, first).min(ahead(text, first, 200))]
                        .contains("code"))
        }
        _ if last_word == "your" => (5..=8).contains(&size) && said,
        "code" if any_code(note, found, last_word, middle) => true,
        _ => {
            let place = p("PLACE").search(middle, 0, middle.len());
            let mut about = small_words(place.as_ref().map_or("", |found| found.text(middle, 1)));
            let remark = p("REMARK").at(lower, last, lower.len()); // "Code: 4821 (gate)"
            about.extend(small_words(
                remark.as_ref().map_or("", |found| found.text(lower, 1)),
            ));
            locks
                && size
                    >= if ["security", "lock", "suitcase", "luggage"].contains(&last_word) {
                        3
                    } else {
                        4
                    }
                || meets(&about, "LOCKS") && size >= 4 && !meets(&about, "NO_CODES")
        }
    }
}

fn lettered(note: &Note, label: &Label, spans: &mut Spans) -> bool {
    let text = note.text;
    let stop = line_end(text, label.stop);
    let Some(sign) = p("CODES_BEGIN").at(&note.lower, label.stop, stop) else {
        return false;
    };
    let mut some = false;
    for found in p("SPLIT_CODE").all(text, sign.end(), stop) {
        if split_code(text, found.start(), found.end()) {
            push(spans, found.range(0));
            some = true;
        }
    }
    for found in p("CODES_LINE").all(text, sign.end(), stop) {
        let word = found.text(text, 0);
        if word.len() >= 6
            && digits_in(word) > 0
            && !p("PLAIN").is_whole(&word.to_lowercase())
            && !(wordy(word) && !word.contains('-'))
            && (mixed(word) || all_digits(&word.replace('-', "")))
        {
            push(spans, found.range(0));
            some = true;
        }
    }
    some
}

/// Whether words between these places are the parts of one code, 8f3k2 9dm1x, and no sizes, years or a part of something longer.
fn split_code(text: &str, first: usize, last: usize) -> bool {
    let parts = || text[first..last].split(' ');
    !touched(text, first, last)
        && !text[last..].starts_with([':', '%'])
        && !parts().any(|part| p("PLAIN").is_whole(&part.to_lowercase()))
        && !parts().all(|part| p("YEAR").is_whole(part))
}

// Secrets that a heading, a table or a first line names

type Names<'a> = &'a [&'static (String, char)];

fn label_of(text: &str, names: Names) -> Option<Label> {
    let text = text.trim_matches(is_any(" \t#>*_`\"':|?\u{ff1a}"));
    if text.is_empty() || size(text) > 70 || text.contains('=') || text.contains("[redacted") {
        return None;
    }
    let mut note = Note::new(text, names);
    let mut label = note.labels.pop()?;
    for other in note.labels.drain(..).rev() {
        if other.stop >= label.stop {
            label = other; // the first of those that end last
        }
    }
    let rest = note.lower[label.stop..].trim_matches(is_any(" \t*_`\"':"));
    let before: Vec<&str> = words_of(&note.lower[..label.start]).collect();
    if !rest.is_empty()
        && !["is", "are", "was", "ist"].contains(&rest)
        && !p("BEHIND_NAME").is_whole(rest)
        || before.len() > 6
        || label.name == "code"
            && before.last().map_or(
                (!rest.is_empty() || text.to_lowercase() != "codes")
                    && !text.to_lowercase().starts_with("codes for "),
                |word| !among("LOCKS", word),
            )
        || [
            "alarm",
            "gate",
            "garage",
            "safe",
            "unlock",
            "lock",
            "door",
            "locker",
            "alarm off",
            "alarm on",
        ]
        .contains(&label.name)
        || label.kind == 'K'
            && !label.sure
            && !["key", "token", "secret", "credential", "creds"].contains(&label.name)
    {
        return None;
    }
    label.before = note.lower[..label.stop].to_string();
    label.talk = label.kind == 'S' && ["seed", "wallet"].contains(&label.name)
        || note
            .lower
            .split(|letter: char| !letter.is_ascii_lowercase())
            .any(|word| among("VERBS", word));
    Some(label)
}

fn bare_part(text: &str, first: usize, last: usize) -> (usize, usize) {
    let space = [' ', '\t'];
    let part = text[first..last].trim_start_matches(space);
    let first = last - part.len();
    let last = first + part.trim_end_matches(space).len();
    let mut first = first;
    while let Some(letter) = text[first..last].chars().next() {
        if !(size(&text[first..last]) > 1 && "*_`\"'(<|".contains(letter)
            || space.contains(&letter))
        {
            break;
        }
        first += letter.len_utf8();
    }
    (
        first,
        first
            + text[first..last]
                .trim_end_matches(is_any("*_`\"')>,;|.} \t"))
                .len(),
    )
}

fn cell(
    text: &str,
    first: usize,
    last: usize,
    label: &Label,
    column: bool,
) -> Option<(usize, usize)> {
    if p("TAG").at(&text[first..last], 0, last - first).is_some() {
        return None;
    }
    let (first, mut last) = bare_part(text, first, last);
    let value = &text[first..last];
    if label.kind == 'N'
        && p("LETTERED_NAME").is_in(&label.before)
        && (p("CODES_LINE").is_whole(value) && mixed(value) && value.len() > 5
            || p("SPLIT_CODE").is_whole(value) && split_code(text, first, last))
    {
        return Some((first, last));
    }
    if value.is_empty() || size(value) > LONGEST || reference(value, "sign") {
        return None;
    }
    let vague = ["credential", "creds", "secret"].contains(&label.name);
    let good = if label.kind == 'S' {
        p("SEEDS").is_whole(value) && (!label.talk || words_of(value).count() > 11)
    } else if label.kind == 'N' {
        digits_in(value)
            >= if ["cvv", "cvc", "cv2"].contains(&label.name) {
                3
            } else {
                4
            }
            && p("CODE_CELL").is_whole(value)
            && (size(value) < 12 || !value.contains(' '))
    } else if value.contains([' ', '\t']) {
        if label.kind == 'P' && words_only(value) && (column || !label.talk) {
            return Some((first, last));
        }
        if label.kind != 'K' {
            for some in p("LINE_WORD").all(text, first, last) {
                let word = trimmed(some.text(text, 0));
                if shaped(word) {
                    return Some((some.start(), some.start() + word.len())); // ann / X
                }
            }
        }
        let word = words_of(value)
            .next()
            .unwrap_or("")
            .trim_end_matches(|letter| TRAILING.contains(letter) || "`\"'".contains(letter));
        last = first + word.len();
        !word.is_empty()
            && !reference(word, "sign")
            && if label.kind == 'K' {
                opens(word, "is", label.sure)
            } else {
                chosen(word)
            }
    } else if "LW".contains(label.kind) || vague && !opens(value, "sign", label.sure) {
        chosen(value)
    } else if label.kind == 'P' {
        let word = value.strip_suffix(['!', '?', '.']).unwrap_or(value);
        let good = (if label.full || column {
            passes(value, "sign", label.name)
        } else {
            chosen(value)
        }) && !(label.name == "pass" && all_digits(value));
        let plain = label.full
            && !label.talk
            && word.len() >= 5
            && word.bytes().all(|byte| byte.is_ascii_alphabetic());
        if !good && plain && value.ends_with('.') {
            last -= 1;
        }
        good || plain
    } else {
        opens(value, "sign", label.sure)
    };
    good.then_some((first, last))
}

/// The cells of a table row between these places.
fn cells(text: &str, first: usize, last: usize) -> Vec<(usize, usize)> {
    let (mut out, mut start) = (Vec::new(), first);
    for (at, _) in text[first..last].match_indices('|') {
        let at = first + at;
        if at == first || !text[..at].ends_with('\\') {
            out.push((start, at));
            start = at + 1;
        }
    }
    out.push((start, last));
    if unindented(&text[out[0].0..out[0].1]).is_empty() {
        out.remove(0);
    }
    if out.last().is_some_and(|(first, last)| {
        text[*first..*last]
            .trim_matches(is_any(" \t\"'}])"))
            .is_empty()
    }) {
        out.pop();
    }
    out
}

/// The fields of a line of comma-separated values.
fn fields(text: &str, first: usize, last: usize, sign: char) -> Vec<(usize, usize)> {
    let (mut out, mut start, mut quoted) = (Vec::new(), first, false);
    for (at, letter) in text[first..last].char_indices() {
        if letter == '"' {
            quoted = !quoted;
        } else if letter == sign && !quoted {
            out.push((start, first + at));
            start = first + at + 1;
        }
    }
    out.push((start, last));
    out
}

/// The lines of a text.
struct Lines<'a> {
    text: &'a str,
    starts: Vec<usize>,
}

impl<'a> Lines<'a> {
    fn new(text: &'a str) -> Self {
        let starts = std::iter::once(0)
            .chain(text.match_indices('\n').map(|(at, _)| at + 1))
            .collect();
        Self { text, starts }
    }
    fn len(&self) -> usize {
        self.starts.len()
    }
    fn span(&self, index: usize) -> (usize, usize) {
        (
            self.starts[index],
            self.starts
                .get(index + 1)
                .map_or(self.text.len(), |next| next - 1),
        )
    }
    fn line(&self, index: usize) -> &'a str {
        let (first, last) = self.span(index);
        &self.text[first..last]
    }
}

fn mark_of(line: &str) -> usize {
    p("LIST_MARK")
        .at(line, 0, line.len())
        .map_or(0, |found| found.end())
}

fn is_item(line: &str) -> bool {
    !line[..mark_of(line)]
        .trim_matches([' ', '\t', '>'])
        .is_empty()
}

fn heading(line: &str) -> Option<(usize, &str)> {
    p("HEADING")
        .at(line, 0, line.len())
        .map(|found| (found.text(line, 1).len(), found.text(line, 2)))
}

fn starts_fence(line: &str) -> bool {
    ANY_FENCE.at(line, 0, line.len()).is_some()
}

/// Secrets whose name stands over them: a heading, a line that ends with it, the head of a column.
fn placed(note: &Note, spans: &mut Spans) {
    let lines = Lines::new(note.text);
    let wanted: BTreeSet<usize> = note
        .labels
        .iter()
        .map(|label| lines.starts.partition_point(|start| *start <= label.start) - 1)
        .collect();
    let mut done = None;
    for index in wanted {
        if done.is_some_and(|done| index <= done) {
            continue;
        }
        let line = lines.line(index);
        let mark = mark_of(line);
        if mark == line.len() || starts_fence(line) {
            continue;
        }
        let Some((depth, title)) = heading(line) else {
            if index + 1 < lines.len() {
                let under = lines.line(index + 1).trim_matches([' ', '\t', '>']);
                if under.len() >= 3
                    && (under.bytes().all(|byte| byte == b'=')
                        || under.bytes().all(|byte| byte == b'-'))
                    && let Some(label) = label_of(line, &note.names)
                {
                    under_heading(
                        note,
                        &lines,
                        index + 1,
                        if under.contains('=') { 1 } else { 2 },
                        &label,
                        spans,
                    );
                    continue;
                }
            }
            if let Some(row) = columns(note, &lines, index, spans) {
                done = Some(row);
            } else if let Some(label) = label_of(&line[mark..], &note.names) {
                under_line(note, &lines, index, &label, spans);
            }
            continue;
        };
        if let Some(label) = label_of(title, &note.names) {
            under_heading(note, &lines, index, depth, &label, spans);
        }
    }
}

/// Take the secrets of a table or of comma-separated values whose first line is this one, and give the last line of it.
/// The name of a secret at the head of a column. "Code" is one beside "door", and "pin" is none beside "signal".
fn head_of(text: &str, line: &str, names: Names) -> Option<Label> {
    let (label, lower) = (label_of(text, names), line.to_lowercase());
    let word = text.trim_matches(is_any(" \t*_")).to_lowercase();
    if label.is_none() && ["code", "codes"].contains(&word.as_str()) && p("LOCK_NOUN").is_in(&lower)
    {
        return label_of("door code", names);
    }
    label.filter(|label| label.name != "pin" || !p("WIRING").is_in(&lower))
}

fn columns(note: &Note, lines: &Lines, index: usize, spans: &mut Spans) -> Option<usize> {
    let text = note.text;
    if index + 1 == lines.len() {
        return None;
    }
    let (first, last) = lines.span(index);
    let first = last - unindented(&text[first..last]).len();
    let (line, following) = (&text[first..last], lines.line(index + 1));
    let part = |part: &(usize, usize)| &text[part.0..part.1];
    let (heads, mut row, sign) =
        if line.contains('|') && following.contains('-') && p("DELIMITER").is_whole(following) {
            let heads: Vec<_> = cells(text, first, last)
                .iter()
                .map(|cell| head_of(part(cell), line, &note.names))
                .collect();
            (heads, index + 2, '|')
        } else {
            let sign = ['\t', ';', ',']
                .into_iter()
                .find(|sign| line.contains(*sign) && following.contains(*sign))?;
            let mut parts = fields(text, first, last, sign);
            // Other words can stand before the first name.
            let (a, b) = parts[0];
            let front = &text[a..back(text, b, 1).max(a)];
            parts[0].0 = a + front.rfind(['"', ':', '.']).map_or(0, |at| at + 1);
            if !parts
                .iter()
                .all(|field| p("HEAD_FIELD").is_whole(part(field)))
            {
                return None;
            }
            let heads = parts
                .iter()
                .map(|field| head_of(&part(field).replace('_', " "), line, &note.names))
                .collect();
            (heads, index + 1, sign)
        };
    if heads.iter().all(Option::is_none) {
        return None;
    }
    let begin = row;
    while row < lines.len() && lines.line(row).contains(sign) {
        let (first, last) = lines.span(row);
        let parts = if sign == '|' {
            cells(text, first, last)
        } else {
            fields(text, first, last, sign)
        };
        if sign != '|' && parts.len() + 1 < heads.len() {
            break;
        }
        // Words can stand before the first line.
        let skip = if sign == '|' {
            heads.len().saturating_sub(parts.len())
        } else {
            0
        };
        for (head, (first, last)) in heads.iter().skip(skip).zip(parts) {
            if let Some(head) = head
                && let Some(found) = cell(text, first, last, head, true)
                && (head.full || head.kind != 'P' || chosen(&text[found.0..found.1]))
            {
                spans.push(found);
            }
        }
        row += 1;
    }
    (row > begin).then(|| row - 1)
}

fn under_heading(
    note: &Note,
    lines: &Lines,
    index: usize,
    depth: usize,
    label: &Label,
    spans: &mut Spans,
) {
    let mut waiting = true;
    for row in index + 1..lines.len() {
        let (first, last) = lines.span(row);
        let line = lines.line(row);
        if unindented(line).is_empty() || starts_fence(line) || COMMENT.is_whole(line) {
            continue;
        }
        if let Some((deep, title)) = heading(line) {
            if deep <= depth || label_of(title, &note.names).is_some() {
                return;
            }
            waiting = false;
            continue;
        }
        let took = entry(
            note,
            first + mark_of(line),
            last,
            label,
            spans,
            waiting,
            !waiting,
        );
        waiting = waiting && took && "NS".contains(label.kind);
    }
}

fn under_line(note: &Note, lines: &Lines, index: usize, label: &Label, spans: &mut Spans) {
    let line = lines.line(index);
    let (indent, marked) = (line.len() - unindented(line).len(), is_item(line));
    let (mut blanks, mut took) = (0, false);
    for row in index + 1..lines.len() {
        let (first, last) = lines.span(row);
        let line = lines.line(row);
        if unindented(line).is_empty() {
            blanks += 1;
            let most = if took && !marked && row + 1 < lines.len() && !is_item(lines.line(row + 1))
            {
                0
            } else {
                2
            };
            if blanks > most {
                return;
            }
            continue;
        }
        if starts_fence(line) || COMMENT.is_whole(line) {
            if took {
                return;
            }
            continue;
        }
        let (mark, item, deep) = (
            mark_of(line),
            is_item(line),
            line.len() - unindented(line).len(),
        );
        let beside = marked && item && deep <= indent;
        if heading(line).is_some()
            || beside && (took || words_of(&line[mark..]).count() > 1)
            || label_of(&line[mark..], &note.names).is_some()
            || !entry(
                note,
                first + mark,
                last,
                label,
                spans,
                !took || item || "NS".contains(label.kind),
                false,
            )
        {
            return;
        }
        took = true;
    }
}

/// Take the secret from a line under a name: the line itself, or what stands in it behind the name of a service.
fn entry(
    note: &Note,
    mut first: usize,
    last: usize,
    label: &Label,
    spans: &mut Spans,
    alone: bool,
    section: bool,
) -> bool {
    let text = note.text;
    if (alone
        || !text[first..last]
            .trim_matches([' ', '\t'])
            .contains([' ', '\t', ':', '=', '|']))
        && let Some(found) = cell(text, first, last, label, false)
        && !(section && label.name == "code")
    {
        spans.push(found);
        return true;
    }
    if label.kind == 'N'
        && p("LISTED_CODE").is_whole(&text[first..last])
        && let Some(listed) = p("LISTED_CODE").at(text, first, last)
        && !p("YEAR").is_whole(listed.text(text, 1))
    {
        push(spans, listed.range(1));
        return true;
    }
    if "SN".contains(label.kind) || label.kind == 'P' && !label.full {
        return false;
    }
    let loose = label.kind != 'K' || ["credential", "creds", "secret"].contains(&label.name);
    for _ in 0..8 {
        let line = &text[first..last];
        let Some(found) = p("ENTRY").at(line, 0, line.len()) else {
            return false;
        };
        let name = found
            .text(line, 1)
            .trim_matches(is_any(" \t*_`\"'|"))
            .to_lowercase();
        let start = first + found.range(2).start;
        let (a, b, quoted) = value_at(note, start, "");
        let value = trimmed(&text[a..b.min(last).max(a)]);
        if !value.is_empty()
            && !reference(value, "sign")
            && (!wordy(value) || label.kind == 'P' && human(value))
            && !among("PLAIN_FIELDS", &name)
        {
            let rest = text
                .get(a + value.len()..last)
                .unwrap_or("")
                .trim_matches(is_any("\"'`*_|)"));
            if label.kind == 'K' && opens(value, "is", true)
                || loose
                    && (chosen(value)
                        || label.kind == 'P'
                            && mixed(value)
                            && size(value) >= 6
                            && blank(rest)
                            && line[found.range(1).end..found.range(2).start].contains(':'))
            {
                spans.push(if quoted { (a, b) } else { (a, a + value.len()) });
                return true;
            }
        }
        first = start;
    }
    false
}

/// name: DB_PASSWORD, value: X, as in Kubernetes files, XML and JSON.
fn pairs(note: &Note, spans: &mut Spans) {
    for label in note.labels.iter().filter(|label| "PK".contains(label.kind)) {
        if let Some(after) = p("PAIR_AFTER").at(&note.lower, label.stop, note.text.len())
            && p("PAIR_BEFORE")
                .search(&note.lower, back(note.text, label.start, 20), label.start)
                .is_some()
        {
            spans.extend(judge(note, label, after.end(), "sign", ""));
        }
    }
}

// Commands and addresses

fn placeholder(value: &str) -> bool {
    let small = value.to_lowercase();
    let small = small.trim_matches(['[', ']', '<', '>']);
    small.is_empty()
        || among("PLACEHOLDERS", small)
        || value.starts_with(['<', '{', '[', '*'])
        || p("VARIABLE").is_whole(value)
        || value.starts_with("${")
        || value.starts_with("$(")
        || small.starts_with("%7b")
        || small.ends_with("password")
        || small.ends_with("_pass")
        || same(value)
        || small.contains("[redacted")
}

fn any_in(text: &str, words: &[&str]) -> bool {
    words.iter().any(|word| text.contains(word))
}

/// Whether a text holds a word of one of the lists in the rules file.
fn any_of(lower: &str, list: &str) -> bool {
    ALL.words[list].iter().any(|word| lower.contains(word))
}

/// The lines with a number of three digits or three small ones, and those with letters and digits in one word, with
/// the line end before them. Lines that follow each other are one. In no others can there be a code, or a password as
/// people choose them.
fn lines_with(text: &str) -> [Vec<(usize, usize)>; 2] {
    let mut out = [Vec::<(usize, usize)>::new(), Vec::new()];
    let (mut place, bytes) = (0, text.as_bytes());
    while let Some(at) = bytes[place..].iter().position(u8::is_ascii_digit) {
        let (begin, end) = (line_start(text, place + at), line_end(text, place + at));
        let (mut small, mut number, mut both) = (0, false, false);
        for word in text[begin..end].split([' ', '\t']) {
            if !word.bytes().any(|byte| byte.is_ascii_digit()) {
                continue;
            }
            let long = size(word) > 5;
            small += size(word).div_ceil(2); // as many small numbers can be in it
            number = number || has_run(word, 3, |byte| byte.is_ascii_digit());
            both = both || long && word.bytes().any(|byte| byte.is_ascii_alphabetic());
        }
        number = number || small > 2 && p("TRIPLE").is_in(&text[begin..end].to_ascii_lowercase());
        for (wanted, out) in [number, both].into_iter().zip(&mut out) {
            let first = begin.saturating_sub(1);
            match out.last_mut() {
                _ if !wanted => {}
                Some(before) if before.1 == first && first > 0 => before.1 = end,
                _ => out.push((first, end)),
            }
        }
        place = end;
    }
    out
}

/// Whether the line of a number speaks of something else than a lock: of a postal code, or of a price or a measure and no
/// code.
fn elsewhere(text: &str, first: usize, last: usize) -> bool {
    let digit = |place: usize| next_char(text, place).is_some_and(|letter| letter.is_ascii_digit());
    if next_char(text, last).is_some_and(|letter| ".,".contains(letter)) && digit(last + 1) {
        return true; // 1204.40
    }
    let begin = line_start(text, first);
    let line = lowered(&text[begin..line_end(text, last)]);
    let before = p("WORD_BEFORE").search(&line, 0, first - begin);
    if before.is_some_and(|found| among("PAGES", found.text(&line, 1))) {
        return true;
    }
    p("FAULT").is_in(&line)
        || p("OTHER_CODE").is_in(&line)
        || p("TRADE").is_in(&line) && !p("CODE_NAMED").is_in(&line)
}

fn commands(note: &Note, spans: &mut Spans) {
    let (text, lower, end) = (note.text, note.lower.as_str(), note.text.len());
    if text.contains("://") {
        for found in p("ADDRESS").all(text, 0, end) {
            let value = found.text(text, 2);
            let port = value
                .split_once('/')
                .is_some_and(|(port, _)| all_digits(port) && port.len() < 6);
            if (size(value) > 3 || mixed(value)) && !placeholder(value) && !port {
                push(spans, found.range(2));
            }
        }
        for found in p("ADDRESS_TOKEN").all(text, 0, end) {
            if mixed(found.text(text, 1)) && !wordy(found.text(text, 1)) {
                push(spans, found.range(1));
            }
        }
        if text.contains('=') {
            for found in p("SIGNED").all(lower, 0, end) {
                let value = found.text(text, 1);
                if mixed(value) && !wordy(value) && random_word(value, 4.0) {
                    push(spans, found.range(1));
                }
            }
        }
        if any_in(lower, &["hook", "/deploy/"]) {
            // Whoever knows the address of a webhook can call it.
            for found in p("HOOK").all(lower, 0, end) {
                if p("CODE_HOST").is_in(found.text(lower, 0)) {
                    continue;
                }
                for part in p("LONG_PART").all(text, found.start(), found.end()) {
                    let value = part.text(text, 0);
                    if mixed(value) && !wordy(value) && random_word(value, 5.0) {
                        push(spans, part.range(0));
                    }
                }
            }
        }
    }
    for command in commands_in(lower) {
        let kind = command.words[0].as_str();
        let places = match command.lines {
            '#' => &note.numbered,
            '%' => &note.mingled,
            _ => &vec![(0, end)],
        };
        for found in places
            .iter()
            .flat_map(|(first, last)| command.pattern.all(text, *first, *last))
        {
            let Some(group) = (1..found.groups.group_len()).find(|group| found.has(*group)) else {
                continue;
            };
            let Range { mut start, end } = found.range(group);
            if kind == "echo" && found.text(text, 0).contains("chpasswd") {
                start += text[start..end].find(':').map_or(0, |at| at + 1);
            }
            let value = if command.lines != ' ' {
                trimmed(&text[start..end])
            } else {
                &text[start..end]
            };
            let end = start + value.len();
            if value.is_empty()
                || placeholder(value)
                || command.wary && elsewhere(text, start, end)
                || command.doubtful
                    && (value.contains('/')
                        || command.lines != ' '
                            && (p("YEAR_NAME").is_whole(value)
                                || size(value) > 31 && p("HEX").is_whole(value))
                        || !chosen(value.trim_end_matches('='))
                        || reference(value, ""))
                || kind == "login"
                    && value
                        .bytes()
                        .all(|byte| byte.is_ascii_digit() || byte == b':')
                || kind == "zip" && p("FILE").is_whole(&value.to_lowercase())
            {
                continue;
            }
            spans.push((start, end));
        }
    }
    for (name, sign) in [
        ("BARE_ADDRESS", "@"),
        ("MAIL_PAIR", "@"),
        ("SLASH_PAIR", " / "),
    ] {
        let address = name == "BARE_ADDRESS";
        let mut from = 0;
        while let Some(at) = text[from..].find(sign).map(|at| from + at) {
            from = at + 1;
            let line = line_start(text, at);
            let begin = if line == 0 { 0 } else { line - 1 }.max(back(text, at, 104));
            let stop = line_end(text, at).min(ahead(text, at, 260));
            if address && !text[begin..at].contains(':') {
                continue;
            }
            let Some(found) = p(name).search(text, begin, stop) else {
                continue;
            };
            if found.start() > at || at >= found.end() {
                continue;
            }
            let value = trimmed(found.text(text, 1));
            let after = found.range(1).end;
            let good = if address {
                !text
                    .get(after + 1..)
                    .is_some_and(|rest| rest.starts_with("sha"))
                    && !found.text(text, 0).contains("mailto:")
            } else {
                !value.contains(['/', '?'])
                    && value.matches(['@', '.']).count() < 2
                    && (size(value) >= 8 || signed(value))
                    && (name != "SLASH_PAIR"
                        || digits_in(value) > 2
                        || signed(value)
                        || human(value) && size(value) > 11)
            };
            if good && chosen(value) && !reference(value, "sign") {
                spans.push((found.range(1).start, found.range(1).start + value.len()));
            }
        }
    }
    let edge = |at: usize, more: &str| {
        let before = char_before(text, at);
        !word_character(before) && !before.is_some_and(|letter| more.contains(letter))
    };
    // Where some words stand in those lines
    let places = |lines: &[(usize, usize)], word: &str| -> Vec<usize> {
        let of =
            |(first, last): &(usize, usize)| (*first, lower[*first..*last].match_indices(word));
        (lines.iter().map(of))
            .flat_map(|(first, found)| found.map(move |(at, _)| first + at))
            .collect()
    };
    for account in &ALL.words["ACCOUNTS"] {
        for at in places(&note.mingled, account) {
            if edge(at, "./@-")
                && let Some(found) = p("ADMIN_PAIR").at(lower, at + account.len(), end)
                && {
                    let value = trimmed(found.text(text, 1));
                    shaped(value)
                        || human(value)
                            && !p("COUNTED").is_in(value)
                            && !reference(value, "sign")
                            && !value.starts_with(|letter: char| letter.is_ascii_digit())
                }
            {
                let start = found.range(1).start;
                spans.push((start, start + trimmed(found.text(text, 1)).len()));
            }
        }
    }
    if !note.numbered.is_empty() && ANY_PLACE.are_in(lower) {
        for (name, words) in [("UNLOCKS", "OPENERS"), ("PRESS", "PRESSERS")] {
            for at in (ALL.words[words].iter()).flat_map(|word| places(&note.numbered, word)) {
                if edge(at, "")
                    && let Some(found) = p(name).at(lower, at, end)
                    && digits_in(found.text(lower, 1)) >= 4
                    && !touched(text, found.range(1).start, found.range(1).end)
                    && char_before(text, found.range(1).start) != Some('#')
                    && !unit_behind(note, found.range(1).end, end)
                    && meets(
                        &small_words(&lower[line_start(text, at)..line_end(text, found.end())]),
                        "PLACES",
                    )
                {
                    push(spans, found.range(1));
                }
            }
        }
    }
    if text.contains('(') && any_of(lower, "CALL_NEAR") {
        for found in p("CALL").all(lower, 0, end) {
            for string in p("STRING").all(text, found.start(), found.end()) {
                let group = if string.has(1) { 1 } else { 2 };
                let value = string.text(text, group);
                if chosen(value) && !reference(value, "sign") && !value.contains(['/', '.']) {
                    push(spans, string.range(group));
                }
            }
        }
    }
    if text.contains('\n') && any_of(lower, "USER_NEAR") {
        for found in p("USER_LINE").all(lower, 0, end) {
            let value = found.text(text, 1);
            if chosen(value) && !reference(value, "sign") && !value.contains([';', ',', '=']) {
                push(spans, found.range(1));
            }
        }
    }
    if any_in(lower, &["p:", "p="]) && any_in(lower, &["u:", "u=", "user", "u/n"]) {
        for found in p("USER_P").all(lower, 0, end) {
            let value = trimmed(found.text(text, 1));
            if !value.is_empty() && mixed(value) && !reference(value, "sign") {
                spans.push((found.range(1).start, found.range(1).start + value.len()));
            }
        }
    }
    if any_of(lower, "WALLET_NEAR") {
        for found in p("SEED_LINE").all(text, 0, end) {
            let words: Vec<&str> = words_of(found.text(text, 1)).collect();
            if [12, 15, 18, 21, 24].contains(&words.len())
                && !words.iter().any(|word| among("SPOKEN", word))
            {
                push(spans, found.range(1));
            }
        }
    }
    if text.matches(':').count() > 3 && p("PGPASS_END").is_in(text) {
        for found in p("PGPASS").all(text, 0, end) {
            let value = found.text(text, 1);
            if !found.text(text, 0).contains("//")
                && !reference(value, "sign")
                && (mixed(value) || value.chars().all(char::is_alphabetic))
            {
                push(spans, found.range(1));
            }
        }
    }
}

/// Whether a text can name a lock. openings() takes no number for a code without one, or without the word for a code,
/// which is a name too.
fn noun_in(lower: &str) -> bool {
    ANY_NOUN.are_in(lower) || any_of(lower, "SHORT_STEMS") && p("SHORT_NOUN").is_in(lower)
}

/// A number in a line that speaks of a lock and of opening it: "The padlock on the shed opens at 4821".
fn openings(note: &Note, spans: &mut Spans) {
    let (text, lower, end) = (note.text, note.lower.as_str(), note.text.len());
    if note.numbered.is_empty() || !noun_in(lower) && !p("CODE_WORD").is_in(lower) {
        return;
    }
    let mut doubts = Vec::new();
    for found in p("LONE_NUMBER").all(text, 0, end) {
        let (number, first, last) = (
            found.text(text, 1),
            found.range(1).start,
            found.range(1).end,
        );
        let following = next_char(text, last);
        if touched(text, first, last)
            && !(text[..first].ends_with('=') && !touched(&text[first..], 0, last - first))
            || char_before(text, first).is_some_and(|letter| "#$\u{20ac}\u{a3}:~+".contains(letter))
            || following.is_some_and(|letter| ":%".contains(letter))
            || following == Some(',')
                && next_char(text, last + 1).is_some_and(|letter| letter.is_ascii_digit())
        {
            continue;
        }
        let begin = line_start(text, first);
        if p("AREA_CODE")
            .search(text, begin.max(back(text, first, 5)), first)
            .is_some()
        {
            continue; // the end of a telephone number
        }
        if p("NUMBER_GOES_ON").at(text, last, end).is_some() {
            continue; // its beginning
        }
        let mut from = begin;
        if begin > 1 && text[..begin - 1].ends_with('?') {
            from = line_start(text, begin - 1); // the answer to a question
        }
        let bare = number.trim_end_matches('*');
        let space = |byte: u8| b" \t\n".contains(&byte);
        let mut before = from.max(back(text, first, 160));
        while from < before && before < first && !space(text.as_bytes()[before - 1]) {
            before += 1; // not from the middle of a word: a headlock is no lock
        }
        let mut behind = line_end(text, last).min(ahead(text, last, 80));
        while last < behind && behind < end && !space(text.as_bytes()[behind]) {
            behind -= 1;
        }
        let line = &lower[before..behind];
        if p("OTHER_CODE").is_in(line) || p("PROGRAM").is_in(line) && !p("WALL").is_in(line) {
            continue;
        }
        // Without a lock the number has to stand by itself.
        let alone = || {
            [4, 6].contains(&digits_in(number))
                && !p("MACHINE_CODE").is_in(line)
                && p("SET_OFF")
                    .search(lower, from.max(back(text, first, 100)), first)
                    .is_some()
                && p("CODE_DONE").at(text, last, end).is_some()
        };
        if !p("LOCK_NOUN").is_in(line) && !alone() {
            continue;
        }
        let before = p("WORD_BEFORE").search(lower, begin.max(back(text, first, 30)), first);
        let word = before.as_ref().map_or("", |found| found.text(lower, 1));
        if p("ABBREVIATION")
            .search(text, begin.max(back(text, first, 6)), first)
            .is_some()
            && !among("CODE_SAYING", word)
            && !p("LOCK_NOUN").is_whole(word)
        {
            continue; // licence plate KLM 4471
        }
        if text[..first].ends_with('=') && !p("LOCK_NOUN").is_whole(word) {
            continue; // maxAge=3600
        }
        let sure = among("CODE_SAYING", word);
        let data = before
            .as_ref()
            .is_some_and(|found| found.text(lower, 0).contains('"'));
        if (digits_in(number) == 7 || data) && !sure {
            continue; // a telephone number, or data
        }
        if among("NUMBERED", word)
            && !before
                .as_ref()
                .is_some_and(|found| found.text(lower, 0).contains(','))
            || among("NAMED_DOORS", word)
                && digits_in(number) != 6
                && before.as_ref().is_some_and(|found| {
                    found.text(lower, 0)[word.len()..]
                        .trim_matches([' ', '\t'])
                        .is_empty()
                })
                && !p("STAY").is_in(line)
            || !sure
                && (p("YEAR").is_whole(bare)
                    || clock_like(bare)
                        && (among("TIMES", word)
                            || p("TIME_RANGE")
                                .search(lower, from.max(back(text, first, 14)), first)
                                .is_some()))
        {
            continue;
        }
        let timed = !sure
            && clock_like(bare)
            && (!["alarm", "gate"].contains(&word) || number < "1000")
            && !among("UNTIMED", word)
            && word != "door"
            && char_before(text, first) != Some('(')
            && !p("CODE_SAID").is_in(line);
        if p("MONEY")
            .search(lower, from.max(back(text, first, 60)), first)
            .is_some()
            || text[..first].ends_with('(')
                && char_before(text, first - 1).is_some_and(|letter| letter.is_ascii_alphabetic())
        {
            continue;
        }
        if under_prices(note, first) || !p("OPENING").is_in(line) && p("PRICED").is_in(line) {
            continue;
        }
        if !p("OPENING").is_in(line)
            && before
                .as_ref()
                .is_some_and(|found| found.text(lower, 0).contains(['|', ';']))
        {
            continue; // a table of other things
        }
        if !p("OPENING").is_in(line)
            && (![4, 6].contains(&digits_in(number))
                || p("CODE_ENDS").at(lower, last, end).is_none()
                || char_before(text, first).is_some_and(|letter| "`|".contains(letter)))
        {
            continue; // nothing says that it is a code, so it has to look like one
        }
        if let Some(other) = p("FOR").at(lower, last, end)
            && p("LOCK_NOUN")
                .search(
                    lower,
                    other.end(),
                    ahead(text, other.end(), 16).min(line_end(text, last)),
                )
                .is_none()
            && !p("OPENING").is_in(line)
        {
            continue;
        }
        let known = [
            "is", "was", "as", "opens", "works", "unlocks", "disarms", "this", "gets", "unless",
        ];
        if p("UNIT").at(lower, last, end).is_some_and(|unit| {
            let unit = unit.text(lower, 1);
            among("UNITS", unit)
                || ["\u{20ac}", "$"].contains(&unit)
                || unit.ends_with('s') && !known.contains(&unit)
        }) {
            continue;
        }
        push(if timed { &mut doubts } else { spans }, found.range(1));
    }
    if !doubts.is_empty() {
        // 1132 can be a time, but not in "gate 8821, alarm 1132".
        let coded: HashSet<usize> = spans
            .iter()
            .filter(|(a, b)| all_digits(text[*a..*b].trim_end_matches(['#', '*'])))
            .map(|(a, _)| line_start(text, *a))
            .collect();
        doubts.retain(|(first, _)| coded.contains(&line_start(text, *first)));
        spans.extend(doubts);
    }
}

/// Whether four digits can be a time: 0645.
fn clock_like(digits: &str) -> bool {
    digits.len() == 4 && digits < "2400" && digits.as_bytes()[2] < b'6'
}

/// Kiln4821: one word with a number behind it and nothing around that names it.
fn lone(note: &Note, spans: &mut Spans) {
    let text = note.text;
    for name in ["LONE_PASSWORD", "LONE_SAID"] {
        for found in
            (note.mingled.iter()).flat_map(|(first, last)| p(name).all(text, *first, *last))
        {
            let first = found.range(1).start;
            let value = trimmed_more(found.text(text, 1));
            let word = if found.has(2) {
                found.text(text, 2).to_ascii_lowercase()
            } else {
                String::new()
            };
            if !among("NUMBERED_NAMES", &word)
                && !p("YEAR_NAME").is_whole(value)
                && !p("SIZED").is_whole(&value.to_lowercase())
            {
                spans.push((first, first + value.len()));
            }
        }
    }
}

fn trimmed_more(text: &str) -> &str {
    text.trim_end_matches(|letter| TRAILING.contains(letter) || letter == '!' || letter == '?')
}

/// User and password beside each other: "Login: kiln / X", "creds: kiln X", "log in with kiln:X".
fn logins(note: &Note, spans: &mut Spans) {
    let (text, end, mut place) = (note.text, note.text.len(), 0);
    if !any_of(&note.lower, "LOGIN_NEAR") {
        return;
    }
    while let Some(found) = p("LOGIN").search(&note.lower, place, end) {
        place = found.range(1).start;
        let (first, last) = (found.range(3).start, found.range(3).end);
        let value = trimmed(&text[first..last]);
        if !value.is_empty()
            && !value.contains("//")
            && !reference(value, "sign")
            && !reference(found.text(&note.lower, 1), "sign")
            && !wordy(value)
            && (chosen(value)
                || ["/", ":"].contains(&found.text(text, 2)) && mixed(value) && size(value) >= 6)
        {
            place = last;
            spans.push((first, first + value.len()));
        }
    }
}

/// Card numbers, by their check digit, and the numbers of the American social security.
fn cards(note: &Note, spans: &mut Spans) {
    let (text, end) = (note.text, note.text.len());
    if !has_run(text, 11, |byte| {
        byte.is_ascii_digit() || byte == b' ' || byte == b'-'
    }) {
        return;
    }
    for number in p("LONG_NUMBER").ranges(text) {
        let word = &text[number.clone()];
        let drive = p("DRIVE_KEY").is_whole(word);
        if number.len() > 40 && !drive {
            continue; // a row of numbers
        }
        if drive
            || p("SSN").is_whole(word)
                && !touched(text, number.start, number.end)
                && !word.starts_with('9')
                && !word.starts_with("000")
                && !word.starts_with("666")
        {
            push(spans, number.clone());
        }
        for found in p("CARD").all(text, number.start, number.end) {
            let (first, last) = (found.start(), found.end());
            let digits: Vec<u32> = text[first..last]
                .chars()
                .filter_map(|letter| letter.to_digit(10))
                .collect();
            let sum: u32 = digits
                .iter()
                .rev()
                .enumerate()
                .map(|(place, digit)| if place % 2 == 1 { digit * 2 } else { *digit })
                .map(|digit| if digit > 9 { digit - 9 } else { digit })
                .sum();
            if sum.is_multiple_of(10)
                && digits.iter().any(|digit| *digit != digits[0])
                && !touched(text, first, last)
                && (digits.len() < last - first
                    || p("CARD_WORD")
                        .search(&note.lower, back(text, first, 60), ahead(text, last, 40))
                        .is_some())
            {
                spans.push((first, last));
                if let Some(more) = p("AFTER_CARD").at(&note.lower, last, end) {
                    push(spans, more.range(if more.has(1) { 1 } else { 2 })); // 09/29 and the number on the back
                }
            }
        }
    }
}

/// Whether a number is a part of something longer.
fn touched(text: &str, first: usize, last: usize) -> bool {
    let (before, behind) = (char_before(text, first), next_char(text, last));
    word_character(before)
        || before.is_some_and(|letter| ".-/=+".contains(letter))
        || word_character(behind)
        || behind.is_some_and(|letter| "-/".contains(letter))
        || behind == Some('.')
            && next_char(text, last + 1).is_some_and(|letter| letter.is_ascii_digit())
}

// Base64, hex and long random words

/// Bytes as text if they are text: nearly all of them printable. UTF-16 loses its zeros first.
fn readable(data: Vec<u8>) -> Option<String> {
    let data: Vec<u8> = data.into_iter().filter(|byte| *byte != 0).collect();
    let good = data
        .iter()
        .filter(|byte| matches!(byte, 9 | 10 | 13 | 32..=126))
        .count();
    (data.len() >= 6 && good * 20 >= data.len() * 19).then(|| {
        data.iter()
            .map(|byte| {
                if byte.is_ascii() {
                    char::from(*byte)
                } else {
                    '\u{fffd}'
                }
            })
            .collect()
    })
}

fn decoded(word: &str) -> Option<String> {
    let word = word.trim_end_matches('=');
    if word.len().is_multiple_of(2) && p("HEX").is_whole(word) {
        let bytes = (0..word.len())
            .step_by(2)
            .filter_map(|at| u8::from_str_radix(&word[at..at + 2], 16).ok());
        let text = readable(bytes.collect());
        if text.is_some() {
            return text;
        }
    }
    if word.len() % 4 == 1 {
        return None;
    }
    let (mut data, mut bits, mut count) = (Vec::with_capacity(word.len() * 3 / 4), 0u32, 0);
    for byte in word.bytes() {
        let value = match byte {
            b'A'..=b'Z' => byte - b'A',
            b'a'..=b'z' => byte - b'a' + 26,
            b'0'..=b'9' => byte - b'0' + 52,
            b'+' | b'-' => 62,
            _ => 63,
        };
        bits = bits << 6 | u32::from(value);
        count += 6;
        if count >= 8 {
            count -= 8;
            data.push((bits >> count) as u8);
            bits &= (1 << count) - 1;
        }
    }
    readable(data)
}

fn coded(note: &Note, spans: &mut Spans, depth: usize) {
    let text = note.text;
    if !has_run(text, 16, |byte| {
        byte.is_ascii_alphanumeric() || b"+/_-".contains(&byte)
    }) {
        return;
    }
    let mut known = spans.clone();
    known.sort_unstable();
    let (mut public, mut closed) = (Vec::new(), Vec::new());
    if text.contains(concat!("-", "BEGIN")) {
        for found in OPEN_BLOCK.all(text, 0, text.len()) {
            if found.text(text, 1) == "END" {
                closed.push(found.end())
            } else {
                public.push(found.start())
            }
        }
    }
    let (mut at, mut before): (usize, Option<usize>) = (0, None);
    for Range {
        start: first,
        end: last,
    } in p("RUN").ranges(text)
    {
        let word = &text[first..last];
        while at < known.len() && known[at].1 <= first {
            at += 1;
        }
        if known
            .get(at)
            .is_some_and(|span| span.0 <= first && span.1 >= last)
        {
            continue;
        }
        if let Some(opened) = public.iter().rposition(|start| *start <= first)
            && !closed
                .iter()
                .any(|end| public[opened] < *end && *end <= first)
        {
            continue;
        }
        let one_case = !both_cases(word);
        let said = if one_case && !p("HEX").is_whole(word) {
            None
        } else {
            decoded(word)
        };
        let hide = match said {
            Some(said) => {
                let said = said.trim_matches([' ', '\t', '\n', '\r']);
                follows(text, before, first, last)
                    || !secrets(said, depth + 1).is_empty()
                    || p("PAIR_ONLY").is_whole(said)
                        && striking(said.split(':').nth(1).unwrap_or(""))
            }
            None => {
                random_alone(text, first, last, word)
                    || follows(text, before, first, last) && mixed(word)
            }
        };
        if hide {
            spans.push((first, last));
            before = Some(last);
            if last - first >= 60
                && let Some(tail) = p("SHORT_END").at(text, last, text.len())
            {
                push(spans, tail.range(1)); // the last line of a long base64 text is shorter than the others
            }
        }
    }
}

/// Whether a word stands alone on the line below the last one that was hidden.
fn follows(text: &str, before: Option<usize>, first: usize, last: usize) -> bool {
    before.is_some_and(|before| text[before..first].trim_matches([' ', '\t', '>']) == "\n")
        && blank(&text[last..line_end(text, last)])
}

fn random_alone(text: &str, first: usize, last: usize, word: &str) -> bool {
    let word = word.trim_end_matches('=');
    if word.len() < 24
        || ["AAAA", "sha1-", "sha256-", "sha384-", "sha512-"]
            .iter()
            .any(|start| word.starts_with(start))
        || p("OBJECT_ID").is_whole(word)
        || p("PATH_START").at(word, 0, word.len()).is_some()
        || !(both_cases(word) && mixed(word))
        || !random_word(word, 2.9)
        || wordy(word)
    {
        return false;
    }
    let mut pieces: &[&str] = &word.split(['/', '_', '-']).collect::<Vec<_>>();
    while pieces.len() > 1 && p("WORDY").is_whole(pieces[0]) {
        pieces = &pieces[1..];
    }
    let name = |piece: &&str| {
        let small = piece
            .strip_prefix(|letter: char| letter.is_ascii_uppercase())
            .unwrap_or(piece);
        small.len() >= 5 && small.bytes().all(|byte| byte.is_ascii_lowercase())
    };
    if !both_cases(&pieces.concat())
        || pieces.iter().all(|piece| piece.len() < 8)
        || pieces.iter().any(name)
    {
        return false; // KILN_FUSE_9f86d081884c7d65
    }
    let start = &text[word_start(text, first, 2000, " \t\n\"'`(<>|")..first];
    let next = next_char(text, last);
    if any_in(start, &["://", "www.", "@", "data:"])
        || start.ends_with(['.', '/', '\\'])
        || next == Some('@')
        || next.is_some_and(|letter| "./\\".contains(letter))
            && next_char(text, last + 1).is_some_and(char::is_alphabetic)
    {
        return false;
    }
    let before = &text[back(text, first, 40)..first];
    !p("EXPLAINED").is_in(&lowered(before)) && !p("NAMED_ID").is_in(before)
}

// All of it together

/// The text as a reader sees it, and where its parts stood: without characters that nobody sees, and without the
/// backslash that Markdown and JSON put before a sign.
fn view_of(text: &str) -> (String, Vec<(usize, usize)>) {
    let (mut out, mut parts) = (String::with_capacity(text.len()), Vec::new());
    let mut add = |piece: &str, place: usize| {
        if !piece.is_empty() {
            parts.push((out.len(), place));
            out.push_str(piece);
        }
    };
    let mut at = 0;
    while let Some(place) = text[at..].find(is_odd).map(|size| at + size) {
        add(&text[at..place], place - (place - at));
        let letter = next_char(text, place).unwrap_or('\\');
        at = place + letter.len_utf8();
        if INVISIBLE.contains(&letter) {
            continue;
        }
        if let Some(plain) = folded(letter) {
            add(plain, place);
            continue;
        }
        if SPACES.contains(&letter) || is_picture(letter) {
            add(" ", place);
            continue;
        }
        let following = next_char(text, at);
        let later = next_char(text, at + following.map_or(0, char::len_utf8));
        match following {
            Some('\\') => {
                add("\\\\", place);
                at = place + 2;
            }
            Some('n' | 'r' | 't')
                if later.is_some_and(|later| {
                    later.is_alphabetic() || "\"'*#>-\\ |`:[(+=~_".contains(later)
                }) =>
            {
                // A line end, so that a table in a JSON string is still one.
                add(if following == Some('n') { "\n " } else { "  " }, place);
                at = place + 2;
            }
            Some(sign) if ESCAPED.contains(sign) => {
                // The sign itself is taken as it is, even another odd one.
                add(&text[at..at + sign.len_utf8()], at);
                at += sign.len_utf8();
            }
            _ => add("\\", place),
        }
    }
    add(&text[at..], at);
    (out, parts)
}

/// Whether a text of plain words holds one that some rule asks for, and a number where the rule needs one. The words come
/// from the lists that the rules use themselves, so a new one in the rules file opens the door by itself.
fn opened(lower: &str) -> bool {
    if DOORS.are_in(lower) || lower.contains("p:") && lower.contains("u:") {
        return true;
    }
    let digit = |byte: u8| byte.is_ascii_digit();
    if !has_run(lower, 3, digit) && (digits_in(lower) < 3 || !p("TRIPLE").is_in(lower)) {
        return false;
    }
    NUMBER_DOORS.are_in(lower)
        || has_run(lower, 4, digit) && noun_in(lower) && p("LOCK_NOUN").is_in(lower)
}

/// Whether a text is words of up to 15 letters and small numbers with ordinary punctuation, and no line between others is
/// one word: then only the rules that go by words can find something in it. The same as prose() in redact.py.
fn is_prose(text: &str) -> bool {
    let mut rest = text.trim_start_matches(['#', '*', ' ', '\n']);
    while !rest.is_empty() {
        let bytes = rest.as_bytes();
        let digits = bytes[0].is_ascii_digit();
        let capital = usize::from(bytes[0].is_ascii_uppercase());
        let run =
            |from: usize, kind: fn(&&u8) -> bool| bytes[from..].iter().take_while(kind).count();
        let small = run(capital, |byte| byte.is_ascii_lowercase());
        let size = if digits {
            run(0, |byte| byte.is_ascii_digit())
        } else if small > 0 {
            capital + small
        } else {
            run(0, |byte| byte.is_ascii_uppercase())
        };
        if size == 0 || if small > 0 { small > 14 } else { size > 5 } {
            return false;
        }
        rest = &rest[size..];
        rest = rest
            .strip_prefix([',', '.', ';', ':', '!', '?'])
            .unwrap_or(rest);
        let spaces = rest.trim_start_matches([' ', '\n']);
        if spaces.len() == rest.len() && !rest.is_empty()
            || digits
                && rest.starts_with(' ')
                && (rest.trim_start_matches(' ')).starts_with(|next: char| next.is_ascii_digit())
        {
            return false;
        }
        rest = spaces.trim_start_matches(['#', '*', ' ', '\n']);
    }
    // Over a line of one word a token could go on that line ends broke more than once.
    let one_word = |line: &str| {
        let word = line.trim_matches(' ');
        !word.is_empty() && !word.contains([' ', '#', '*'])
    };
    let lines = text.bytes().filter(|byte| *byte == b'\n').count();
    !(text.split('\n').skip(1))
        .take(lines.saturating_sub(1))
        .any(one_word)
}

/// Where the text holds secrets, in order. No two of them overlap.
fn secrets(text: &str, depth: usize) -> Spans {
    if is_prose(text) {
        return if opened(&text.to_ascii_lowercase()) {
            found_in(text, depth, true)
        } else {
            Vec::new()
        };
    }
    if !text.contains(is_odd) {
        return found_in(text, depth, false);
    }
    let (view, parts) = view_of(text);
    // The place in the text of a place in the view, and behind the character that stands there.
    let place = |at: usize, behind: bool| {
        let (begin, start) = parts[parts.partition_point(|part| part.0 <= at).saturating_sub(1)];
        let place = start + at - begin;
        if behind {
            place + next_char(text, place).map_or(0, char::len_utf8)
        } else {
            place
        }
    };
    let mut out: Spans = Vec::new();
    for (first, last) in found_in(&view, depth, false) {
        let (mut start, end) = if last > first {
            let before = last - char_before(&view, last).map_or(0, char::len_utf8);
            (place(first, false), place(before, true))
        } else if parts.is_empty() {
            (0, 0)
        } else {
            (place(first, false), place(first, false))
        };
        if let Some(span) = out.last() {
            start = start.max(span.1);
        }
        if start <= end {
            out.push((start, end));
        }
    }
    out
}

/// prose: the text is of the kind in which only the rules that go by words can find something.
fn found_in(text: &str, depth: usize, prose: bool) -> Spans {
    let mut spans = Vec::new();
    let mut shown = Cow::Borrowed(text);
    if !prose && any_in(text, &["PRIVATE", "SECRET", "Private-Lines"]) {
        let lines = Lines::new(text);
        let all: Vec<&str> = text.split('\n').collect();
        for (first, last) in blocks(&all) {
            spans.extend((first..=last).map(|index| lines.span(index)));
        }
        if !spans.is_empty() {
            // Nothing else is looked for in a key block.
            let (mut out, mut at) = (String::with_capacity(text.len()), 0);
            for (first, last) in &spans {
                out.push_str(&text[at..*first]);
                out.extend(std::iter::repeat_n('\u{1}', last - first));
                at = *last;
            }
            out.push_str(&text[at..]);
            shown = Cow::Owned(out);
        }
    }
    let text: &str = &shown;
    let whole = spans.len();
    if !prose {
        tokens(text, &mut spans);
    }
    let mut note = Note::new(text, &names_in(text));
    [note.numbered, note.mingled] = lines_with(text);
    if !note.labels.is_empty() {
        named(&note, &mut spans);
        placed(&note, &mut spans);
        pairs(&note, &mut spans);
    }
    commands(&note, &mut spans);
    openings(&note, &mut spans);
    logins(&note, &mut spans);
    if !prose {
        lone(&note, &mut spans);
        if depth < 3 {
            coded(&note, &mut spans, depth);
        }
        cards(&note, &mut spans);
    }
    repeated(text, &mut spans, whole);
    merged(text, spans)
}

/// Every other place where the text repeats one of these secrets.
fn repeated(text: &str, spans: &mut Spans, skip: usize) {
    let values: HashSet<&str> = spans[skip..]
        .iter()
        .map(|(first, last)| &text[*first..*last])
        .collect();
    for value in values {
        if size(value) >= 7 && (mixed(value) || signed(value)) {
            spans.extend(
                text.match_indices(value)
                    .map(|(at, _)| (at, at + value.len())),
            );
        }
    }
}

/// The spans in order, those that overlap as one, and each within one line.
fn merged(text: &str, mut spans: Spans) -> Spans {
    spans.sort_unstable();
    spans.dedup();
    let mut out: Spans = Vec::new();
    for (mut first, last) in spans {
        if first == last && out.last().is_none_or(|span| first >= span.1) {
            out.push((first, last)); // a blank line in a key block
        }
        while first < last {
            let stop = text[first..last].find('\n').map_or(last, |at| first + at);
            if stop > first {
                match out.last_mut() {
                    Some(span) if first < span.1 => span.1 = span.1.max(stop),
                    _ => out.push((first, stop)),
                }
            }
            first = stop + 1;
            if first < last {
                first = last - unindented(&text[first..last]).len();
            }
        }
    }
    out
}

/// The text with secrets replaced, borrowed when nothing changed. A final newline ends the last line, as it does for
/// the indexers, instead of adding an empty one.
pub fn redact_text(text: &str) -> Cow<'_, str> {
    let body = text.strip_suffix('\n').unwrap_or(text);
    let spans = secrets(body, 0);
    if spans.is_empty() {
        return Cow::Borrowed(text);
    }
    let (mut out, mut at) = (String::with_capacity(text.len()), 0);
    for (first, last) in spans {
        out.push_str(&text[at..first]);
        out.push_str(REDACTED);
        at = last;
    }
    out.push_str(&text[at..]);
    Cow::Owned(out)
}

/// Whether a path is words and numbers in which no rule can find anything, as nearly every path: indexing asks for each of
/// them. The same as plain() in redact.py, without building a pattern.
fn is_plain_path(path: &str) -> bool {
    let word = |part: &str| {
        let bytes = part.as_bytes();
        let small = &bytes[usize::from(bytes[0].is_ascii_uppercase())..];
        !small.is_empty() && small.iter().all(u8::is_ascii_lowercase)
            || bytes.len() <= 15 && bytes.iter().all(u8::is_ascii_uppercase)
            || bytes.len() <= 8 && bytes.iter().all(u8::is_ascii_digit)
    };
    let sign = ['-', '_', '/', '.', ' '];
    if path.starts_with(sign) || path.ends_with(sign) || path.contains(" / ") {
        return false;
    }
    let option = |at: usize| {
        next_char(path, at + 2).is_some_and(|next| next == '-' || next.is_ascii_alphabetic())
    };
    if path.match_indices(" -").any(|(at, _)| option(at)) {
        return false;
    }
    let (mut parts, mut sizes, mut digits) = (0, [0; 3], 0);
    for part in path.split(sign).filter(|part| !part.is_empty()) {
        if !word(part) {
            return false;
        }
        parts += 1;
        // The numbers of the American social security: 3, 2 and 4 digits.
        sizes = [
            sizes[1],
            sizes[2],
            if all_digits(part) { part.len() } else { 0 },
        ];
        digits = if sizes[2] > 0 { digits + sizes[2] } else { 0 };
        if digits > 12 {
            return false; // enough for a card number
        }
        if sizes[0] >= 3 && sizes[1] == 2 && sizes[2] >= 4 {
            return false;
        }
    }
    if !(1..=41).contains(&parts) {
        return false;
    }
    let lower = path.to_ascii_lowercase();
    let run = |byte: u8| byte.is_ascii_alphanumeric() || b"+/_-".contains(&byte);
    if opened(&lower) || lower != path && has_run(path, 16, run) || holds_token(path) {
        return false;
    }
    if !path.bytes().any(|byte| byte.is_ascii_digit()) {
        return true;
    }
    let account = |name: &&str| {
        lower.match_indices(*name).any(|(at, _)| {
            let before = char_before(&lower, at);
            let after = next_char(&lower, at + name.len());
            !(word_character(before) || before.is_some_and(|letter| "./@-".contains(letter)))
                && after.is_some_and(|letter| " \t/:,|".contains(letter))
        })
    };
    !MINGLED_DOORS.are_in(&lower) && !ALL.words["ACCOUNTS"].iter().any(account)
}

fn holds_token(path: &str) -> bool {
    let mut spans = Vec::new();
    tokens(path, &mut spans);
    !spans.is_empty()
}

/// The path as results show it. A key in it is replaced, with six digits of the path's hash, so that
/// two such files keep different cites and the Python CLI's read_note and recall find them again.
pub fn redact_path(path: &str) -> Cow<'_, str> {
    if is_plain_path(path) {
        return Cow::Borrowed(path);
    }
    let lower = path.to_lowercase();
    let ending = [".md", ".markdown"]
        .iter()
        .find(|ending| lower.ends_with(**ending))
        .map_or(0, |ending| ending.len());
    let (stem, ending) = path.split_at(path.len() - ending);
    match redact_text(stem) {
        Cow::Borrowed(_) => Cow::Borrowed(path),
        Cow::Owned(masked) => {
            let digest = format!("{:x}", Sha256::digest(path));
            Cow::Owned(masked.replace(REDACTED, &format!("[redacted-{}]", &digest[..6])) + ending)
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

    /// Each line with secrets replaced, and how many replacements it has.
    fn redact_lines<'a>(lines: impl IntoIterator<Item = &'a str>) -> Vec<(String, usize)> {
        let text = lines.into_iter().collect::<Vec<_>>().join("\n");
        let clean = redact_text(&text).into_owned();
        clean
            .split('\n')
            .map(|line| (line.to_string(), line.matches(REDACTED).count()))
            .collect()
    }

    #[test]
    fn every_word_that_a_rule_asks_for_opens_the_door() {
        let names = ALL.names.iter().map(|(name, _)| name);
        let asked = (ALL.commands.iter().filter(|command| command.lines != '%'))
            .flat_map(|command| &command.words)
            .filter(|word| size(word) > 1 && *word != "-p ");
        for word in names.chain(asked) {
            assert!(opened(&format!("kiln {word} 4821")), "{word}");
        }
        assert!(!opened("the kiln was warm in 2026"));
        assert_eq!(
            redact_text("kiln! entsperren 1204"),
            "kiln! entsperren [redacted]"
        );
        assert_eq!(
            redact_path("entsperren 1204.md")
                .matches("[redacted-")
                .count(),
            1
        );
    }

    #[test]
    fn the_shortest_keys_are_hidden() {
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
            let key = format!(
                "{prefix}{}",
                "A1".repeat(length).chars().take(length).collect::<String>()
            );
            assert_eq!(
                redact_text(&format!("a {key} b")),
                "a [redacted] b",
                "{prefix}"
            );
        }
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
                .map(|(line, _)| line)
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
        assert_eq!(redact_text("a secret key"), "a secret key");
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
