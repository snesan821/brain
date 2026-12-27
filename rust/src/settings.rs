//! Resolve settings once for every command, the same way as the Python CLI.
//!
//! Each setting comes from the first source that sets it, highest first: a command-line flag,
//! a BRAIN_* environment variable, the project config (--config, BRAIN_CONFIG, or ./brain.toml
//! or ./.brain.toml), the user config (${XDG_CONFIG_HOME:-~/.config}/brain/brain.toml), and
//! the built-in default.

use std::{
    borrow::Cow,
    env,
    ffi::OsString,
    fmt, fs, io,
    path::{Component, Path, PathBuf},
    sync::{LazyLock, OnceLock},
};

use anyhow::{Context, Result, bail};
use clap::builder::{OsStringValueParser, TypedValueParser};
use regex::Regex;
use serde::Serialize;
use serde_json::{Map, Value, json};
use sha2::{Digest, Sha256};
use unicode_normalization::UnicodeNormalization;

#[derive(clap::Args)]
pub struct Paths {
    /// Read settings from a TOML file
    #[arg(long, value_name = "FILE", global = true)]
    config: Option<PathBuf>,
    /// Index or search this Markdown directory
    #[arg(long, value_name = "DIR", global = true)]
    corpus: Option<PathBuf>,
    /// Use this SQLite index
    #[arg(long, value_name = "FILE", global = true, value_parser = OsStringValueParser::new().map(PathBuf::from))]
    db: Option<PathBuf>,
}

impl Paths {
    pub fn provided(&self) -> bool {
        self.config.is_some() || self.corpus.is_some() || self.db.is_some()
    }
}

/// An unknown setting or an invalid setting value. The CLI exits with status 2.
#[derive(Debug)]
pub struct ConfigError(pub String);

impl fmt::Display for ConfigError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(&self.0)
    }
}

impl std::error::Error for ConfigError {}

fn config_error(message: String) -> anyhow::Error {
    ConfigError(message).into()
}

pub const TOOLS: [&str; 9] = [
    "recall",
    "search",
    "ask",
    "why",
    "recent",
    "read_note",
    "remember",
    "sync",
    "stats",
];
const DEFAULT_TOOLS: [&str; 3] = ["recall", "remember", "sync"];
const IMPORT_KINDS: [&str; 7] = [
    "files",
    "claude",
    "claude-memory",
    "agents",
    "codex-memory",
    "obsidian",
    "chatgpt",
];
const IMPORT_KEYS: [&str; 6] = ["kind", "from", "to", "include", "exclude", "redact"];
const DEFAULT_MARKERS: [&str; 6] = [
    "decision",
    "decisions",
    "decided",
    "we decided",
    "we chose",
    "we agreed",
];
const DEFAULT_DATE_KEYS: [&str; 3] = ["date", "created", "modified"];
const WEIGHT_NAMES: [&str; 3] = ["body", "heading", "path"];
pub const DEFAULT_WEIGHTS: [f64; 3] = [1.0, 0.6, 0.3];
const TABLES: [&str; 4] = ["brain", "search", "parse", "mcp"];
pub const SETTINGS_CHANGED: &str = "settings changed; run brain index --rebuild";

#[derive(Clone, Copy, PartialEq)]
enum Kind {
    Path,
    Folder,
    Bool,
    Int(i64, i64),
    Weights,
    Strings(usize, usize),
    DateKeys,
    Tools,
}

struct Key {
    table: &'static str,
    name: &'static str,
    kind: Kind,
    env: &'static str,
}

impl Key {
    fn id(&self) -> String {
        format!("{}.{}", self.table, self.name)
    }

    fn default(&self) -> Value {
        match self.name {
            "inbox" => json!("inbox"),
            "read_only" | "hybrid" => json!(false),
            "index_on_start" => json!(true),
            "limit" => json!(10),
            "weights" => weights_value(DEFAULT_WEIGHTS),
            "exclude" => json!([]),
            "decision_markers" => json!(DEFAULT_MARKERS),
            "max_lines" => json!(15),
            "max_chars" => json!(1600),
            "frontmatter_date_keys" => json!(DEFAULT_DATE_KEYS),
            "tools" => json!(DEFAULT_TOOLS),
            _ => Value::Null,
        }
    }
}

const fn key(table: &'static str, name: &'static str, kind: Kind, env: &'static str) -> Key {
    Key {
        table,
        name,
        kind,
        env,
    }
}

