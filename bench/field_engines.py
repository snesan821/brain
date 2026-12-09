"""In-process and loopback adapters for the field retrieval benchmark."""

from contextlib import contextmanager
from itertools import islice
import json
import base64
import gzip
import hashlib
import ipaddress
import os
import secrets
from pathlib import Path
import socket
import sqlite3
import subprocess
import threading
import time


def batched(iterable, size):
    iterator = iter(iterable)
    while batch := tuple(islice(iterator, size)):
        yield batch


def rows(path):
    open_source = gzip.open if path.suffix == ".gz" else open
    with open_source(path, "rt", encoding="utf-8") as stream:
        yield from map(json.loads, stream)


def batches(path, *, large_string=False):
    import pyarrow as pa

    schema = pa.schema([("id", pa.int64()), ("body", pa.large_string() if large_string else pa.string())])
    for batch in batched(rows(path), 32_768):
        ids, bodies = zip(*batch)
        yield pa.record_batch([ids, bodies], schema=schema)


def sqlite_build(source, directory):
    with sqlite3.connect(directory / "index.db") as conn:
        conn.execute("CREATE VIRTUAL TABLE corpus USING fts5(body, tokenize='unicode61')")
        conn.executemany("INSERT INTO corpus(rowid, body) VALUES (?, ?)", rows(source))
        conn.execute("INSERT INTO corpus(corpus) VALUES ('optimize')")


def sqlite_open(directory):
    local = threading.local()
    uri = (directory / "index.db").as_uri() + "?mode=ro&immutable=1"

    def search(terms, k):
        if not terms:
            return []
        if not hasattr(local, "connection"):
            local.connection = sqlite3.connect(uri, uri=True)
        match = " OR ".join(terms.split())
        return [row[0] for row in local.connection.execute(
            "SELECT rowid FROM corpus WHERE corpus MATCH ? ORDER BY rank LIMIT ?", (match, k)
        )]

    return search


def bm25s_build(source, directory):
    import bm25s
    import numpy as np

    ids, texts = zip(*rows(source))
    model = bm25s.BM25(k1=1.2, b=0.75, backend="numba")
    model.index([text.split() for text in texts], show_progress=False)
    model.save(directory)
    np.save(directory / "ids.npy", np.asarray(ids))


def bm25s_open(directory):
    import bm25s
    import numpy as np

    model = bm25s.BM25.load(directory, backend="numba")
    ids = np.load(directory / "ids.npy", mmap_mode="r")

    def search(terms, k):
        if not terms:
            return []
        result = model.retrieve([terms.split()], k=min(k, len(ids)), show_progress=False)
        return [int(ids[i]) for i, score in zip(result.documents[0], result.scores[0]) if score > 0]

    return search


def tantivy_build(source, directory):
    import tantivy

    fields = tantivy.SchemaBuilder()
    fields.add_unsigned_field("id", fast=True)
    fields.add_text_field("body", tokenizer_name="words", index_option="freq")
    index = tantivy.Index(fields.build(), path=str(directory))
    index.register_tokenizer("words", tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.whitespace()).build())
    writer = index.writer(heap_size=96_000_000, num_threads=1)
    for doc_id, body in rows(source):
        doc = tantivy.Document(body=body)
        doc.add_unsigned("id", doc_id)
        writer.add_document(doc)
    writer.commit()
    writer.wait_merging_threads()


def tantivy_open(directory):
    import tantivy

    index = tantivy.Index.open(str(directory))
    index.register_tokenizer("words", tantivy.TextAnalyzerBuilder(tantivy.Tokenizer.whitespace()).build())
    searcher = index.searcher()

    def search(terms, k):
        if not terms:
            return []
        query = index.parse_query(terms, ["body"])
        hits = searcher.search(query, limit=k, count=False).hits
        return searcher.fast_field_values("id", [address for _, address in hits])

    return search


def lance_build(source, directory):
    import lancedb

    db = lancedb.connect(directory)
    table = db.create_table("corpus", data=batches(source))
    table.create_fts_index("body", stem=False, remove_stop_words=False, ascii_folding=False)


def lance_open(directory):
    import lancedb

    table = lancedb.connect(directory).open_table("corpus")

    def search(terms, k):
        if not terms:
            return []
        hits = table.search(terms, query_type="fts").select(["id", "_score"]).limit(k).to_arrow()
        return hits["id"].to_pylist()

    return search


