"""Command payloads shared by the CLI and the MCP server, so both return the same JSON."""

from pathlib import Path

from . import hybrid, search, store
from .settings import BrainError, read_layer, resolve, resolve_settings, toml_string, user_config_path


def find(settings, query, limit=None, use_hybrid=None, *, use_memory=False):
    limit = settings.search_limit if limit is None else limit
    use_hybrid = settings.hybrid if use_hybrid is None else use_hybrid
    with store.database(settings) as db:
        if use_memory:
            from . import memory

            return {"query": query, "mode": "memory", "hits": memory.retrieve(db, query, limit, settings.weights)}
        if use_hybrid:
            pool = max(64, limit * 3)
            lexical_hits = search.lexical(db, query, pool, weights=settings.weights)
            semantic_hits = hybrid.semantic(db, query, pool)
            hits = search.fuse(lexical_hits, semantic_hits, limit)
        else:
            hits = search.lexical(db, query, limit, weights=settings.weights)
    return {"query": query, "mode": "hybrid" if use_hybrid else "bm25", "hits": hits}


def ask(settings, query, limit=8):
    with store.database(settings) as db:
        hits = search.lexical(db, query, limit, weights=settings.weights)
    latest = max((hit for hit in hits if hit["date"]), key=lambda hit: hit["date"], default=None)
    return {"query": query, "hits": hits, "latest": latest}


def why(settings, query, limit=10):
    with store.database(settings) as db:
        hits = search.lexical(db, query, limit, decisions_first=True, weights=settings.weights)
    return {"query": query, "hits": hits}


def recent(settings, query=None, days=30, limit=20):
    with store.database(settings) as db:
        since, through, hits = search.recent(db, query, days, limit)
    return {"query": query, "since": since, "through": through, "hits": hits}


def stats(settings):
    with store.database(settings) as db:
        return {**store.stats(db), "embeddings": hybrid.embedding_status(db)}


def embed(settings, install=False):
    """Compute missing vectors. install lets it download the model first."""
    with store.database(settings, write=True) as db:
        return hybrid.embed(db, install=install)


def index(settings, rebuild=False):
    return store.index(settings, rebuild=rebuild)


def config(settings):
    project, user = settings.files
    return {
        "files": {"project": project, "user": user},
        "settings": [dict(entry) for entry in settings.report],
        "imports": [dict(entry) for entry in settings.imports],
    }


def init(args, directory):
    """Create the notes folder if needed, point the user config at it, and index it."""
    target = Path.cwd() / Path(directory).expanduser()
    created_corpus = False
    if not target.exists():
        target.mkdir(parents=True)
        created_corpus = True
    elif not target.is_dir():
        raise BrainError(f"{target} exists and is not a folder")
    target = resolve(target)
    path = user_config_path()
    created_config = False
    if path.is_file():
        path = resolve(path)
        current = read_layer(path)[0].get("brain.corpus")
        if current is None or resolve(path.parent / Path(current).expanduser()) != target:
            raise BrainError(f"user config {path} already exists; set corpus under [brain] there instead")
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        contents = ("# brain user settings. Run brain config to see every setting and where it comes from.\n"
                    f"[brain]\ncorpus = {toml_string(str(target))}\n")
        try:
            with path.open("x", encoding="utf-8") as config_file:
                config_file.write(contents)
        except FileExistsError:
            raise BrainError(f"user config {path} appeared while writing it; run brain init again") from None
        path = resolve(path)
        created_config = True
    settings = resolve_settings(args, {"brain.corpus": (str(target), "init")})
    counts = store.index(settings)
    return {"corpus": str(target), "config": str(path), "created_corpus": created_corpus,
            "created_config": created_config, "index": counts}
