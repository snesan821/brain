"""Resolve settings once for every command.

Each setting comes from the first source that sets it, highest first: a command-line flag,
a BRAIN_* environment variable, the project config (--config, BRAIN_CONFIG, or ./brain.toml
or ./.brain.toml), the user config (${XDG_CONFIG_HOME:-~/.config}/brain/brain.toml), and
the built-in default. The Rust CLI resolves the same keys in the same order.
"""

import errno
import hashlib
import math
import os
import re
import sys
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path


class BrainError(Exception):
    """An actionable error for the CLI (exit 1)."""


class ConfigError(BrainError):
    """An unknown setting or an invalid setting value (exit 2)."""


TOOLS = ("recall", "search", "ask", "why", "recent", "read_note", "remember", "sync", "stats")
DEFAULT_TOOLS = ("recall", "remember", "sync")  # recall covers what the other reading tools do, and a short list saves tokens in every turn
WRITE_TOOLS = ("remember", "sync")
CHATS = "brain-chats"  # the folder inside the notes folder for the chats that brain keep takes in; its passages are dated by their file
IMPORT_KINDS = ("files", "claude", "claude-memory", "agents", "codex-memory", "obsidian", "chatgpt")
DEFAULT_MARKERS = ("decision", "decisions", "decided", "we decided", "we chose", "we agreed")
DEFAULT_DATE_KEYS = ("date", "created", "modified")
WEIGHT_NAMES = ("body", "heading", "path")
DEFAULT_WEIGHTS = (1.0, 0.6, 0.3)
SETTINGS_CHANGED = "settings changed; run brain index --rebuild"
DATE_KEY = re.compile(r"[A-Za-z0-9_.-]{1,64}")
WHOLE_NUMBER = re.compile(r"[0-9]{1,9}")


@dataclass(frozen=True)
class Key:
    table: str
    name: str
    kind: object
    default: object = None
    env: str | None = None

    @property
    def id(self):
        return f"{self.table}.{self.name}"


KEYS = (
    Key("brain", "corpus", "path", env="BRAIN_CORPUS"),
    Key("brain", "database", "path", env="BRAIN_DB"),
    Key("brain", "inbox", "folder", "inbox", env="BRAIN_INBOX"),
    Key("brain", "read_only", "bool", False, env="BRAIN_READ_ONLY"),
    Key("search", "limit", ("int", 1, 1000), 10, env="BRAIN_SEARCH_LIMIT"),
    Key("search", "hybrid", "bool", False, env="BRAIN_SEARCH_HYBRID"),
    Key("search", "weights", "weights", dict(zip(WEIGHT_NAMES, DEFAULT_WEIGHTS)), env="BRAIN_SEARCH_WEIGHTS"),
    Key("parse", "exclude", ("strings", 100, 256), [], env="BRAIN_PARSE_EXCLUDE"),
    Key("parse", "decision_markers", ("strings", 100, 64), list(DEFAULT_MARKERS), env="BRAIN_PARSE_DECISION_MARKERS"),
    Key("parse", "max_lines", ("int", 1, 1000), 15, env="BRAIN_PARSE_MAX_LINES"),
    Key("parse", "max_chars", ("int", 1, 100000), 1600, env="BRAIN_PARSE_MAX_CHARS"),
    Key("parse", "frontmatter_date_keys", "date_keys", list(DEFAULT_DATE_KEYS),
        env="BRAIN_PARSE_FRONTMATTER_DATE_KEYS"),
    Key("mcp", "tools", "tools", list(DEFAULT_TOOLS), env="BRAIN_MCP_TOOLS"),
    Key("mcp", "index_on_start", "bool", True, env="BRAIN_MCP_INDEX_ON_START"),
)
TABLES = ("brain", "search", "parse", "mcp")
IMPORT_KEYS = ("kind", "from", "to", "include", "exclude", "redact")


def reason(kind):
    """The sentence that explains what a setting of this kind accepts. Rust uses the same text."""
    if kind == "path":
        return "must be a non-empty string"
    if kind == "folder":
        return "must be a relative folder inside the notes folder, with no empty, ., .. or ~ parts, no spaces at either end of a part, and no control characters"
    if kind == "bool":
        return "must be true or false"
    if kind == "weights":
        return "must be a table of body, heading and path weights from 0 to 1000"
    if kind == "date_keys":
        return "must be a list of at most 20 keys made of letters, digits, _ . or -"
    if kind == "tools":
        return "must be a list of tool names from: " + ", ".join(TOOLS)
    if kind == "kind":
        return "must be one of: " + ", ".join(IMPORT_KINDS)
    if kind[0] == "int":
        return f"must be an integer from {kind[1]} to {kind[2]}"
    return f"must be a list of at most {kind[1]} strings of 1 to {kind[2]} characters"