static KEYS: [Key; 14] = [
    key("brain", "corpus", Kind::Path, "BRAIN_CORPUS"),
    key("brain", "database", Kind::Path, "BRAIN_DB"),
    key("brain", "inbox", Kind::Folder, "BRAIN_INBOX"),
    key("brain", "read_only", Kind::Bool, "BRAIN_READ_ONLY"),
    key("search", "limit", Kind::Int(1, 1000), "BRAIN_SEARCH_LIMIT"),
    key("search", "hybrid", Kind::Bool, "BRAIN_SEARCH_HYBRID"),
    key("search", "weights", Kind::Weights, "BRAIN_SEARCH_WEIGHTS"),
    key(
        "parse",
        "exclude",
        Kind::Strings(100, 256),
        "BRAIN_PARSE_EXCLUDE",
    ),
    key(
        "parse",
        "decision_markers",
        Kind::Strings(100, 64),
        "BRAIN_PARSE_DECISION_MARKERS",
    ),
    key(
        "parse",
        "max_lines",
        Kind::Int(1, 1000),
        "BRAIN_PARSE_MAX_LINES",
    ),
    key(
        "parse",
        "max_chars",
        Kind::Int(1, 100_000),
        "BRAIN_PARSE_MAX_CHARS",
    ),
    key(
        "parse",
        "frontmatter_date_keys",
        Kind::DateKeys,
        "BRAIN_PARSE_FRONTMATTER_DATE_KEYS",
    ),
    key("mcp", "tools", Kind::Tools, "BRAIN_MCP_TOOLS"),
    key(
        "mcp",
        "index_on_start",
        Kind::Bool,
        "BRAIN_MCP_INDEX_ON_START",
    ),
];

fn reason(kind: Kind) -> String {
    match kind {
        Kind::Path => "must be a non-empty string".into(),
        Kind::Folder => {
            "must be a relative folder inside the notes folder, with no empty, ., .. or ~ parts, no spaces at either end of a part, and no control characters".into()
        }
        Kind::Bool => "must be true or false".into(),
        Kind::Weights => "must be a table of body, heading and path weights from 0 to 1000".into(),
        Kind::DateKeys => {
            "must be a list of at most 20 keys made of letters, digits, _ . or -".into()
        }
        Kind::Tools => format!("must be a list of tool names from: {}", TOOLS.join(", ")),
        Kind::Int(low, high) => format!("must be an integer from {low} to {high}"),
        Kind::Strings(items, characters) => {
            format!("must be a list of at most {items} strings of 1 to {characters} characters")
        }
    }
}

pub fn whitespace(character: char) -> bool {
    character.is_whitespace() || matches!(character, '\u{1c}'..='\u{1f}')
}

static DECIMAL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\p{Nd}").unwrap());
static DATE_KEY: LazyLock<Regex> =
    LazyLock::new(|| Regex::new(r"\A[A-Za-z0-9_.-]{1,64}\z").unwrap());
static WHOLE_NUMBER: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\A[0-9]{1,9}\z").unwrap());
static WORD: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\A[\p{L}\p{N}_]\z").unwrap());

pub fn is_decimal(character: char) -> bool {
    character.is_ascii_digit()
        || (!character.is_ascii() && DECIMAL.is_match(character.encode_utf8(&mut [0; 4])))
}

pub fn decimal_value(character: char) -> Option<u64> {
    if character.is_ascii() {
        return character.to_digit(10).map(u64::from);
    }
    if !is_decimal(character) {
        return None;
    }
    // Unicode decimal digits are assigned in consecutive sets of ten.
    let code = character as u32;
    let start = (0..code)
        .rev()
        .find(|&previous| !char::from_u32(previous).is_some_and(is_decimal))?
        + 1;
    Some(u64::from((code - start) % 10))
}

fn blank(value: &str) -> bool {
    value.trim_matches(whitespace).is_empty()
}

fn valid_part(part: &str) -> bool {
    !matches!(part, "" | "." | "..")
        && !part.starts_with('~')
        && !part.starts_with([' ', '\t'])
        && !part.ends_with([' ', '\t'])
}

fn valid_folder(value: &str) -> bool {
    let length = value.chars().count();
    (1..=255).contains(&length)
        && !value.contains('\\')
        && !value
            .chars()
            .any(|character| character < ' ' || character == '\u{7f}')
        && value.split('/').all(valid_part)
}

fn weights_value(weights: [f64; 3]) -> Value {
    let mut map = Map::new();
    for (name, weight) in WEIGHT_NAMES.iter().zip(weights) {
        map.insert((*name).into(), json!(weight));
    }
    Value::Object(map)
}

enum Problem {
    Invalid,
    Unknown(String),
}

