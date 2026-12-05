use std::{
    env, fs, io,
    path::{Component, Path, PathBuf},
    sync::LazyLock,
};

use anyhow::{Context, Result, bail};
use clap::builder::{OsStringValueParser, TypedValueParser};
use regex::Regex;
use sha2::{Digest, Sha256};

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

pub struct Settings {
    pub corpus: PathBuf,
    pub database: PathBuf,
    pub private: bool,
}

pub fn whitespace(character: char) -> bool {
    character.is_whitespace() || matches!(character, '\u{1c}'..='\u{1f}')
}

static DECIMAL: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"\p{Nd}").unwrap());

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

fn home() -> Result<PathBuf> {
    dirs::home_dir().context("could not determine the home directory")
}

fn expand(path: &Path) -> Result<PathBuf> {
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

fn resolve(path: &Path) -> Result<PathBuf> {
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

fn setting(flag: Option<PathBuf>, variable: &str) -> Option<PathBuf> {
    flag.filter(|path| !path.as_os_str().is_empty())
        .or_else(|| {
            env::var_os(variable)
                .filter(|value| !value.is_empty())
                .map(PathBuf::from)
        })
}

impl Settings {
    pub fn corpus_identity(&self) -> Result<&str> {
        self.corpus
            .to_str()
            .context("corpus path must be valid UTF-8")
    }

    pub fn load(paths: Paths) -> Result<Self> {
        let cwd = env::current_dir()?;
        let config = match setting(paths.config, "BRAIN_CONFIG") {
            Some(path) => Some(resolve(&cwd.join(expand(&path)?))?),
            None => ["brain.toml", ".brain.toml"]
                .iter()
                .map(|name| cwd.join(name))
                .find(|path| path.is_file())
                .map(|path| resolve(&path))
                .transpose()?,
        };
        let entries = if let Some(path) = &config {
            let bytes = fs::read(path)
                .with_context(|| format!("could not read config {}", path.display()))?;
            let mut file = std::str::from_utf8(&bytes)
                .ok()
                .and_then(|text| text.parse::<toml::Table>().ok())
                .with_context(|| format!("invalid TOML in {}", path.display()))?;
            match file.remove("brain") {
                Some(toml::Value::Table(entries)) => entries,
                Some(_) => bail!("config expects a [brain] table"),
                None => toml::Table::new(),
            }
        } else {
            toml::Table::new()
        };
        for (name, value) in &entries {
            if !matches!(name.as_str(), "corpus" | "database")
                || !value
                    .as_str()
                    .is_some_and(|s| !s.trim_matches(whitespace).is_empty())
            {
                bail!("invalid [brain] setting '{name}'");
            }
        }
        let get_path = |flag, variable, key, default| {
            if let Some(path) = setting(flag, variable) {
                return resolve(&cwd.join(expand(&path)?));
            }
            if let (Some(path), Some(config)) =
                (entries.get(key).and_then(toml::Value::as_str), &config)
            {
                return resolve(&config.parent().unwrap().join(expand(Path::new(path))?));
            }
            Ok(default)
        };
        let corpus = get_path(
            paths.corpus,
            "BRAIN_CORPUS",
            "corpus",
            resolve(&cwd.join("notes"))?,
        )?;
        let digest = Sha256::digest(corpus.as_os_str().as_encoded_bytes());
        let hash: String = digest[..8]
            .iter()
            .map(|byte| format!("{byte:02x}"))
            .collect();
        let xdg = match env::var_os("XDG_DATA_HOME")
            .map(PathBuf::from)
            .filter(|p| p.is_absolute())
        {
            Some(path) => path,
            None => home()?.join(".local/share"),
        };
        let default = resolve(&xdg.join("brain").join(format!("index-{hash}.sqlite3")))?;
        let database = get_path(paths.db, "BRAIN_DB", "database", default.clone())?;
        Ok(Self {
            corpus,
            private: database == default,
            database,
        })
    }
}