def duckdb_connect(directory, *, read_only=False):
    import duckdb

    connection = duckdb.connect(str(directory / "index.db"), read_only=read_only,
                                config={"threads": 1})
    connection.execute("SET extension_directory = ?", [str(extension_directory())])
    return connection


def extension_directory():
    return Path(os.environ["BENCH_DUCKDB_EXTENSIONS"])


def duckdb_build(source, directory):
    with duckdb_connect(directory) as conn:
        conn.execute("LOAD fts")
        conn.execute("CREATE TABLE corpus(id BIGINT, body VARCHAR)")
        for batch in batches(source):
            conn.register("batch", batch)
            conn.execute("INSERT INTO corpus SELECT * FROM batch")
        conn.execute("PRAGMA create_fts_index('corpus', 'id', 'body', stemmer='none', "
                     "stopwords='none', lower=0, ignore='[^a-z0-9]+')")
        conn.execute("CHECKPOINT")


def duckdb_open(directory):
    conn = duckdb_connect(directory, read_only=True)
    conn.execute("LOAD fts")
    local = threading.local()

    def search(terms, k):
        if not terms:
            return []
        if not hasattr(local, "connection"):
            local.connection = conn.cursor()
            local.connection.execute("SET threads=1")
        return [row[0] for row in local.connection.execute(
            "SELECT id FROM (SELECT id, fts_main_corpus.match_bm25(id, ?, k := 1.2, "
            "b := 0.75) AS score FROM corpus) AS hits WHERE score IS NOT NULL "
            "ORDER BY score DESC LIMIT ?", [terms, k]
        ).fetchall()]

    return search


def infino_build(source, directory):
    import infino
    import pyarrow as pa

    data = iter(batches(source, large_string=True))
    first = next(data)
    conn = infino.connect(str(directory))
    table = conn.create_table("corpus", first.schema, infino.IndexSpec().fts("body"))
    table.append(pa.Table.from_batches(iter_with_first(first, data), schema=first.schema))


def iter_with_first(first, rest):
    yield first
    yield from rest


def infino_open(directory):
    import infino

    table = infino.connect(str(directory)).open_table("corpus")

    def search(terms, k):
        if not terms:
            return []
        return table.bm25_search("body", terms, k, projection=["id"])["id"].to_pylist()

    return search


def pisa_build(source, directory):
    import pyterrier_pisa as pisa

    index = pisa.PisaIndex(str(directory / "pisa"), stemmer="none", stops="none", text_field="text", threads=1)
    index.index(dict(docno=str(doc_id), text=body) for doc_id, body in rows(source))


def pisa_open(directory):
    import numpy as np
    import pyterrier_pisa as pisa
    from pyterrier_pisa import _pisathon

    index = pisa.PisaIndex(str(directory / "pisa"), stemmer="none", stops="none", text_field="text", threads=1)
    retriever = index.bm25(k1=1.2, b=0.75, query_algorithm="block_max_maxscore")

    def search(terms, k):
        if not terms:
            return []
        docnos = np.empty(k, dtype=object)
        count = _pisathon.retrieve(
            retriever._ctxt, "block_max_maxscore", [(0, terms)], k=k,
            threads=1, query_weighted=0, pretokenised=False,
            result_qidxs=np.empty(k, dtype=np.int32), result_docnos=docnos,
            result_ranks=np.empty(k, dtype=np.int32), result_scores=np.empty(k, dtype=np.float32),
        )
        return [int(docno) for docno in docnos[:count]]

    return search


def java_classes():
    import jpype
    import jpype.imports

    if not jpype.isJVMStarted():
        jpype.startJVM("-Xmx2g", "--add-modules=jdk.incubator.vector", classpath=[os.environ["BENCH_ANSERINI_JAR"]], convertStrings=True)
    return jpype.JClass


