"""Hybrid ranking for dated conversational notes."""

import re
from collections import defaultdict
from datetime import date
from math import exp
from pathlib import Path

from .query_unicode import words

RERANKER = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANKER_REVISION = "a09144355adeed5f58c8ed011d209bf8ee5a1fec"
RERANKER_FILES = ["*.json", "vocab.txt", "onnx/model.onnx"]
CANDIDATES = 200
DENSE_WEIGHT = 0.7
RERANK_WEIGHT = 0.5
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
QUESTION_WORDS = set(
    "a about am an and are as at be been can could did do does for from had has have how i "
    "in is it me my of on or our should that the their them there they this to was we were what "
    "when where which who whom whose why will with would you your".split()
)
PAST_REFERENCE = re.compile(
    r"\b(?:latest|most recent(?:ly)?|last (?:time|said|mentioned|told)|currently|as of now)\b", re.I
)
DATE_REFERENCE = re.compile(r"\b([12]\d{3})(?:-(\d{2})(?:-(\d{2}))?)?\b")
MONTHS = {
    name: index for index, name in enumerate(
        "january february march april may june july august september october november december".split(), 1
    )
}
MONTH_REFERENCE = re.compile(
    r"\b(?:in|during|on) (" + "|".join(MONTHS) + r")\b", re.I
)
NUMBERS = {word: number for number, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split()
)}
RELATIVE_REFERENCE = re.compile(
    r"\b(?:last|past|previous) (?:(\d+|" + "|".join(NUMBERS) + r") )?(day|week|month|year)s?\b", re.I
)
DAYS_PER_UNIT = {"day": 1, "week": 7, "month": 31, "year": 366}
PROPER_WORD = re.compile(r"\b[A-Z][a-z]{2,}\b")
QUERY_ANCHORS = frozenset(("no", "never", "not", "first", "last", "latest", "before", "after"))


def rewrite(query):
    """Strip common question scaffolding while keeping entities and time terms."""
    terms = [word for word in words(query) if word.lower() not in QUESTION_WORDS]
    return " ".join(terms) or query


def focus_query(query, backend):
    """Use query embeddings to drop terms whose removal least affects the meaning."""
    terms = rewrite(query).split()
    if len(terms) < 5:
        return " ".join(terms)
    candidates = [index for index, term in enumerate(terms[:16])
                  if term.islower() and not term.isnumeric() and term not in QUERY_ANCHORS]
    if not candidates:
        return " ".join(terms)
    numpy, model = backend
    variants = [" ".join(terms[:index] + terms[index + 1:]) for index in candidates]
    vectors = numpy.asarray(list(model.query_embed([query, *variants])))
    similarities = vectors[1:] @ vectors[0]
    return variants[int(numpy.argmax(similarities))]


def scale(scores):
    if not scores:
        return {}
    floor, ceiling = min(scores.values()), max(scores.values())
    if floor == ceiling:
        return dict.fromkeys(scores, 1.0)
    return {key: (value - floor) / (ceiling - floor) for key, value in scores.items()}


def date_bonus(stamp, dates, months, as_of, days_back):
    if not stamp:
        return 0.0
    for year, month, day in dates:
        if stamp.year == int(year) and (not month or stamp.month == int(month)) and (
            not day or stamp.day == int(day)
        ):
            return 0.12
    if stamp.month in months:
        return 0.08
    if as_of:
        days_ago = (as_of - stamp).days
        if days_back is not None:
            return 0.15 if 0 <= days_ago <= days_back else 0.0
        if days_ago >= 0:
            return 0.08 / (1 + days_ago / 90)
    return 0.0


def merge(lexical, dense, query, *, as_of=None, dates=None, dense_weight=DENSE_WEIGHT):
    """Fuse scores per passage, retaining alternate evidence in each note."""
    hits = {}
    components = []
    for source in (lexical, dense):
        scores = {}
        for hit in source:
            key = hit["file"], hit["line"]
            hits[key], scores[key] = hit, hit["score"]
        components.append(scale(scores))
    lexical_scores, dense_scores = components
    entities = {word.lower() for word in PROPER_WORD.findall(query) if word.lower() not in QUESTION_WORDS}
    date_targets = DATE_REFERENCE.findall(query)
    month_targets = {MONTHS[match.lower()] for match in MONTH_REFERENCE.findall(query)}
    relative = RELATIVE_REFERENCE.search(query)
    days_back = None
    if relative:
        amount, unit = relative.groups()
        amount = (amount or "one").lower()
        count = int(amount) if amount.isdecimal() and len(amount) <= 4 else NUMBERS.get(amount, 1)
        days_back = count * DAYS_PER_UNIT[unit.lower()]
    reference = as_of if relative or PAST_REFERENCE.search(query) else None
    files = defaultdict(list)
    for (file, line), hit in hits.items():
        stamp = dates.get(file) if dates is not None else hit["date"]
        if isinstance(stamp, str):
            stamp = date.fromisoformat(stamp)
        entity_matches = len(entities.intersection(word.lower() for word in words(hit["text"]))) if entities else 0
        lexical_score = lexical_scores.get((file, line), 0.0)
        dense_score = dense_scores.get((file, line), 0.0)
        score = ((1 - dense_weight) * lexical_score + dense_weight * dense_score
                 + 0.025 * min(entity_matches, 3)
                 + date_bonus(stamp, date_targets, month_targets, reference, days_back))
        files[file].append(dict(hit, score=score))
    for passages in files.values():
        passages.sort(key=lambda hit: (-hit["score"], hit["line"]))
    return sorted(files.values(), key=lambda passages: (-passages[0]["score"], passages[0]["file"]))