/// Return the normalized value, or the problem with it.
fn check(key_id: &str, kind: Kind, value: &toml::Value) -> Result<Value, Problem> {
    let strings = |limit: usize, valid: &dyn Fn(&str) -> bool| -> Option<Vec<String>> {
        let items = value.as_array()?;
        if items.len() > limit {
            return None;
        }
        items
            .iter()
            .map(|item| item.as_str().filter(|text| valid(text)).map(String::from))
            .collect()
    };
    let checked = match kind {
        Kind::Path => value
            .as_str()
            .filter(|text| !blank(text))
            .map(|text| json!(text)),
        Kind::Folder => value
            .as_str()
            .filter(|text| valid_folder(text))
            .map(|text| json!(text)),
        Kind::Bool => value.as_bool().map(Value::Bool),
        Kind::Int(low, high) => value
            .as_integer()
            .filter(|number| (low..=high).contains(number))
            .map(|number| json!(number)),
        Kind::Weights => match value.as_table() {
            None => None,
            Some(table) => {
                if let Some(name) = table
                    .keys()
                    .find(|name| !WEIGHT_NAMES.contains(&name.as_str()))
                {
                    return Err(Problem::Unknown(format!("{key_id}.{name}")));
                }
                let mut weights = DEFAULT_WEIGHTS;
                for (slot, name) in weights.iter_mut().zip(WEIGHT_NAMES) {
                    if let Some(number) = table.get(name) {
                        let number = match number {
                            toml::Value::Integer(number) => *number as f64,
                            toml::Value::Float(number) => *number,
                            _ => return Err(Problem::Invalid),
                        };
                        if !(number.is_finite() && (0.0..=1000.0).contains(&number)) {
                            return Err(Problem::Invalid);
                        }
                        *slot = number;
                    }
                }
                Some(weights_value(weights))
            }
        },
        Kind::Strings(items, characters) => strings(items, &|text| {
            (1..=characters).contains(&text.chars().count()) && !blank(text)
        })
        .map(|items| json!(items)),
        Kind::DateKeys => strings(20, &|text| DATE_KEY.is_match(text)).map(|items| json!(items)),
        Kind::Tools => strings(usize::MAX, &|text| TOOLS.contains(&text)).map(|items| {
            json!(
                TOOLS
                    .iter()
                    .filter(|tool| items.iter().any(|item| item == *tool))
                    .collect::<Vec<_>>()
            )
        }),
    };
    checked.ok_or(Problem::Invalid)
}

fn checked(key_id: &str, kind: Kind, value: &toml::Value, place: &Path) -> Result<Value> {
    check(key_id, kind, value).map_err(|problem| match problem {
        Problem::Unknown(name) => {
            config_error(format!("unknown setting '{name}' in {}", place.display()))
        }
        Problem::Invalid => config_error(format!(
            "invalid setting '{key_id}' in {}: {}",
            place.display(),
            reason(kind)
        )),
    })
}

fn load_toml(path: &Path) -> Result<toml::Table> {
    let bytes =
        fs::read(path).with_context(|| format!("could not read config {}", path.display()))?;
    std::str::from_utf8(&bytes)
        .ok()
        .and_then(|text| text.parse::<toml::Table>().ok())
        .with_context(|| format!("invalid TOML in {}", path.display()))
}

fn check_imports(entries: &toml::Value, place: &Path) -> Result<Vec<Value>> {
    let Some(entries) = entries
        .as_array()
        .filter(|items| items.len() <= 100 && items.iter().all(toml::Value::is_table))
    else {
        bail!(config_error(format!(
            "invalid setting 'import' in {}: must be an array of at most 100 tables",
            place.display()
        )));
    };
    let mut imports = Vec::new();
    for entry in entries.iter().filter_map(toml::Value::as_table) {
        if let Some(name) = entry
            .keys()
            .find(|name| !IMPORT_KEYS.contains(&name.as_str()))
        {
            bail!(config_error(format!(
                "unknown setting 'import.{name}' in {}",
                place.display()
            )));
        }
        for name in ["kind", "from"] {
            if !entry.contains_key(name) {
                bail!(config_error(format!(
                    "invalid setting 'import.{name}' in {}: is required",
                    place.display()
                )));
            }
        }
        let kind = entry["kind"]
            .as_str()
            .filter(|kind| IMPORT_KINDS.contains(kind));
        let Some(kind) = kind else {
            bail!(config_error(format!(
                "invalid setting 'import.kind' in {}: must be one of: {}",
                place.display(),
                IMPORT_KINDS.join(", ")
            )));
        };
        let empty = toml::Value::Array(Vec::new());
        let list = |name: &str| {
            checked(
                &format!("import.{name}"),
                Kind::Strings(100, 256),
                entry.get(name).unwrap_or(&empty),
                place,
            )
        };
        let from = checked("import.from", Kind::Path, &entry["from"], place)?;
        let to = match entry.get("to") {
            Some(to) => checked("import.to", Kind::Folder, to, place)?,
            None => Value::Null,
        };
        let include = list("include")?;
        let exclude = list("exclude")?;
        let redact = match entry.get("redact") {
            Some(redact) => checked("import.redact", Kind::Bool, redact, place)?,
            None => json!(true),
        };
        imports.push(json!({
            "kind": kind, "from": from, "to": to, "include": include,
            "exclude": exclude, "redact": redact,
        }));
    }
    Ok(imports)
}