def lucene_build(source, directory):
    java = java_classes()
    analyzer = java("org.apache.lucene.analysis.core.WhitespaceAnalyzer")()
    config = java("org.apache.lucene.index.IndexWriterConfig")(analyzer)
    config.setRAMBufferSizeMB(96)
    path = java("java.nio.file.Paths").get(str(directory))
    fsdir = java("org.apache.lucene.store.FSDirectory").open(path)
    writer = java("org.apache.lucene.index.IndexWriter")(fsdir, config)
    document_type = java("org.apache.lucene.document.Document")
    field_type = java("org.apache.lucene.document.FieldType")()
    field_type.setTokenized(True)
    field_type.setIndexOptions(java("org.apache.lucene.index.IndexOptions").DOCS_AND_FREQS)
    field_type.freeze()
    id_type = java("org.apache.lucene.document.StringField")
    store_yes = java("org.apache.lucene.document.Field$Store").YES
    field = java("org.apache.lucene.document.Field")
    binary_id = java("org.apache.lucene.document.BinaryDocValuesField")
    bytes_ref = java("org.apache.lucene.util.BytesRef")
    try:
        for doc_id, body in rows(source):
            document = document_type()
            document.add(id_type("id", str(doc_id), store_yes))
            document.add(binary_id("id", bytes_ref(str(doc_id))))
            document.add(field("contents", body, field_type))
            writer.addDocument(document)
        writer.forceMerge(1)
    finally:
        writer.close()
        fsdir.close()


def lucene_open(directory):
    java = java_classes()
    analyzer = java("org.apache.lucene.analysis.core.WhitespaceAnalyzer")()
    searcher = java("io.anserini.search.SimpleSearcher")(str(directory), analyzer)
    searcher.set_bm25(1.2, 0.75)

    def search(terms, k):
        if not terms:
            return []
        return [int(hit.docid) for hit in searcher.search(terms, k)]

    return search


EMBEDDED = {
    "sqlite": (sqlite_build, sqlite_open, "sqlite3"),
    "bm25s": (bm25s_build, bm25s_open, "bm25s"),
    "tantivy": (tantivy_build, tantivy_open, "tantivy"),
    "lance": (lance_build, lance_open, "lancedb"),
    "duckdb": (duckdb_build, duckdb_open, "duckdb"),
    "infino": (infino_build, infino_open, "infino"),
    "pisa": (pisa_build, pisa_open, "pyterrier_pisa"),
    "lucene": (lucene_build, lucene_open, "jpype"),
}


SERVERS = {
    "meilisearch": ("getmeili/meilisearch:v1.60.0", 7700, "/meili_data", "/health",
                   ["-e", "MEILI_NO_ANALYTICS=true"]),
    "typesense": ("typesense/typesense:30.2", 8108, "/data", "/health",
                 ["-e", "TYPESENSE_API_KEY", "-e", "TYPESENSE_DATA_DIR=/data"]),
    "seekstorm": ("wolfgarbe/seekstorm_server:v5.2.1", 80, "/seekstorm_index", "/",
                 ["-e", "MASTER_KEY_SECRET"]),
    "qdrant": ("qdrant/qdrant:v1.20.3", 6333, "/qdrant/storage", "/readyz",
               ["-e", "QDRANT__TELEMETRY_DISABLED=true"]),
    "elastic": ("docker.elastic.co/elasticsearch/elasticsearch:9.5.7", 9200,
                "/usr/share/elasticsearch/data", "/",
                ["-e", "discovery.type=single-node", "-e", "xpack.security.enabled=false",
                 "-e", "ES_JAVA_OPTS=-Xms1g -Xmx1g"]),
    "opensearch": ("opensearchproject/opensearch:3.10.1", 9200,
                   "/usr/share/opensearch/data", "/",
                   ["-e", "discovery.type=single-node", "-e", "DISABLE_SECURITY_PLUGIN=true",
                    "-e", "DISABLE_INSTALL_DEMO_CONFIG=true", "-e", "OPENSEARCH_JAVA_OPTS=-Xms1g -Xmx1g"]),
}


class Http:
    def __init__(self, base):
        self.base = base
        self.local = threading.local()
        self.headers = {}

    def request(self, method, url, *, data=None, body=None, content_type=None, plain=False):
        import requests

        if not hasattr(self.local, "session"):
            self.local.session = requests.Session()
            self.local.session.trust_env = False
        headers = self.headers.copy()
        if content_type:
            headers["Content-Type"] = content_type
        reply = self.local.session.request(method, self.base + url, json=body, data=data,
                                           headers=headers, timeout=120)
        try:
            reply.raise_for_status()
        except requests.HTTPError as exc:
            detail = "" if url == "/api/v1/apikey" else reply.text[:500]
            raise RuntimeError(f"{method} {url}: {reply.status_code} {detail}") from exc
        return reply.text if plain else reply.json() if reply.content else None