def blank(value):
    return not value.strip()


def valid_part(part):
    return (part not in ("", ".", "..") and not part.startswith("~") and part[0] not in " \t"
            and part[-1] not in " \t")


def valid_folder(value):
    return (isinstance(value, str) and 0 < len(value) <= 255 and "\\" not in value
            and not any(ord(character) < 32 or ord(character) == 127 for character in value)
            and all(valid_part(part) for part in value.split("/")))


def check(key_id, kind, value):
    """Return the normalized value; raise ValueError for the wrong shape, KeyError for an unknown subkey."""
    if kind == "path":
        if isinstance(value, str) and not blank(value):
            return value
    elif kind == "folder":
        if valid_folder(value):
            return value
    elif kind == "bool":
        if isinstance(value, bool):
            return value
    elif kind == "weights":
        if isinstance(value, dict):
            for name in sorted(value):
                if name not in WEIGHT_NAMES:
                    raise KeyError(f"{key_id}.{name}")
            weights = dict(zip(WEIGHT_NAMES, DEFAULT_WEIGHTS))
            for name in WEIGHT_NAMES:
                if name in value:
                    number = value[name]
                    if isinstance(number, bool) or not isinstance(number, (int, float)):
                        raise ValueError
                    number = float(number)
                    if not (math.isfinite(number) and 0 <= number <= 1000):
                        raise ValueError
                    weights[name] = number
            return weights
    elif kind == "date_keys":
        if (isinstance(value, list) and len(value) <= 20
                and all(isinstance(item, str) and DATE_KEY.fullmatch(item) for item in value)):
            return list(value)
    elif kind == "tools":
        if isinstance(value, list) and all(isinstance(item, str) and item in TOOLS for item in value):
            return [tool for tool in TOOLS if tool in value]
    elif kind[0] == "int":
        if type(value) is int and kind[1] <= value <= kind[2]:
            return value
    elif kind[0] == "strings":
        if (isinstance(value, list) and len(value) <= kind[1]
                and all(isinstance(item, str) and 0 < len(item) <= kind[2] and not blank(item) for item in value)):
            return list(value)
    raise ValueError


def checked(key_id, kind, value, where):
    try:
        return check(key_id, kind, value)
    except KeyError as unknown:
        raise ConfigError(f"unknown setting '{unknown.args[0]}' in {where}") from None
    except ValueError:
        raise ConfigError(f"invalid setting '{key_id}' in {where}: {reason(kind)}") from None


def load_toml(path):
    # Imported here: tomllib is the slowest import a search would otherwise pay for.
    import tomllib

    try:
        with path.open("rb") as source:
            return tomllib.load(source)
    except tomllib.TOMLDecodeError as error:
        raise BrainError(f"invalid TOML in {path}: {error}") from None
    except (UnicodeDecodeError, RecursionError):  # binary or deeply nested files
        raise BrainError(f"invalid TOML in {path}") from None
    except OSError as error:  # worded like the Rust CLI's message
        raise BrainError(f"could not read config {path}: {error.strerror} (os error {error.errno})") from None


def check_imports(entries, where):
    if not isinstance(entries, list) or len(entries) > 100 or not all(isinstance(item, dict) for item in entries):
        raise ConfigError(f"invalid setting 'import' in {where}: must be an array of at most 100 tables")
    imports = []
    for entry in entries:
        for name in sorted(entry):
            if name not in IMPORT_KEYS:
                raise ConfigError(f"unknown setting 'import.{name}' in {where}")
        for name in ("kind", "from"):
            if name not in entry:
                raise ConfigError(f"invalid setting 'import.{name}' in {where}: is required")
        if entry["kind"] not in IMPORT_KINDS:
            raise ConfigError(f"invalid setting 'import.kind' in {where}: {reason('kind')}")
        imports.append({
            "kind": entry["kind"],
            "from": checked("import.from", "path", entry["from"], where),
            "to": checked("import.to", "folder", entry["to"], where) if "to" in entry else None,
            "include": checked("import.include", ("strings", 100, 256), entry.get("include", []), where),
            "exclude": checked("import.exclude", ("strings", 100, 256), entry.get("exclude", []), where),
            "redact": checked("import.redact", "bool", entry.get("redact", True), where),
        })
    return imports


