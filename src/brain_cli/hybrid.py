"""Optional local neural matching. Every token of a passage keeps a small vector, and each word of a
query is matched to the nearest token of each passage (late interaction)."""

import os
import re
from _thread import allocate_lock  # importing threading here would slow every brain command
from functools import cache

from .search import RESULT_COLUMNS, result
from .settings import BrainError, model_cache_dir

MODEL = "mixedbread-ai/mxbai-edge-colbert-v0-32m"  # Apache 2.0
REVISION = "bb13a29ec9b1e7edd4ba8f7a0776c48b55cbad66"
DIMENSIONS = 64
QUERY, PASSAGE = 50368, 50369  # the model's [Q] and [D] marks
FILES = ("model.onnx", "tokenizer.json")
MAX_TOKENS = 512
BATCH_SIZE = 16
WORKERS = 4  # threads that compare passages with a query
BLOCK = 8192 // WORKERS  # query tokens times passages in one comparison, so that all of them stay under 17 MB
loading, matching = allocate_lock(), allocate_lock()
INSTALL_HINT = ("install the hybrid extra first: "
                "uv tool install --force 'brain-notes-cli[hybrid] @ git+https://github.com/snesan821/brain'")
PUNCTUATION = "!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~"


class ModelError(BrainError):
    """The model or its libraries are not usable here. Search by words still is."""


def embedding_status(db):
    total = db.execute("SELECT count(*) FROM chunks").fetchone()[0]
    embedded = db.execute("SELECT count(*) FROM vectors WHERE model = ?", (MODEL,)).fetchone()[0]
    return {"model": MODEL, "embedded": embedded, "pending": total - embedded}


class Encoder:
    def __init__(self, folder, threads):
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        onnxruntime.disable_telemetry_events()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.numpy = numpy
        self.model = onnxruntime.InferenceSession(f"{folder}/model.onnx", options, providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(f"{folder}/tokenizer.json")
        self.skipped = [self.tokenizer.encode(mark, add_special_tokens=False).ids[0] for mark in PUNCTUATION]

    def tokens(self, text, mark):
        """Token ids with the model's query or passage mark, and each token's place in the text."""
        encoded = self.tokenizer.encode(text.lower())
        first, *ids, last = encoded.ids[:MAX_TOKENS - 2] + encoded.ids[-1:] if len(encoded.ids) > MAX_TOKENS - 1 else encoded.ids
        return [first, mark, *ids, last], [(0, 0), (0, 0), *encoded.offsets[1:len(ids) + 1], (0, 0)]

    def vectors(self, batch):
        """One matrix of unit vectors per token list, padded together."""
        numpy = self.numpy
        ids = numpy.zeros((len(batch), max(map(len, batch))), dtype="int64")
        mask = numpy.zeros_like(ids)
        for row, tokens in enumerate(batch):
            ids[row, :len(tokens)], mask[row, :len(tokens)] = tokens, 1
        output, = self.model.run(None, {"input_ids": ids, "attention_mask": mask})
        for row, tokens in enumerate(batch):
            matrix = output[row, :len(tokens)]
            yield matrix / numpy.maximum(numpy.linalg.norm(matrix, axis=1, keepdims=True), 1e-9)

    def passages(self, texts):
        """Vectors of each text without punctuation, in bytes: 64 whole numbers from -127 to 127 per token."""
        numpy = self.numpy
        batch = [self.tokens(text, PASSAGE)[0] for text in texts]
        for tokens, matrix in zip(batch, self.vectors(batch)):
            yield numpy.rint(matrix[~numpy.isin(tokens, self.skipped)] * 127).astype("int8").tobytes()


def snapshot():
    """The folder that holds the installed model."""
    return model_cache_dir() / f"models--{MODEL.replace('/', '--')}/snapshots/{REVISION}"


def installed():
    return all((snapshot() / name).is_file() for name in FILES)


def load_encoder(folder=None, *, install=False):
    """The model, loaded once per process. A second caller waits for the first.

    Only install=True, which brain embed passes, may use the network. Everything else needs the installed model.
    """
    with loading:
        if folder is None:
            if install and not installed():
                download()
            folder = snapshot()
        return _load(folder)


def download():
    try:
        from huggingface_hub import snapshot_download  # only here: this import takes 0.4 s
    except ImportError as error:
        raise ModelError(INSTALL_HINT) from error
    models = model_cache_dir()
    models.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        snapshot_download(MODEL, revision=REVISION, cache_dir=models, allow_patterns=list(FILES), token=False)
    except Exception as error:
        raise ModelError("could not download the model; check the network") from error


def preload():
    """Load the installed model ahead of the first search. Without one there is nothing to do."""
    try:
        load_encoder()
    except ModelError:
        pass


@cache
def _load(folder):
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # match() multiplies small blocks, where more threads only wait
    try:
        import numpy  # noqa: F401
        import onnxruntime  # noqa: F401
        import tokenizers  # noqa: F401
    except ImportError as error:
        raise ModelError(INSTALL_HINT) from error
    if not all(os.path.isfile(os.path.join(folder, name)) for name in FILES):
        raise ModelError("the model is not installed; run brain embed to download it")
    try:
        return Encoder(folder, threads=4)
    except Exception as error:
        raise ModelError("could not load the model; check the model cache") from error


def embed(db, *, encoder=None, install=False):
    """Compute the missing vectors. install lets it download the model, also when all vectors are there."""
    status = embedding_status(db)
    if not status["pending"] and (not install or encoder or not status["embedded"] or installed()):
        return {**status, "added": 0}
    encoder = encoder or load_encoder(install=install)
    # Passages of similar length share a batch, so little of it is padding.
    pending = [row[0] for row in db.execute("""SELECT c.id FROM chunks c
        LEFT JOIN vectors v ON v.chunk = c.id AND v.model = ?
        WHERE v.chunk IS NULL ORDER BY length(c.text), c.id""", (MODEL,))]
    for start in range(0, len(pending), BATCH_SIZE):
        chunks = pending[start:start + BATCH_SIZE]
        texts = [db.execute("SELECT trim(heading || char(10) || text, char(10)) FROM chunks WHERE id = ?", (chunk,)).fetchone()[0]
                 for chunk in chunks]
        try:
            matrices = list(encoder.passages(texts))
        except Exception as error:
            raise BrainError("could not embed Markdown passages") from error
        db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)",
                       ((chunk, MODEL, matrix) for chunk, matrix in zip(chunks, matrices)))
    return {**embedding_status(db), "added": len(pending)}


