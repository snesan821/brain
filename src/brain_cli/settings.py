"""Resolve config once for every command."""

import errno
import hashlib
import os
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path


class BrainError(Exception):
    """An actionable error for the CLI."""


@dataclass(frozen=True)
class Settings:
    corpus: Path
    database: Path
    private: bool = False  # True for the per-user default index location

    def corpus_identity(self):
        identity = str(self.corpus)
        try:
            identity.encode("utf-8")
        except UnicodeEncodeError:
            raise BrainError("corpus path must be valid UTF-8") from None
        return identity


def xdg_home(variable, fallback):
    base = os.getenv(variable)
    if base and Path(base).is_absolute():
        return Path(base)
    return Path.home() / fallback


def data_dir():
    return xdg_home("XDG_DATA_HOME", ".local/share") / "brain"


def model_cache_dir():
    return xdg_home("XDG_CACHE_HOME", ".cache") / "brain" / "models"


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


def resolve_settings(args):
    cwd = Path.cwd()
    explicit_config = getattr(args, "config", None) or os.getenv("BRAIN_CONFIG")
    config = Path(explicit_config).expanduser() if explicit_config else next(
        (cwd / name for name in ("brain.toml", ".brain.toml") if (cwd / name).is_file()),
        None,
    )
    entries = {}
    if config is not None:
        config = resolve(config)
        try:
            with config.open("rb") as source:
                entries = tomllib.load(source).get("brain", {})
        except tomllib.TOMLDecodeError as error:
            raise BrainError(f"invalid TOML in {config}: {error}") from None
        except (UnicodeDecodeError, RecursionError):  # binary or deeply nested files
            raise BrainError(f"invalid TOML in {config}") from None
        if not isinstance(entries, dict):
            raise BrainError("config expects a [brain] table")
        for name, value in entries.items():
            if name not in {"corpus", "database"} or not isinstance(value, str) or not value.strip():
                raise BrainError(f"invalid [brain] setting {name!r}")

    def get_path(name, env, default):
        override = getattr(args, name, None) or os.getenv(env)
        if override:
            return resolve(Path(override).expanduser())
        if name in entries:
            return resolve(config.parent / Path(entries[name]).expanduser())
        return default

    corpus = get_path("corpus", "BRAIN_CORPUS", resolve(cwd / "notes"))
    key = hashlib.sha256(os.fsencode(corpus)).hexdigest()[:16]
    default_db = resolve(data_dir() / f"index-{key}.sqlite3")
    database = get_path("database", "BRAIN_DB", default_db)
    return Settings(corpus, database, private=database == default_db)