struct Layer {
    source: &'static str,
    path: PathBuf,
    values: Map<String, Value>,
    imports: Option<Vec<Value>>,
}

fn read_layer(source: &'static str, path: PathBuf) -> Result<Layer> {
    let data = load_toml(&path)?;
    if let Some(name) = data
        .keys()
        .find(|name| !TABLES.contains(&name.as_str()) && name.as_str() != "import")
    {
        bail!(config_error(format!(
            "unknown setting '{name}' in {}",
            path.display()
        )));
    }
    let mut values = Map::new();
    for table in TABLES {
        let Some(entries) = data.get(table) else {
            continue;
        };
        let Some(entries) = entries.as_table() else {
            bail!(config_error(format!(
                "invalid setting '{table}' in {}: must be a table",
                path.display()
            )));
        };
        if let Some(name) = entries.keys().find(|name| {
            !KEYS
                .iter()
                .any(|key| key.table == table && key.name == name.as_str())
        }) {
            bail!(config_error(format!(
                "unknown setting '{table}.{name}' in {}",
                path.display()
            )));
        }
        for key in KEYS.iter().filter(|key| key.table == table) {
            if let Some(value) = entries.get(key.name) {
                values.insert(key.id(), checked(&key.id(), key.kind, value, &path)?);
            }
        }
    }
    let imports = data
        .get("import")
        .map(|entries| check_imports(entries, &path))
        .transpose()?;
    Ok(Layer {
        source,
        path,
        values,
        imports,
    })
}

/// The notes folder a config file sets under [brain], resolved beside the file.
pub fn configured_corpus(path: &Path) -> Result<Option<PathBuf>> {
    let layer = read_layer("user", path.to_owned())?;
    layer
        .values
        .get("brain.corpus")
        .and_then(Value::as_str)
        .map(|corpus| resolve(&path.parent().unwrap().join(expand(Path::new(corpus))?)))
        .transpose()
}

/// Parse a BRAIN_* variable. Strings are taken as written; lists and tables are TOML values.
fn environment_value(key: &Key, raw: &str) -> Result<Value> {
    let invalid = || config_error(format!("invalid {}: {}", key.env, reason(key.kind)));
    let parsed = match key.kind {
        Kind::Path | Kind::Folder => toml::Value::String(raw.into()),
        Kind::Bool => match raw {
            "true" | "1" => toml::Value::Boolean(true),
            "false" | "0" => toml::Value::Boolean(false),
            _ => return Err(invalid()),
        },
        Kind::Int(..) => {
            if !WHOLE_NUMBER.is_match(raw) {
                return Err(invalid());
            }
            toml::Value::Integer(raw.parse().map_err(|_| invalid())?)
        }
        _ => {
            let mut table = format!("v = {raw}\n")
                .parse::<toml::Table>()
                .map_err(|_| invalid())?;
            if table.len() != 1 {
                return Err(invalid());
            }
            table.remove("v").ok_or_else(invalid)?
        }
    };
    check(&key.id(), key.kind, &parsed).map_err(|_| invalid())
}

fn home() -> Result<PathBuf> {
    dirs::home_dir().context("could not determine the home directory")
}

fn xdg_home(variable: &str, fallback: &str) -> Result<PathBuf> {
    match env::var_os(variable)
        .map(PathBuf::from)
        .filter(|path| path.is_absolute())
    {
        Some(path) => Ok(path),
        None => Ok(home()?.join(fallback)),
    }
}

pub fn user_config_path() -> Result<PathBuf> {
    Ok(xdg_home("XDG_CONFIG_HOME", ".config")?.join("brain/brain.toml"))
}