def read_layer(path):
    """Read one config file; return its validated values by key id and its [[import]] entries."""
    data = load_toml(path)
    for name in sorted(data):
        if name not in (*TABLES, "import"):
            raise ConfigError(f"unknown setting '{name}' in {path}")
    values = {}
    for table in TABLES:
        if table not in data:
            continue
        entries = data[table]
        if not isinstance(entries, dict):
            raise ConfigError(f"invalid setting '{table}' in {path}: must be a table")
        known = {key.name for key in KEYS if key.table == table}
        for name in sorted(entries):
            if name not in known:
                raise ConfigError(f"unknown setting '{table}.{name}' in {path}")
        for key in KEYS:
            if key.table == table and key.name in entries:
                values[key.id] = checked(key.id, key.kind, entries[key.name], path)
    imports = check_imports(data["import"], path) if "import" in data else None
    return values, imports


def environment_value(key, raw):
    """Parse a BRAIN_* variable. Strings are taken as written; lists and tables are TOML values."""
    try:
        if key.kind in ("path", "folder"):
            return check(key.id, key.kind, raw)
        if key.kind == "bool":
            if raw in ("true", "1"):
                return True
            if raw in ("false", "0"):
                return False
            raise ValueError
        if key.kind[0] == "int":
            if not WHOLE_NUMBER.fullmatch(raw):
                raise ValueError
            return check(key.id, key.kind, int(raw))
        import tomllib

        try:
            parsed = tomllib.loads(f"v = {raw}\n")
        except (tomllib.TOMLDecodeError, UnicodeDecodeError, RecursionError):
            raise ValueError from None
        if set(parsed) != {"v"}:
            raise ValueError
        return check(key.id, key.kind, parsed["v"])
    except (KeyError, ValueError):
        raise ConfigError(f"invalid {key.env}: {reason(key.kind)}") from None


def xdg_home(variable, fallback):
    base = os.getenv(variable)
    if base and Path(base).is_absolute():
        return Path(base)
    return Path.home() / fallback


def data_dir():
    return xdg_home("XDG_DATA_HOME", ".local/share") / "brain"


def model_cache_dir():
    return xdg_home("XDG_CACHE_HOME", ".cache") / "brain" / "models"


def user_config_path():
    return xdg_home("XDG_CONFIG_HOME", ".config") / "brain" / "brain.toml"


def system_path(path):
    """Return realpath(3) for an existing path on macOS, or None.

    macOS volumes are usually case-insensitive, and realpath spells each existing component
    as it is stored on disk. Rust's fs::canonicalize makes the same call, so both CLIs derive
    the same corpus identity from ~/Notes and ~/notes.
    """
    if sys.platform != "darwin":
        return None
    try:
        import ctypes

        realpath = ctypes.CDLL(None, use_errno=True).realpath
    except (ImportError, OSError, AttributeError):
        return None
    realpath.argtypes = (ctypes.c_char_p, ctypes.c_char_p)
    realpath.restype = ctypes.c_char_p
    resolved = ctypes.create_string_buffer(1024)  # PATH_MAX on macOS
    if realpath(os.fsencode(path), resolved) is None:
        return None
    return Path(os.fsdecode(resolved.value))


def resolve(path):
    """Resolve a path the way the Rust CLI does, naming the path in symlink-loop errors."""
    try:
        return system_path(path) or path.resolve()
    except RuntimeError:  # Python 3.12 and earlier report symlink loops this way.
        raise BrainError(f"symlink loop resolving {path}") from None
    except OSError as error:
        if error.errno == errno.ELOOP:
            raise BrainError(f"symlink loop resolving {path}") from None
        raise