@contextmanager
def docker_engine(engine, cpus):
    import requests

    image, port, data, health, env = SERVERS[engine]
    name = f"field-bench-{engine}-{secrets.token_hex(6)}"
    loopback = str(ipaddress.IPv4Address(socket.INADDR_LOOPBACK))
    child_env = os.environ.copy()
    auth = {}
    if engine == "typesense":
        auth["X-TYPESENSE-API-KEY"] = child_env["TYPESENSE_API_KEY"] = secrets.token_urlsafe(32)
    elif engine == "seekstorm":
        child_env["MASTER_KEY_SECRET"] = secrets.token_urlsafe(32)
        digest = hashlib.sha256(child_env["MASTER_KEY_SECRET"].encode()).digest()
        auth["apikey"] = base64.b64encode(digest).decode()
    subprocess.run(["docker", "run", "--pull", "never", "--detach", "--rm", "--name", name,
                    "--cpuset-cpus", cpus, "--log-driver", "none", "--publish", f"{loopback}::{port}",
                    "--mount", f"type=volume,dst={data}", *env, image],
                   check=True, stdout=subprocess.DEVNULL, env=child_env)
    try:
        host = subprocess.check_output(["docker", "port", name, str(port)], text=True).strip()
        client = Http(f"http://{host}")
        deadline = time.monotonic() + 120
        while True:
            try:
                client.request("GET", health, plain=True)
                break
            except (requests.ConnectionError, RuntimeError):
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"{engine} did not become healthy")
                time.sleep(0.5)
        client.headers.update(auth)
        yield client, (name, data)
    finally:
        subprocess.run(["docker", "stop", name], check=True, stdout=subprocess.DEVNULL)


def meili_wait(client, uid):
    deadline = time.monotonic() + 900
    while True:
        task = client.request("GET", f"/tasks/{uid}")
        if task["status"] == "succeeded":
            return
        if task["status"] in ("failed", "canceled") or time.monotonic() >= deadline:
            raise RuntimeError(f"Meilisearch task {uid}: {task}")
        time.sleep(0.2)


def meili_build(source, client):
    reply = client.request("PATCH", "/indexes/corpus/settings", body={
        "searchableAttributes": ["body"], "displayedAttributes": ["id"],
        "typoTolerance": {"enabled": False}, "prefixSearch": "disabled",
    })
    meili_wait(client, reply["taskUid"])
    for batch in batched(rows(source), 40_000):
        reply = client.request("POST", "/indexes/corpus/documents?primaryKey=id",
                               body=[{"id": doc_id, "body": body} for doc_id, body in batch])
    meili_wait(client, reply["taskUid"])
    total = client.request("GET", "/indexes/corpus/stats")["numberOfDocuments"]
    if total != sum(map(len, batched(rows(source), 40_000))):
        raise RuntimeError(f"Meilisearch indexed only {total} documents")


def meili_search(client, terms, k):
    if not terms:
        return []
    reply = client.request("POST", "/indexes/corpus/search", body={
        "q": terms, "limit": k, "attributesToRetrieve": ["id"], "matchingStrategy": "frequency"
    })
    return [hit["id"] for hit in reply["hits"]]


def elastic_build(source, client):
    client.request("PUT", "/corpus", body={
        "settings": {"number_of_shards": 1, "number_of_replicas": 0, "refresh_interval": "-1",
                     "queries.cache.enabled": False},
        "mappings": {"properties": {"body": {"type": "text", "analyzer": "whitespace",
                                             "index_options": "freqs"}}},
    })
    for batch in batched(rows(source), 16_384):
        body = "".join(json.dumps({"index": {"_id": str(doc_id)}}) + "\n"
                       + json.dumps({"body": text}) + "\n" for doc_id, text in batch)
        reply = client.request("POST", "/corpus/_bulk", data=body, content_type="application/x-ndjson")
        if reply["errors"]:
            raise RuntimeError(next(item for item in reply["items"] if "error" in item["index"]))
    client.request("POST", "/corpus/_refresh")
    client.request("POST", "/corpus/_forcemerge?max_num_segments=1")


