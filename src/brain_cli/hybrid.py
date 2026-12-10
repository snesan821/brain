"""Optional local embedding support and exact cosine retrieval."""

import heapq

from .search import RESULT_COLUMNS, result
from .settings import BrainError, model_cache_dir

MODEL = "BAAI/bge-small-en-v1.5"
DIMENSIONS = 384
BATCH_SIZE = 128


def embedding_status(db):
    total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    embedded = db.execute("SELECT count(*) FROM vectors WHERE model = ?", (MODEL,)).fetchone()[0]
    return {"model": MODEL, "embedded": embedded, "pending": total - embedded}


def load_encoder(*, model_path=None):
    try:
        import numpy
        import onnxruntime
        from fastembed import TextEmbedding
    except ImportError as error:
        raise BrainError("install the hybrid extra first: uv tool install --force 'brain-notes-cli[hybrid] @ git+https://github.com/snesan821/brain'") from error
    try:
        onnxruntime.disable_telemetry_events()
        cache = model_cache_dir()
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        kwargs = {"specific_model_path": str(model_path)} if model_path else {}
        return numpy, TextEmbedding(MODEL, threads=2, cache_dir=str(cache), **kwargs)
    except Exception as error:
        raise BrainError("could not load embedding weights; check the model cache or network") from error


def unit_vector(numpy, values):
    vector = numpy.asarray(values, dtype="<f4")
    if vector.shape != (DIMENSIONS,):
        raise BrainError("embedding model returned an unexpected vector size")
    norm = numpy.linalg.norm(vector)
    if not numpy.isfinite(norm) or norm == 0:
        raise BrainError("embedding model returned an invalid vector")
    return vector / norm


def embed(db, *, backend=None):
    status = embedding_status(db)
    if not status["pending"]:
        return {**status, "added": 0}
    numpy, encoder = backend or load_encoder()
    added = 0
    last_chunk = 0
    while True:
        rows = db.execute("""SELECT c.id, c.heading, c.text FROM chunks c
            LEFT JOIN vectors v ON v.chunk = c.id AND v.model = ?
            WHERE c.id > ? AND v.chunk IS NULL ORDER BY c.id LIMIT ?
        """, (MODEL, last_chunk, BATCH_SIZE)).fetchall()
        if not rows:
            break
        inputs = [f"{row['heading']}\n{row['text']}" for row in rows]
        try:
            values = list(encoder.passage_embed(inputs))
        except Exception as error:
            raise BrainError("could not embed Markdown passages") from error
        if len(values) != len(rows):
            raise BrainError("embedding model returned an unexpected batch size")
        db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)", (
            (row["id"], MODEL, unit_vector(numpy, value).astype("<f4", copy=False).tobytes())
            for row, value in zip(rows, values)
        ))
        added += len(rows)
        last_chunk = rows[-1]["id"]
    return {**embedding_status(db), "added": added}


def semantic(db, query, limit, *, backend=None):
    status = embedding_status(db)
    if status["pending"]:
        raise BrainError("index has unembedded passages; run brain embed for this corpus")
    if not status["embedded"] or not query.strip():
        return []
    numpy, encoder = backend or load_encoder()
    try:
        values = next(iter(encoder.query_embed(query)))
    except Exception as error:
        raise BrainError("could not embed the query") from error
    query_vector = unit_vector(numpy, values)

    def scores():
        cursor = db.execute("SELECT chunk, vector FROM vectors WHERE model = ? ORDER BY chunk", (MODEL,))
        while batch := cursor.fetchmany(512):
            matrix = numpy.frombuffer(b"".join(row["vector"] for row in batch), dtype="<f4")
            similarities = matrix.reshape(-1, DIMENSIONS) @ query_vector
            for row, similarity in zip(batch, similarities):
                yield -float(similarity), row["chunk"]

    hits = []
    for negative_score, chunk in heapq.nsmallest(limit, scores()):
        row = db.execute(f"""SELECT {RESULT_COLUMNS} FROM chunks c
            JOIN notes n ON n.id = c.note WHERE c.id = ?
        """, (chunk,)).fetchone()
        hits.append(result(row, -negative_score))
    return hits