SWAPPED = {ord(letter): letter.swapcase() for letter in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"}


def glob_pattern(pattern):
    """Translate an exclude glob: * stays inside one folder, ** crosses folders, ? is one character. The second pattern matches in any case."""
    pattern = pattern.lstrip("/")
    parts = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            parts.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("/**", i) and i + 3 == len(pattern):
            parts.append("(?:/.*)?")
            i += 3
        elif pattern.startswith("**", i):
            parts.append(".*")
            i += 2
        elif pattern[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(pattern[i]))
            i += 1
    exact = re.compile("".join(parts), re.DOTALL)
    return exact, re.compile(exact.pattern, re.DOTALL | re.IGNORECASE)


def either_case(corpus, path):
    """Whether the disk takes a path of the notes in capitals and small letters alike, as a Mac does. In doubt yes on a Mac, else no."""
    for place in (corpus / path, *(corpus / path).parents):
        other = place.name.translate(SWAPPED)
        if other != place.name:
            try:
                here = place.lstat()
                there = place.with_name(other).lstat()
            except FileNotFoundError:
                if os.path.lexists(place):
                    return False
            except OSError:
                break
            else:
                return (here.st_dev, here.st_ino) == (there.st_dev, there.st_ino)
        if place == corpus:
            break
    return sys.platform == "darwin"


def composed(text):
    """Text with each accented letter as one character. Finder stores names with the accent apart, a keyboard types them together."""
    if text.isascii():
        return text
    import unicodedata

    return unicodedata.normalize("NFC", text)


def word_character(character):
    return character.isalnum() or character == "_"


def decision_pattern(markers):
    """A line or heading flags a decision when it starts with a marker, ignoring case."""
    if not markers:
        return None
    alternatives = "|".join(
        re.escape(marker) + (r"\b" if word_character(marker[-1]) else "") for marker in markers
    )
    return re.compile(rf"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*|__)?(?:{alternatives})", re.IGNORECASE)


def encode_list(items):
    return f"{len(items)}" + "".join(f"|{len(item.encode())}:{item}" for item in items)


@dataclass(frozen=True)
class Parse:
    exclude: tuple = ()
    decision_markers: tuple = DEFAULT_MARKERS
    max_lines: int = 15
    max_chars: int = 1600
    frontmatter_date_keys: tuple = DEFAULT_DATE_KEYS

    # Compiled on first use, so commands that only search never build them.
    @cached_property
    def decision(self):
        return decision_pattern(self.decision_markers)

    @cached_property
    def excluders(self):
        return tuple(glob_pattern(composed(item)) for item in self.exclude)

    @property
    def fingerprint(self):
        """A digest of every setting that changes what the index stores. Rust computes the same digest."""
        text = (
            "brain-parse-1\n"
            f"exclude={encode_list(self.exclude)}\n"
            f"decision_markers={encode_list(self.decision_markers)}\n"
            f"max_lines={self.max_lines}\n"
            f"max_chars={self.max_chars}\n"
            f"frontmatter_date_keys={encode_list(self.frontmatter_date_keys)}\n"
        )
        return hashlib.sha256(text.encode()).hexdigest()

    def excluded(self, path, corpus=None):
        """Whether a corpus-relative note path, or any folder above it, matches an exclude glob.

        With the notes folder also in another case, where its disk does not tell the two apart.
        """
        if not self.excluders:
            return False
        parts = path.split("/")
        for candidate in ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]:
            for exact, loose in self.excluders:
                for name in {candidate, composed(candidate)}:
                    if loose.fullmatch(name) and (exact.fullmatch(name) or corpus and either_case(corpus, candidate)):
                        return True
        return False


DEFAULT_PARSE = Parse()
DEFAULT_FINGERPRINT = DEFAULT_PARSE.fingerprint


@dataclass(frozen=True)
class Settings:
    corpus: Path
    database: Path
    private: bool = False  # True for the per-user default index location
    inbox: str = "inbox"
    read_only: bool = False
    search_limit: int = 10
    hybrid: bool = False
    weights: tuple = DEFAULT_WEIGHTS
    parse: Parse = DEFAULT_PARSE
    tools: tuple = TOOLS
    index_on_start: bool = True
    imports: tuple = ()
    report: tuple = ()
    files: tuple = (None, None)  # (project config, user config)

    def corpus_identity(self):
        identity = str(self.corpus)
        try:
            identity.encode("utf-8")
        except UnicodeEncodeError:
            raise BrainError("corpus path must be valid UTF-8") from None
        return identity

    @property
    def keeps_chats(self):
        """Whether brain keep was ever used here. Everything that it changes elsewhere hangs on this."""
        return os.path.isdir(self.corpus / CHATS)

    @property
    def mcp_tools(self):
        """The MCP tools to list: the [mcp] tools allowlist without write tools when read_only is on."""
        return tuple(tool for tool in self.tools if not (self.read_only and tool in WRITE_TOOLS))

    @property
    def default_tools(self):
        """Whether the tool list is the built-in one, so that nobody chose it."""
        return any(entry["key"] == "mcp.tools" and entry["source"] == "default" for entry in self.report)

    def source(self, key_id):
        return next(entry for entry in self.report if entry["key"] == key_id)