def elastic_search(client, terms, k):
    if not terms:
        return []
    reply = client.request("POST", "/corpus/_search?request_cache=false", body={
        "size": k, "query": {"match": {"body": terms}}, "_source": False, "track_total_hits": False
    })
    return [int(hit["_id"]) for hit in reply["hits"]["hits"]]


def typesense_build(source, client):
    client.request("POST", "/collections", body={
        "name": "corpus", "fields": [{"name": "body", "type": "string"}],
    })
    for batch in batched(rows(source), 16_384):
        body = "\n".join(json.dumps({"id": str(doc_id), "body": text}) for doc_id, text in batch)
        response = client.request("POST", "/collections/corpus/documents/import?action=create",
                                  data=body, content_type="text/plain", plain=True)
        error = next((row for row in map(json.loads, response.splitlines()) if not row["success"]), None)
        if error is not None:
            raise RuntimeError(f"Typesense indexing failed: {error.get('error')}")


def typesense_search(client, terms, k):
    if not terms:
        return []
    reply = client.request("POST", "/multi_search", body={"searches": [{
        "collection": "corpus", "q": terms, "query_by": "body", "num_typos": 0,
        "prefix": False, "per_page": k, "include_fields": "id", "highlight_fields": "none",
        "use_cache": False, "exhaustive_search": True,
    }]})["results"][0]
    if "error" in reply:
        raise RuntimeError(f"Typesense search failed: {reply['error']}")
    return [int(hit["document"]["id"]) for hit in reply["hits"]]


def seekstorm_build(source, client):
    response = client.request("POST", "/api/v1/apikey", plain=True, body={
        "indices_max": 1, "indices_size_max": 100_000, "documents_max": 10_000_000,
        "operations_max": 10_000_000, "rate_limit": 100_000,
    })
    response = response.strip()
    if response.startswith(('"', "{")):
        response = json.loads(response)
    client.headers["apikey"] = response if isinstance(response, str) else response["apikey"]
    client.request("POST", "/api/v1/index", body={
        "index_config": {"name": "corpus", "lexical_similarity": "Bm25f",
                         "tokenizer": "UnicodeAlphanumeric", "stemmer": "None",
                         "stop_words": "None"},
        "schema": [{"field": "body", "field_type": "Text", "index_lexical": True, "longest": True},
                   {"field": "id", "field_type": "String32", "store": True, "index_lexical": False}],
        "synonyms": [],
    })
    for batch in batched(rows(source), 16_384):
        client.request("POST", "/api/v1/index/0/doc",
                       body=[{"id": str(doc_id), "body": body} for doc_id, body in batch])
    client.request("PATCH", "/api/v1/index/0")


def seekstorm_search(client, terms, k):
    if not terms:
        return []
    response = client.request("POST", "/api/v1/index/0/query", body={
        "query_string": terms, "length": k, "result_type": "Topk",
        "return_documents": {"fields": ["id"]},
    })
    return [int(doc["id"]) for doc in response["documents"]]


def qdrant_build(source, client):
    client.request("PUT", "/collections/corpus", body={"shard_number": 1})
    for batch in batched(rows(source), 8192):
        client.request("PUT", "/collections/corpus/points?wait=true", body={"points": [
            {"id": doc, "vector": {}, "payload": {"body": text}} for doc, text in batch
        ]})
    client.request("PUT", "/collections/corpus/index?wait=true", body={
        "field_name": "body",
        "field_schema": {"type": "text", "tokenizer": "whitespace", "scoring": True},
    })


def qdrant_search(client, terms, k):
    if not terms:
        return []
    reply = client.request("POST", "/collections/corpus/points/query", body={
        "query": {"text": {"query": terms, "scoring": {"bm25": {"k": 1.2, "b": 0.75}}}},
        "using": "body", "limit": k, "with_payload": False, "with_vector": False,
    })
    return [point["id"] for point in reply["result"]["points"]]


HTTP = {
    "meilisearch": (meili_build, meili_search),
    "typesense": (typesense_build, typesense_search),
    "seekstorm": (seekstorm_build, seekstorm_search),
    "qdrant": (qdrant_build, qdrant_search),
    "elastic": (elastic_build, elastic_search),
    "opensearch": (elastic_build, elastic_search),
}