pub fn expand(path: &Path) -> Result<PathBuf> {
    if let Ok(rest) = path.strip_prefix("~") {
        return Ok(home()?.join(rest));
    }
    #[cfg(unix)]
    if let Some(Component::Normal(first)) = path.components().next()
        && let Some(name) = first.to_str().and_then(|part| part.strip_prefix('~'))
    {
        use uzers::os::unix::UserExt;

        let user = uzers::get_user_by_name(name)
            .with_context(|| format!("could not determine home directory for {name:?}"))?;
        return Ok(user.home_dir().join(path.strip_prefix(first)?));
    }
    Ok(path.to_owned())
}

pub fn resolve(path: &Path) -> Result<PathBuf> {
    if let Ok(full) = canonicalize(path) {
        return Ok(full);
    }
    // Path.resolve(strict=False) also resolves symlinks above missing components.
    let mut path = path.to_owned();
    let mut links = 0;
    loop {
        let mut full = PathBuf::new();
        let mut parts = path.components();
        let mut restart = None;
        while let Some(part) = parts.next() {
            match part {
                Component::ParentDir => {
                    full.pop();
                }
                Component::CurDir => {}
                _ => {
                    full.push(part);
                    if let Ok(target) = fs::read_link(&full) {
                        links += 1;
                        if links > 40 {
                            bail!("symlink loop resolving {}", path.display());
                        }
                        full.pop();
                        restart = Some(full.join(target).join(parts.as_path()));
                        break;
                    }
                }
            }
        }
        match restart {
            Some(next) => path = next,
            None => return Ok(full),
        }
    }
}

#[cfg(unix)]
fn canonicalize(path: &Path) -> io::Result<PathBuf> {
    path.canonicalize()
}

#[cfg(windows)]
fn canonicalize(path: &Path) -> io::Result<PathBuf> {
    // Windows canonicalization adds a verbatim prefix that Python's Path.resolve removes.
    dunce::canonicalize(path)
}

/// Text with each accented letter as one character. Finder stores names with the accent apart, a
/// keyboard types them together.
fn composed(text: &str) -> Cow<'_, str> {
    if text.is_ascii() {
        Cow::Borrowed(text)
    } else {
        Cow::Owned(text.nfc().collect())
    }
}

/// The second pattern matches in any case.
fn glob_regex(pattern: &str) -> (Regex, Regex) {
    let characters: Vec<char> = pattern.trim_start_matches('/').chars().collect();
    let starts = |at: usize, text: &str| {
        let wanted: Vec<char> = text.chars().collect();
        characters.get(at..at + wanted.len()) == Some(&wanted[..])
    };
    let mut parts = String::new();
    let mut i = 0;
    while i < characters.len() {
        if starts(i, "**/") {
            parts.push_str("(?:.*/)?");
            i += 3;
        } else if starts(i, "/**") && i + 3 == characters.len() {
            parts.push_str("(?:/.*)?");
            i += 3;
        } else if starts(i, "**") {
            parts.push_str(".*");
            i += 2;
        } else if characters[i] == '*' {
            parts.push_str("[^/]*");
            i += 1;
        } else if characters[i] == '?' {
            parts.push_str("[^/]");
            i += 1;
        } else {
            parts.push_str(&regex::escape(characters[i].encode_utf8(&mut [0; 4])));
            i += 1;
        }
    }
    let compiled =
        |flags| Regex::new(&format!(r"(?{flags})\A(?:{parts})\z")).expect("escaped glob");
    (compiled("s"), compiled("is"))
}

/// Whether the disk takes a path of the notes in capitals and small letters alike, as a Mac does. In
/// doubt yes on a Mac, else no.
fn either_case(corpus: &Path, path: &str) -> bool {
    let full = corpus.join(path);
    for place in full.ancestors() {
        let name = place.file_name().unwrap_or_default().to_string_lossy();
        let other: String = name
            .chars()
            .map(|letter| {
                if letter.is_ascii_lowercase() {
                    letter.to_ascii_uppercase()
                } else {
                    letter.to_ascii_lowercase()
                }
            })
            .collect();
        if other != name {
            match (
                rustix::fs::lstat(place),
                rustix::fs::lstat(place.with_file_name(other)),
            ) {
                (Ok(here), Ok(there)) => {
                    return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino);
                }
                (Ok(_), Err(rustix::io::Errno::NOENT)) => return false,
                (Err(rustix::io::Errno::NOENT), _) => {}
                _ => break,
            }
        }
        if place == corpus {
            break;
        }
    }
    cfg!(target_os = "macos")
}