def match(db, query, limit, *, encoder=None, weigh=None, within=None):
    """The passages nearest to a query as {chunk: score}, scaled from 0 for the worst passage to 1 for the best.

    weigh gives each word of the query its weight; without it all count the same. within limits the answer to a set
    of passages. One search runs at a time, so parallel requests do not multiply its memory.
    """
    encoder = encoder or load_encoder()
    numpy = encoder.numpy
    tokens, places = encoder.tokens(query, QUERY)
    try:
        question = next(encoder.vectors([tokens]))
    except Exception as error:
        raise ModelError("the model could not read the query") from error
    weights = numpy.ones(len(tokens), dtype="float32")
    if weigh:
        for word in re.finditer(r"\w+", query.lower()):
            inside = [i for i, (start, end) in enumerate(places) if start < word.end() and end > word.start()]
            weights[inside] = weigh(word.group())
    weights[numpy.isin(tokens, encoder.skipped)] = 0
    question = (question.astype("float32") * (weights / (weights.sum() or 1))[:, None])[weights > 0]
    chunks, scores = [], []
    size = max(1, min(128 // WORKERS, BLOCK // max(1, len(question))))

    def compare(rows):
        matrix = numpy.frombuffer(b"".join(row["vector"] for row in rows), dtype="int8").reshape(-1, DIMENSIONS)
        starts = numpy.cumsum([0] + [len(row["vector"]) // DIMENSIONS for row in rows[:-1]])
        near = question @ matrix.astype("float32").T
        return numpy.maximum.reduceat(near, starts, axis=1).sum(axis=0)

    from concurrent.futures import ThreadPoolExecutor  # imported here so that other commands start faster

    with matching, ThreadPoolExecutor(WORKERS) as pool:
        cursor = db.execute("SELECT chunk, vector FROM vectors WHERE model = ? ORDER BY chunk", (MODEL,))
        running = []
        while rows := cursor.fetchmany(size):
            chunks.extend(row["chunk"] for row in rows)
            running.append(pool.submit(compare, rows))
            if len(running) > WORKERS:  # read no further ahead than the threads can take
                scores.append(running.pop(0).result())
        scores.extend(part.result() for part in running)
    scores = numpy.concatenate(scores)
    worst, order = scores.min(), numpy.argsort(-scores, kind="stable")
    if within is not None:
        order = [i for i in order if chunks[i] in within]
    spread = float(scores[order[0]] - worst) or 1.0 if len(order) else 1.0
    return {chunks[i]: float(scores[i] - worst) / spread for i in order[:limit]}


def semantic(db, query, limit, *, encoder=None):
    status = embedding_status(db)
    if status["pending"]:
        raise BrainError("index has unembedded passages; run brain embed for this corpus")
    if not status["embedded"] or not query.strip():
        return []
    hits = []
    for chunk, score in match(db, query, limit, encoder=encoder).items():
        row = db.execute(f"""SELECT {RESULT_COLUMNS} FROM chunks c
            JOIN notes n ON n.id = c.note WHERE c.id = ?
        """, (chunk,)).fetchone()
        hits.append(result(row, score))
    return hits
