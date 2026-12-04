//! Pinned Unicode 14.0.0 query classification shared with Python.

use std::{collections::HashMap, sync::LazyLock};

use unicode_normalization::UnicodeNormalization;

const DATA: &str = include_str!("../../src/brain_cli/query_unicode.txt");

struct Ranges(Vec<(u32, u32)>);

impl Ranges {
    fn parse(spec: &str) -> Self {
        Self(
            spec.split(',')
                .map(|pair| {
                    let (start, end) = pair.split_once('-').expect("Unicode range");
                    (hex(start), hex(end))
                })
                .collect(),
        )
    }

    fn contains(&self, ch: char) -> bool {
        let point = u32::from(ch);
        let index = self.0.partition_point(|&(_, end)| end < point);
        self.0.get(index).is_some_and(|&(start, _)| start <= point)
    }
}

fn hex(value: &str) -> u32 {
    u32::from_str_radix(value, 16).expect("Unicode code point")
}

fn character(value: &str) -> char {
    char::from_u32(hex(value)).expect("Unicode scalar")
}

fn table(name: &str) -> &'static str {
    DATA.lines()
        .filter_map(|line| line.split_once('='))
        .find_map(|(key, value)| (key == name).then_some(value))
        .expect("Unicode table")
}

static ASSIGNED: LazyLock<Ranges> = LazyLock::new(|| Ranges::parse(table("assigned")));
static WORD: LazyLock<Ranges> = LazyLock::new(|| Ranges::parse(table("word")));
static CASED: LazyLock<Ranges> = LazyLock::new(|| Ranges::parse(table("cased")));
static IGNORABLE: LazyLock<Ranges> = LazyLock::new(|| Ranges::parse(table("ignorable")));
static LOWER: LazyLock<HashMap<char, String>> = LazyLock::new(|| {
    table("lower")
        .split(',')
        .map(|entry| {
            let (source, target) = entry.split_once(':').expect("Unicode lowercase mapping");
            (
                character(source),
                target.split('+').map(character).collect(),
            )
        })
        .collect()
});

pub fn normalize(query: &str) -> String {
    // NFC is stable for assigned characters. Later additions separate spans
    // so a newer normalization library cannot change how we interpret them.
    let mut normalized = String::with_capacity(query.len());
    for span in query.split(|ch| !ASSIGNED.contains(ch)) {
        normalized.extend(span.nfc());
        normalized.push(' ');
    }
    normalized
}

pub fn is_word(ch: char) -> bool {
    WORD.contains(ch)
}

pub fn lowercase(word: &str) -> String {
    let mut lower = String::with_capacity(word.len());
    for (index, ch) in word.char_indices() {
        if ch == 'Σ'
            && neighbor_is_cased(word[..index].chars().rev())
            && !neighbor_is_cased(word[index + ch.len_utf8()..].chars())
        {
            lower.push('ς');
        } else if let Some(mapping) = LOWER.get(&ch) {
            lower.push_str(mapping);
        } else {
            lower.push(ch);
        }
    }
    lower
}

fn neighbor_is_cased(mut chars: impl Iterator<Item = char>) -> bool {
    chars
        .find(|&ch| !IGNORABLE.contains(ch))
        .is_some_and(|ch| CASED.contains(ch))
}