fn decision_regex(markers: &[String]) -> Option<Regex> {
    if markers.is_empty() {
        return None;
    }
    let space = r"[\s\x1c-\x1f]";
    let alternatives: Vec<String> = markers
        .iter()
        .map(|marker| {
            let mut pattern = String::new();
            for character in marker.chars() {
                // Python's case-insensitive matching treats these four as one letter.
                if matches!(character, 'i' | 'I' | '\u{130}' | '\u{131}') {
                    pattern.push_str("[i\u{130}\u{131}]");
                } else {
                    pattern.push_str(&regex::escape(character.encode_utf8(&mut [0; 4])));
                }
            }
            if marker
                .chars()
                .next_back()
                .is_some_and(|last| WORD.is_match(last.encode_utf8(&mut [0; 4])))
            {
                pattern.push_str(r"(?:$|[^\p{L}\p{N}_])");
            }
            pattern
        })
        .collect();
    Some(
        Regex::new(&format!(
            r"(?i)^{space}*(?:[-*+]{space}+|\d+[.)]{space}+)?(?:\*\*|__)?(?:{})",
            alternatives.join("|")
        ))
        .expect("escaped decision markers"),
    )
}

fn encode_list(items: &[String]) -> String {
    let mut text = items.len().to_string();
    for item in items {
        text.push_str(&format!("|{}:{item}", item.len()));
    }
    text
}

/// Settings that change what the index stores. Changing any of them requires a rebuild.
pub struct ParseSettings {
    pub exclude: Vec<String>,
    pub decision_markers: Vec<String>,
    pub max_lines: usize,
    pub max_chars: usize,
    pub frontmatter_date_keys: Vec<String>,
    // Compiled on first use, so commands that only search never build them.
    decision: OnceLock<Option<Regex>>,
    excluders: OnceLock<Vec<(Regex, Regex)>>,
}

impl ParseSettings {
    fn new(
        exclude: Vec<String>,
        decision_markers: Vec<String>,
        max_lines: usize,
        max_chars: usize,
        frontmatter_date_keys: Vec<String>,
    ) -> Self {
        Self {
            decision: OnceLock::new(),
            excluders: OnceLock::new(),
            exclude,
            decision_markers,
            max_lines,
            max_chars,
            frontmatter_date_keys,
        }
    }

    pub fn fingerprint(&self) -> String {
        let text = format!(
            "brain-parse-1\nexclude={}\ndecision_markers={}\nmax_lines={}\nmax_chars={}\nfrontmatter_date_keys={}\n",
            encode_list(&self.exclude),
            encode_list(&self.decision_markers),
            self.max_lines,
            self.max_chars,
            encode_list(&self.frontmatter_date_keys)
        );
        format!("{:x}", Sha256::digest(text.as_bytes()))
    }

    pub fn is_decision(&self, line: &str) -> bool {
        self.decision
            .get_or_init(|| decision_regex(&self.decision_markers))
            .as_ref()
            .is_some_and(|pattern| pattern.is_match(line))
    }

    /// Whether a corpus-relative note path, or any folder above it, matches an exclude glob. With
    /// the notes folder also in another case, where its disk does not tell the two apart.
    pub fn excluded(&self, path: &str, corpus: Option<&Path>) -> bool {
        if self.exclude.is_empty() {
            return false;
        }
        let excluders = self.excluders.get_or_init(|| {
            let patterns = self.exclude.iter();
            patterns.map(|item| glob_regex(&composed(item))).collect()
        });
        let mut candidates: Vec<&str> =
            path.match_indices('/').map(|(at, _)| &path[..at]).collect();
        candidates.push(path);
        candidates.iter().any(|candidate| {
            let composed = composed(candidate);
            excluders.iter().any(|(exact, loose)| {
                [*candidate, &*composed].iter().any(|name| {
                    loose.is_match(name)
                        && (exact.is_match(name)
                            || corpus.is_some_and(|corpus| either_case(corpus, candidate)))
                })
            })
        })
    }
}

impl Default for ParseSettings {
    fn default() -> Self {
        Self::new(
            Vec::new(),
            DEFAULT_MARKERS.map(String::from).to_vec(),
            15,
            1600,
            DEFAULT_DATE_KEYS.map(String::from).to_vec(),
        )
    }
}

pub static DEFAULT_FINGERPRINT: LazyLock<String> =
    LazyLock::new(|| ParseSettings::default().fingerprint());

#[derive(Serialize)]
pub struct Entry {
    key: String,
    value: Value,
    source: &'static str,
    from: Option<String>,
}

#[derive(Serialize)]
pub struct Files {
    project: Option<String>,
    user: Option<String>,
}

#[derive(Serialize)]
pub struct Report {
    files: Files,
    settings: Vec<Entry>,
    imports: Vec<Value>,
}