def install_reranker():
    """Download the reranker. python -m brain_cli.memory runs this, and nothing else here uses the network."""
    from huggingface_hub import snapshot_download

    from .settings import model_cache_dir

    return snapshot_download(RERANKER, revision=RERANKER_REVISION, cache_dir=model_cache_dir(), token=False,
                             allow_patterns=RERANKER_FILES, ignore_patterns=["onnx/*.json"])


def load_reranker(*, model_path=None):
    from .settings import BrainError, model_cache_dir

    folder = model_path or model_cache_dir() / f"models--{RERANKER.replace('/', '--')}/snapshots/{RERANKER_REVISION}"
    try:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
    except ImportError as error:
        raise BrainError("install the rerank extra first: uv tool install --force "
                         "'brain-notes-cli[hybrid,rerank] @ git+https://github.com/snesan821/brain'") from error
    if not (Path(folder) / "onnx/model.onnx").is_file():
        raise BrainError("the reranker is not installed; run python -m brain_cli.memory to download it")
    try:
        return TextCrossEncoder(RERANKER, threads=2, cache_dir=str(model_cache_dir()), specific_model_path=str(folder))
    except Exception as error:
        raise BrainError("could not load the reranker; check the model cache") from error


def rerank(groups, query, model, *, depth=24, passages=2, weight=RERANK_WEIGHT, contexts=None,
           windows=None, context_weight=1.0, temperature=None):
    """Use a local cross encoder on the evidence spans of the top candidate notes."""
    candidates = [hit for group in groups[:depth] for hit in group[:passages]]
    if not candidates:
        return []
    plain = [f"{hit['heading']}\n{hit['text']}" for hit in candidates]
    texts = plain
    if windows:
        texts = [
            f"{hit['heading']}\n" + windows.get(hit["file"], {}).get(hit["line"], hit["text"])
            for hit in candidates
        ]
    if contexts:
        texts = [f"{text}\n{contexts.get(hit['file'], '')}" for hit, text in zip(candidates, texts, strict=True)]
    keys = [(hit["file"], hit["line"]) for hit in candidates]

    def relevance(passages):
        logits = dict(zip(keys, map(float, model.rerank(query, passages, batch_size=8)), strict=True))
        if temperature is None:
            return scale(logits)
        return {key: 1 / (1 + exp(-max(-40, min(40, logit / temperature))))
                for key, logit in logits.items()}

    scores = relevance(texts)
    if texts is not plain and context_weight < 1:
        local = relevance(plain)
        scores = {key: context_weight * score + (1 - context_weight) * local[key]
                  for key, score in scores.items()}
    best = {}
    for hit in candidates:
        file, line = hit["file"], hit["line"]
        score = (1 - weight) * hit["score"] + weight * scores[file, line]
        if file not in best or score > best[file]["score"]:
            best[file] = dict(hit, score=score)
    ranked = sorted(best.values(), key=lambda hit: (-hit["score"], hit["file"], hit["line"]))
    tail = [group[0] for group in groups[depth:]]
    if tail and tail[0]["score"] > ranked[-1]["score"]:
        factor = ranked[-1]["score"] / tail[0]["score"]
        tail = [dict(hit, score=hit["score"] * factor) for hit in tail]
    return ranked + tail


def retrieve(db, query, limit, weights, *, as_of=None):
    from . import hybrid, search

    if not query.strip():
        return []
    depth = max(CANDIDATES, limit * 3)
    lexical = search.lexical(db, rewrite(query), depth, weights=weights)
    dense = hybrid.semantic(db, query, depth)
    groups = merge(lexical, dense, query, as_of=as_of or date.today())
    return rerank(groups, query, load_reranker())[:limit] if groups else []


if __name__ == "__main__":
    print(install_reranker())
