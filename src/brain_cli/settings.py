"""Resolve config once for every command."""

import hashlib
import os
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


def resolve_settings(args):
    cwd = Path.cwd()
    explicit_config = getattr(args, "config", None) or os.getenv("BRAIN_CONFIG")
    config = Path(explicit_config).expanduser() if explicit_config else next(
        (cwd / name for name in ("brain.toml", ".brain.toml") if (cwd / name).is_file()),
        None,
    )
    entries = {}
    if config is not None:
        config = config.resolve()
        with config.open("rb") as source:
            entries = tomllib.load(source).get("brain", {})
        if not isinstance(entries, dict):
            raise BrainError("config expects a [brain] table")
        for name, value in entries.items():
            if name not in {"corpus", "database"} or not isinstance(value, str) or not value.strip():
                raise BrainError(f"invalid [brain] setting {name!r}")

    def get_path(name, env, default):
        override = getattr(args, name, None) or os.getenv(env)
        if override:
            return Path(override).expanduser().resolve()
        if name in entries:
            return (config.parent / Path(entries[name]).expanduser()).resolve()
        return default

    corpus = get_path("corpus", "BRAIN_CORPUS", (cwd / "notes").resolve())
    key = hashlib.sha256(os.fsencode(corpus)).hexdigest()[:16]
    default_db = (data_dir() / f"index-{key}.sqlite3").resolve()
    database = get_path("database", "BRAIN_DB", default_db)
    return Settings(corpus, database, private=database == default_db)