pub struct Settings {
    pub corpus: PathBuf,
    pub database: PathBuf,
    pub private: bool,
    pub search_limit: u16,
    pub hybrid: bool,
    pub weights: [f64; 3],
    pub parse: ParseSettings,
    pub report: Option<Report>,
}

/// Values given on the command line for settings other than the global paths.
#[derive(Default)]
pub struct Flags {
    pub values: Vec<(&'static str, Value, &'static str)>,
}

fn path_string(path: &Path) -> String {
    path.to_string_lossy().into_owned()
}

fn string_list(value: &Value) -> Vec<String> {
    value
        .as_array()
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(String::from))
                .collect()
        })
        .unwrap_or_default()
}

fn os_value(name: &str) -> Option<OsString> {
    env::var_os(name).filter(|value| !value.is_empty())
}

impl Settings {
    pub fn corpus_identity(&self) -> Result<&str> {
        self.corpus
            .to_str()
            .context("corpus path must be valid UTF-8")
    }

    /// A settings value for the bundled demo notes.
    pub fn demo(corpus: PathBuf, database: PathBuf) -> Self {
        Self {
            corpus,
            database,
            private: false,
            search_limit: 10,
            hybrid: false,
            weights: DEFAULT_WEIGHTS,
            parse: ParseSettings::default(),
            report: None,
        }
    }

    pub fn load(paths: Paths, flags: Flags) -> Result<Self> {
        let cwd = env::current_dir()?;
        let project = match paths
            .config
            .filter(|path| !path.as_os_str().is_empty())
            .or_else(|| os_value("BRAIN_CONFIG").map(PathBuf::from))
        {
            Some(path) => Some(resolve(&cwd.join(expand(&path)?))?),
            None => ["brain.toml", ".brain.toml"]
                .iter()
                .map(|name| cwd.join(name))
                .find(|path| path.is_file())
                .map(|path| resolve(&path))
                .transpose()?,
        };
        let user = user_config_path()?;
        let user = if user.is_file() {
            Some(resolve(&user)?)
        } else {
            None
        };
        let mut layers = Vec::new(); // highest first
        if let Some(path) = &project {
            layers.push(read_layer("project", path.clone())?);
        }
        if let Some(path) = &user {
            layers.push(read_layer("user", path.clone())?);
        }

        let mut path_flags = [
            ("brain.corpus", paths.corpus, "--corpus"),
            ("brain.database", paths.db, "--db"),
        ];
        let mut values: Map<String, Value> = Map::new();
        let mut resolved: Vec<PathBuf> = Vec::new();
        let mut entries = Vec::new();
        let mut default_database = None;
        for key in &KEYS {
            let id = key.id();
            let mut value = key.default();
            let mut source = "default";
            let mut origin = None;
            let mut path = None;
            let flagged_path = path_flags
                .iter_mut()
                .find(|(name, ..)| *name == id)
                .and_then(|(_, flag, name)| {
                    flag.take()
                        .filter(|path| !path.as_os_str().is_empty())
                        .map(|path| (path, *name))
                });
            let flagged = flags.values.iter().find(|(name, ..)| *name == id);
            if let Some((flag, name)) = flagged_path {
                source = "flag";
                origin = Some(name.to_string());
                path = Some(resolve(&cwd.join(expand(&flag)?))?);
            } else if let Some((_, flag, name)) = flagged {
                source = "flag";
                origin = Some(name.to_string());
                value = flag.clone();
                if key.kind == Kind::Path {
                    let text = value.as_str().unwrap_or_default();
                    path = Some(resolve(&cwd.join(expand(Path::new(text))?))?);
                }
            } else if let Some(raw) = os_value(key.env) {
                source = "env";
                origin = Some(key.env.to_string());
                if key.kind == Kind::Path {
                    if blank(&raw.to_string_lossy()) {
                        bail!(config_error(format!(
                            "invalid {}: {}",
                            key.env,
                            reason(key.kind)
                        )));
                    }
                    path = Some(resolve(&cwd.join(expand(Path::new(&raw))?))?);
                } else {
                    let Some(text) = raw.to_str() else {
                        bail!(config_error(format!(
                            "invalid {}: {}",
                            key.env,
                            reason(key.kind)
                        )));
                    };
                    value = environment_value(key, text)?;
                }
            } else if let Some(layer) = layers.iter().find(|layer| layer.values.contains_key(&id)) {
                source = layer.source;
                origin = Some(path_string(&layer.path));
                value = layer.values[&id].clone();
                if key.kind == Kind::Path {
                    let text = value.as_str().unwrap_or_default();
                    path = Some(resolve(
                        &layer.path.parent().unwrap().join(expand(Path::new(text))?),
                    )?);
                }
            }
            if key.kind == Kind::Path {
                let full = match (path, id.as_str()) {
                    (Some(full), _) => full,
                    (None, "brain.corpus") => resolve(&cwd.join("notes"))?,
                    (None, _) => PathBuf::new(),
                };
                let full = if id == "brain.database" {
                    let digest = Sha256::digest(resolved[0].as_os_str().as_encoded_bytes());
                    let hash: String = digest[..8]
                        .iter()
                        .map(|byte| format!("{byte:02x}"))
                        .collect();
                    let xdg = xdg_home("XDG_DATA_HOME", ".local/share")?;
                    let default =
                        resolve(&xdg.join("brain").join(format!("index-{hash}.sqlite3")))?;
                    let chosen = if source == "default" {
                        default.clone()
                    } else {
                        full
                    };
                    default_database = Some(default);
                    chosen
                } else {
                    full
                };
                value = json!(path_string(&full));
                resolved.push(full);
            }
            entries.push(Entry {
                key: id.clone(),
                value: value.clone(),
                source,
                from: origin,
            });
            values.insert(id, value);
        }
        let imports = layers
            .iter()
            .find_map(|layer| {
                layer.imports.as_ref().map(|imports| {
                    imports
                        .iter()
                        .map(|entry| {
                            let mut entry = entry.clone();
                            entry["source"] = json!(layer.source);
                            entry["file"] = json!(path_string(&layer.path));
                            entry
                        })
                        .collect()
                })
            })
            .unwrap_or_default();
        let number = |id: &str| values[id].as_i64().unwrap_or_default();
        let weights = &values["search.weights"];
        let weight = |name: &str| weights[name].as_f64().unwrap_or_default();
        let database = resolved[1].clone();
        Ok(Self {
            corpus: resolved[0].clone(),
            private: Some(&database) == default_database.as_ref(),
            database,
            search_limit: number("search.limit") as u16,
            hybrid: values["search.hybrid"].as_bool().unwrap_or_default(),
            weights: [weight("body"), weight("heading"), weight("path")],
            parse: ParseSettings::new(
                string_list(&values["parse.exclude"]),
                string_list(&values["parse.decision_markers"]),
                number("parse.max_lines") as usize,
                number("parse.max_chars") as usize,
                string_list(&values["parse.frontmatter_date_keys"]),
            ),
            report: Some(Report {
                files: Files {
                    project: project.as_deref().map(path_string),
                    user: user.as_deref().map(path_string),
                },
                settings: entries,
                imports,
            }),
        })
    }
}