def config_files(args, cwd):
    explicit = getattr(args, "config", None) or os.getenv("BRAIN_CONFIG")
    if explicit:
        project = resolve(cwd / Path(explicit).expanduser())
    else:
        project = next((cwd / name for name in ("brain.toml", ".brain.toml") if (cwd / name).is_file()), None)
        project = resolve(project) if project is not None else None
    user = user_config_path()
    user = resolve(user) if user.is_file() else None
    return project, user


def resolve_settings(args, flags=None):
    """Resolve every setting. flags maps key ids to (value, flag name) for flags given on the command line."""
    cwd = Path.cwd()
    flags = dict(flags or {})
    for name, key_id, flag in (("corpus", "brain.corpus", "--corpus"), ("database", "brain.database", "--db")):
        value = getattr(args, name, None)
        if value:
            flags[key_id] = (value, flag)
    project, user = config_files(args, cwd)
    layers = []  # highest first
    if project is not None:
        layers.append(("project", project, *read_layer(project)))
    if user is not None:
        layers.append(("user", user, *read_layer(user)))

    values, report = {}, []
    default_database = None
    for key in KEYS:
        value, source, origin = key.default, "default", None
        flagged = flags.get(key.id)
        raw = os.getenv(key.env) if key.env else None
        if flagged is not None and flagged[0] is not None:
            value, source, origin = flagged[0], "flag", flagged[1]
            if key.kind == "path":
                value = resolve(cwd / Path(value).expanduser())
        elif raw:
            value, source, origin = environment_value(key, raw), "env", key.env
            if key.kind == "path":
                value = resolve(cwd / Path(value).expanduser())
        else:
            for label, path, layer, _ in layers:
                if key.id in layer:
                    value, source, origin = layer[key.id], label, str(path)
                    if key.kind == "path":
                        value = resolve(path.parent / Path(value).expanduser())
                    break
        if key.id == "brain.corpus" and source == "default":
            value = resolve(cwd / "notes")
        if key.id == "brain.database":
            digest = hashlib.sha256(os.fsencode(values["brain.corpus"])).hexdigest()[:16]
            default_database = resolve(data_dir() / f"index-{digest}.sqlite3")
            if source == "default":
                value = default_database
        values[key.id] = value
        report.append({"key": key.id, "value": str(value) if key.kind == "path" else value,
                       "source": source, "from": origin})

    imports = ()
    for label, path, _, entries in layers:
        if entries is not None:
            imports = tuple({**entry, "source": label, "file": str(path)} for entry in entries)
            break
    weights = values["search.weights"]
    return Settings(
        corpus=values["brain.corpus"],
        database=values["brain.database"],
        private=values["brain.database"] == default_database,
        inbox=values["brain.inbox"],
        read_only=values["brain.read_only"],
        search_limit=values["search.limit"],
        hybrid=values["search.hybrid"],
        weights=tuple(weights[name] for name in WEIGHT_NAMES),
        parse=Parse(
            exclude=tuple(values["parse.exclude"]),
            decision_markers=tuple(values["parse.decision_markers"]),
            max_lines=values["parse.max_lines"],
            max_chars=values["parse.max_chars"],
            frontmatter_date_keys=tuple(values["parse.frontmatter_date_keys"]),
        ),
        tools=tuple(values["mcp.tools"]),
        index_on_start=values["mcp.index_on_start"],
        imports=imports,
        report=tuple(report),
        files=(str(project) if project else None, str(user) if user else None),
    )


def toml_string(value):
    """Quote a string as a TOML basic string."""
    escaped = []
    for character in value:
        if character in ('"', "\\"):
            escaped.append("\\" + character)
        elif ord(character) < 0x20 or ord(character) == 0x7F:
            escaped.append(f"\\u{ord(character):04x}")
        else:
            escaped.append(character)
    return '"' + "".join(escaped) + '"'