/// Quote a string as a TOML basic string.
pub fn toml_string(value: &str) -> String {
    let mut quoted = String::from("\"");
    for character in value.chars() {
        match character {
            '"' | '\\' => {
                quoted.push('\\');
                quoted.push(character);
            }
            '\0'..='\u{1f}' | '\u{7f}' => quoted.push_str(&format!("\\u{:04x}", character as u32)),
            _ => quoted.push(character),
        }
    }
    quoted.push('"');
    quoted
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_markers_match_the_original_pattern() {
        let parse = ParseSettings::default();
        for (line, expected) in [
            ("Decision: keep it", true),
            ("- **We chose** the kiln", true),
            ("2) decided early", true),
            ("DECİSİON x", true),
            ("decisional", false),
            ("we chose_x", false),
            ("Indecision", false),
        ] {
            assert_eq!(parse.is_decision(line), expected, "{line}");
        }
    }

    #[test]
    fn patterns_compile_only_when_indexing_uses_them() {
        let parse = ParseSettings::default();
        assert_eq!(parse.fingerprint(), *DEFAULT_FINGERPRINT);
        assert!(!parse.excluded("a/b.md", None));
        assert!(parse.decision.get().is_none() && parse.excluders.get().is_none());
        assert!(parse.is_decision("Decision: kiln"));
        assert!(parse.decision.get().is_some());
    }

    #[test]
    fn globs_cross_folders_only_with_double_stars() {
        let parse = ParseSettings::new(
            vec!["archive/**".into(), "*.tmp.md".into(), "**/drafts".into()],
            Vec::new(),
            15,
            1600,
            Vec::new(),
        );
        assert!(parse.excluded("archive/a/b.md", None));
        assert!(parse.excluded("x.tmp.md", None));
        assert!(!parse.excluded("sub/x.tmp.md", None));
        assert!(parse.excluded("a/b/drafts/c.md", None));
        assert!(!parse.excluded("archived/a.md", None));
    }
}
