"""Recall ranks by words, meaning, dates, speakers and neighbors. A small stand-in replaces the model."""

import re
import sqlite3
import sys
import threading
import tracemalloc
import types

import pytest

from brain_cli import hybrid, recall, search, store
from brain_cli.settings import BrainError, Settings, model_cache_dir


class Encoder:
    """One vector per word, equal for words in the same group, so "vessel" is near "boat"."""

    skipped = ()
    groups = {"vessel": "boat", "purchased": "bought"}

    def __init__(self, numpy):
        self.numpy = numpy
        self.places = {}

    def tokens(self, text, mark):
        found = list(re.finditer(r"\w+", text.lower()))
        return [self.groups.get(word.group(), word.group()) for word in found], [word.span() for word in found]

    def vectors(self, batch):
        for words in batch:
            matrix = self.numpy.zeros((len(words), hybrid.DIMENSIONS), dtype="float32")
            for row, word in enumerate(words):
                matrix[row, self.places.setdefault(word, len(self.places))] = 1
            yield matrix

    def passages(self, texts):
        for matrix in self.vectors([self.tokens(text, None)[0] for text in texts]):
            yield (matrix * 127).astype("int8").tobytes()


@pytest.fixture
def notes(tmp_path):
    corpus = tmp_path / "notes"
    corpus.mkdir()
    settings = Settings(corpus, tmp_path / "index.sqlite3")

    def build(text):
        (corpus / "2026-05-01.md").write_text(text, encoding="utf-8")
        store.index(settings)
        return settings
    return build


def texts(ranked, db):
    return [db.execute("SELECT text FROM chunks WHERE id = ?", (chunk,)).fetchone()[0] for chunk, _ in ranked]


def test_meaning_finds_a_passage_that_shares_no_word(notes):
    encoder = Encoder(pytest.importorskip("numpy"))
    settings = notes("we bought a boat\n\nthe garden needs rain\n\nbread is out\n")
    with store.database(settings, write=True) as db:
        assert recall.rank(db, "vessel purchased") == []
        with pytest.raises(BrainError, match="unembedded"):
            hybrid.semantic(db, "vessel", 5, encoder=encoder)
        assert hybrid.embed(db, encoder=encoder)["added"] == 3
        assert hybrid.embed(db, encoder=encoder)["added"] == 0
        assert texts(recall.rank(db, "vessel purchased", encoder=encoder), db)[0] == "we bought a boat"
        assert hybrid.semantic(db, "vessel", 1, encoder=encoder)[0]["cite"] == "2026-05-01.md:1"
        db.execute("DELETE FROM vectors WHERE chunk = 1")  # as if the first passage were new
        assert texts(recall.rank(db, "boat", encoder=encoder), db)[0] == "we bought a boat"


def test_what_the_user_or_a_named_person_said_ranks_first(notes):
    settings = notes("assistant: the kiln runs hot\n\nuser: the kiln runs hot\n\nassistant: noted\n")
    with store.database(settings) as db:
        assert texts(recall.rank(db, "kiln"), db)[0].startswith("user:")
    settings = notes("Ada: the kiln runs hot\n\nLin: the kiln runs hot\n")
    with store.database(settings) as db:
        assert texts(recall.rank(db, "What did Lin say about the kiln?"), db)[0].startswith("Lin:")


def test_a_short_reply_gains_from_the_question_before_it(notes):
    settings = notes("rain again\n\nwhich glaze did the kiln crack?\n\nthe green one\n\nbread is out\n")
    with store.database(settings) as db:
        assert texts(recall.rank(db, "green bread glaze kiln crack"), db)[:2] == [
            "which glaze did the kiln crack?", "the green one"]


def test_find_and_recall_share_the_result_shape(notes):
    settings = notes("the kiln runs hot\n")
    with store.database(settings) as db:
        assert recall.recall(db, "kiln")[0].keys() == search.lexical(db, "kiln", 1)[0].keys()
        with pytest.raises(BrainError, match="is not a day like"):
            recall.recall(db, "kiln", since="spring")


# Made-up keys of several shapes, in pieces so that this file holds none.
KEYS = ["AK" + "IA" + "QWERTYUIOPASDFGH", "gh" + "p_" + "aB3" * 12, "s" + "k-ant-" + "Zz9_" * 8,
        "xo" + "xb-" + "1234567890-abcdef", "gl" + "pat-" + "x1Y2" * 6]


def put(settings, change, *values):
    """Change the index behind Brain's back and leave it marked as current."""
    with sqlite3.connect(settings.database) as db:
        db.execute(change, values)
        db.execute("INSERT OR REPLACE INTO meta VALUES ('redaction', ?)", (store.REDACTION_VERSION,))
    db.close()


@pytest.mark.parametrize("key", KEYS)
def test_no_part_of_an_answer_shows_a_key_from_an_put(notes, key):
    settings = notes("# plans\n\nthe kiln KEY\n\nThanks, KEY Vale\n\nThanks, KEY Vale\n\nThanks, KEY Vale\n")
    for column in ("text", "heading"):
        put(settings, f"UPDATE chunks SET {column} = replace(replace({column}, 'KEY', ?), 'plans', ?)", key, key)
    put(settings, "UPDATE notes SET path = ?", f"{key}.md")
    with store.database(settings) as db:
        session = recall.Session()
        first = session.answer(db, "unrelated words")
        found = session.answer(db, "kiln")
        cite = re.search(r"\[(\S+:\d+) ", found).group(1)
        opened = session.answer(db, "", open=[cite])
    assert "the kiln [redacted]" in found and "the kiln [redacted]" in opened
    assert key not in first + found + opened


def test_a_sign_off_is_a_name_and_not_a_code(notes):
    settings = notes("Thanks, Robin Vale\n\nThanks, Robin Vale\n\nThanks, Robin Vale\n")
    with store.database(settings) as db:
        assert recall.signer(db) == "Robin Vale"
    put(settings, "UPDATE chunks SET text = 'Thanks, ' || ?", "Q7hX2 Zp_99aLm")
    with store.database(settings) as db:
        assert recall.signer(db) is None


def test_a_key_block_cut_into_passages_by_an_old_release_stays_hidden(notes):
    data = [f"{number:02}" + "Qk9" * 20 for number in range(27)]
    lines = ["-----BEGIN " + "PRIVATE KEY-----", *data, "c2hvcnQ=", "-----END " + "PRIVATE KEY-----", "the kiln is hot"]
    settings = notes("\n\n".join(["one", "two", "three"]) + "\n")
    for line, part in enumerate((lines[:15], lines[15:28], lines[28:]), 1):
        put(settings, "UPDATE chunks SET text = ? WHERE id = ?", "\n".join(part), line)
    with sqlite3.connect(settings.database) as db:
        db.execute("DELETE FROM meta WHERE key = 'redaction'")
    db.close()
    try:
        with store.database(settings) as db:
            text = recall.Session().answer(db, "kiln", open=["2026-05-01.md:3"])
    except BrainError as refused:
        assert "run brain index" in str(refused)
        return
    assert "the kiln is hot" in text and "Qk9" not in text and "c2hv" not in text


def test_a_passage_that_changed_is_sent_again(notes):
    session = recall.Session()
    settings = notes("the kiln runs hot\n")
    with store.database(settings) as db:
        assert "runs hot" in session.answer(db, "kiln")
        assert "runs hot" not in session.answer(db, "kiln")
    notes("the kiln was sold\n")
    with store.database(settings) as db:
        assert "was sold" in session.answer(db, "kiln")
        assert session.answer(db, "kiln") == "(Also matching, shown earlier: 2026-05-01.md:1)"


def test_a_period_is_chosen_before_the_best_candidates(notes, monkeypatch):
    monkeypatch.setattr(recall, "POOL", 5)
    settings = notes("\n\n".join(["2020-01-01 kiln kiln"] * 9 + ["2025-03-04 the big old kiln stood outside, unused"]) + "\n")
    with store.database(settings) as db:
        assert [hit["date"] for hit in recall.recall(db, "kiln", since="2025-01-01")] == ["2025-03-04"]
        assert [hit["date"] for hit in recall.recall(db, "kiln", until="2024-01-01")] == ["2020-01-01"] * 5


def test_a_period_is_chosen_before_the_best_vectors(notes, monkeypatch):
    encoder = Encoder(pytest.importorskip("numpy"))
    monkeypatch.setattr(recall, "POOL", 5)
    settings = notes("\n\n".join(["2020-01-01 boat"] * 9 + ["2020-01-02 rain", "2025-03-04 one long boat here"]) + "\n")
    with store.database(settings, write=True) as db:
        hybrid.embed(db, encoder=encoder)
        ranked = recall.rank(db, "vessel", since="2025-01-01", encoder=encoder)
        assert texts(ranked, db) == ["2025-03-04 one long boat here"] and ranked[0][1] > 0
        assert recall.rank(db, "vessel", since="2026-01-01", encoder=encoder) == []


def test_opened_passages_share_the_size_limit_but_not_the_period(notes):
    settings = notes("\n\n".join(f"2020-01-{day:02} kiln {'x' * 1500}" for day in range(1, 31)) + "\n")
    cites = [f"2026-05-01.md:{line}" for line in range(5, 60, 6)]
    with store.database(settings) as db:
        text = recall.Session().answer(db, "kiln", open=cites, since="2024-01-01")
    blocks = [line for line in text.splitlines() if line.startswith("[")]
    assert sum(len(block.partition("] ")[2]) for block in blocks) <= recall.ROOM
    assert [block[1:].split()[0] for block in blocks] == cites[:7]  # asked for by place, so the cited ones come first
    assert f"(Left out to stay within the size limit: {', '.join(cites[7:])})" in text


def test_a_single_huge_passage_is_cut_at_the_size_limit(notes):
    settings = notes("kiln\n")
    put(settings, "UPDATE chunks SET text = 'kiln ' || ?", "y" * 50_000)
    with store.database(settings) as db:
        for text in (recall.Session().answer(db, "kiln"), recall.Session().answer(db, "", open=["2026-05-01.md:1"])):
            assert text.count("y") < recall.ROOM < len(text) < recall.ROOM + 300
            assert "cut" in text


@pytest.fixture
def libraries(monkeypatch):
    """Stand-ins for the model's libraries. Returns what was downloaded."""
    downloads = []

    def snapshot_download(*args, **options):
        downloads.append(args)
        folder = hybrid.snapshot()
        folder.mkdir(parents=True)
        for name in hybrid.FILES:
            (folder / name).touch()

    for name in ("onnxruntime", "tokenizers"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    if "numpy" not in sys.modules:
        monkeypatch.setitem(sys.modules, "numpy", types.ModuleType("numpy"))
    hub = types.ModuleType("huggingface_hub")
    hub.snapshot_download = snapshot_download
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setattr(hybrid, "Encoder", lambda folder, threads: str(folder))
    hybrid._load.cache_clear()
    yield downloads
    hybrid._load.cache_clear()


def test_only_brain_embed_downloads_the_model(notes, libraries):
    from brain_cli import commands, mcp_server

    with pytest.raises(hybrid.ModelError, match="run brain embed"):
        hybrid.load_encoder()
    settings = notes("the kiln runs hot\n")
    put(settings, "INSERT INTO vectors SELECT id, ?, x'00' FROM chunks", hybrid.MODEL)
    with pytest.raises(hybrid.ModelError):
        commands.find(settings, "kiln", use_hybrid=True)
    mcp_server.sync(settings)
    assert libraries == []
    put(settings, "INSERT OR REPLACE INTO vectors SELECT id, ?, x'00' FROM chunks", hybrid.MODEL)
    commands.embed(settings, install=True)  # nothing is pending, but the weights are gone from the cache
    assert len(libraries) == 1
    commands.embed(settings, install=True)
    assert len(libraries) == 1 and hybrid.load_encoder() == str(hybrid.snapshot())
    assert str(hybrid.snapshot()).startswith(str(model_cache_dir()))


@pytest.mark.parametrize("missing", ["weights", "libraries", "vectors"])
def test_recall_works_on_words_alone_and_says_so_once(notes, libraries, monkeypatch, missing):
    settings = notes("the kiln runs hot\n\nbread is out\n")
    if missing != "vectors":
        put(settings, "INSERT INTO vectors SELECT id, ?, x'00' FROM chunks", hybrid.MODEL)
    if missing == "libraries":
        monkeypatch.setitem(sys.modules, "onnxruntime", None)
    session = recall.Session()
    with store.database(settings) as db:
        first, second = session.answer(db, "kiln"), session.answer(db, "bread")
    assert first.startswith("(Matched by words only: ") and "the kiln runs hot" in first
    assert second == "[2026-05-01.md:3 2026-05-01] bread is out" and libraries == []


@pytest.mark.parametrize("tools, loads", [(("stats",), 0), (("search", "stats"), 0), (("recall", "stats"), 1)])
def test_the_model_is_loaded_early_only_for_a_server_that_uses_it(notes, monkeypatch, tools, loads):
    from dataclasses import replace

    from brain_cli import mcp_server

    settings = notes("the kiln runs hot\n")
    put(settings, "INSERT INTO vectors SELECT id, ?, x'00' FROM chunks", hybrid.MODEL)
    called = threading.Event()
    monkeypatch.setattr(hybrid, "load_encoder", lambda *_, **__: called.set())
    mcp_server.Brain(replace(settings, tools=tools, index_on_start=False)).index_on_start()
    assert called.wait(2 if loads else 0.3) is bool(loads)


def test_matching_long_texts_stays_within_a_fixed_amount_of_memory(notes):
    numpy = pytest.importorskip("numpy")
    settings = notes("one\n")
    long = numpy.ones((512, hybrid.DIMENSIONS), dtype="int8").tobytes()
    encoder = Encoder(numpy)
    encoder.tokens = lambda text, mark: (["word"] * 512, [(0, 4)] * 512)
    with sqlite3.connect(settings.database) as db:
        db.execute("DELETE FROM vectors")
        db.executemany("INSERT INTO chunks VALUES (?, 1, ?, ?, '', NULL, 0, 'x')", ((i, i, i) for i in range(2, 601)))
        db.executemany("INSERT INTO vectors VALUES (?, ?, ?)", ((i, hybrid.MODEL, long) for i in range(1, 601)))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('redaction', ?)", (store.REDACTION_VERSION,))
    db.close()

    def search_once():
        with store.database(settings) as db:
            assert len(hybrid.match(db, "word", 10, encoder=encoder)) == 10

    tracemalloc.start()
    threads = [threading.Thread(target=search_once) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert peak < 25 * 2**20


def test_long_headings_count_toward_the_size_limit(notes):
    settings = notes("\n\n".join(f"# {'Plan ' * 4400}\n\nkiln {number}" for number in range(12)) + "\n")
    with store.database(settings) as db:
        found = recall.Session().answer(db, "kiln")
        opened = recall.Session().answer(db, "", open=[f"2026-05-01.md:{line}" for line in range(3, 40, 4)])
    assert "kiln 3" in found and "kiln 3" in opened
    assert len(found) < recall.ROOM and len(opened) < recall.ROOM
    settings = notes("\n\n".join(f"# {number} {'Plan ' * 36}\n\nkiln {'x' * 900}" for number in range(40)) + "\n")
    with store.database(settings) as db:
        found = recall.Session().answer(db, "kiln")
    assert sum(len(line) for line in found.splitlines() if line.startswith("[")) < recall.ROOM + 40 * 30  # cites and dates
    settings = notes(f"# {'Plan ' * 4400}\n\nkiln\n")
    put(settings, "UPDATE chunks SET text = 'kiln ' || ?", "y" * 50_000)
    with store.database(settings) as db:
        assert len(recall.Session().answer(db, "kiln")) < recall.ROOM + 200


def test_a_passage_that_changed_back_is_sent_again(notes):
    session = recall.Session()
    for text in ("the kiln runs hot", "the kiln was sold", "the kiln runs hot"):
        settings = notes(text + "\n")
        with store.database(settings) as db:
            assert text in session.answer(db, "kiln")
            assert session.answer(db, "kiln") == "(Also matching, shown earlier: 2026-05-01.md:1)"


def test_matching_in_threads_scores_every_passage_as_one_product_does(notes):
    numpy = pytest.importorskip("numpy")
    settings = notes("one\n")
    draw = numpy.random.default_rng(7)
    passages = [draw.integers(-127, 128, (int(size), hybrid.DIMENSIONS), dtype="int8") for size in draw.integers(1, 300, 400)]
    encoder = Encoder(numpy)
    encoder.vectors = lambda batch: iter([question])
    question = draw.normal(size=(5, hybrid.DIMENSIONS)).astype("float32")
    put(settings, "DELETE FROM vectors")
    with sqlite3.connect(settings.database) as db:
        db.execute("DELETE FROM chunks")
        db.executemany("INSERT INTO chunks VALUES (?, 1, ?, ?, '', NULL, 0, 'x')", ((i, i, i) for i in range(1, 401)))
        db.executemany("INSERT INTO vectors VALUES (?, ?, ?)",
                       ((i, hybrid.MODEL, matrix.tobytes()) for i, matrix in enumerate(passages, 1)))
        db.execute("INSERT OR REPLACE INTO meta VALUES ('redaction', ?)", (store.REDACTION_VERSION,))
    db.close()
    raw = numpy.array([(question / 5 @ matrix.T.astype("float32")).max(axis=1).sum() for matrix in passages])
    expected = (raw - raw.min()) / (raw.max() - raw.min())
    with store.database(settings) as db:
        found = hybrid.match(db, "a b c d e", 400, encoder=encoder)
    assert list(found) == [int(i) + 1 for i in numpy.argsort(-raw, kind="stable")]
    assert all(abs(found[i + 1] - score) < 1e-4 for i, score in enumerate(expected))


CHAT = """# 2026-05-01 hello

user: I just spent $4.50 on coffee this morning

assistant: Great, $4.50 for coffee is noted

user: my goal is to stay under $30 a week for coffee

2026-05-02 user: another coffee, $3.25, and I walked 9,100 steps

2026-06-03 user: Coffees again: $1,002 this time

2026-06-04 user: tea was $2
"""


def test_every_lists_all_matches_in_date_order(notes):
    settings = notes(CHAT)
    with store.database(settings) as db:
        listed = recall.Session().answer(db, every=["coffee $"]).splitlines()
        steps = recall.Session().answer(db, every=["steps $", "zebra"]).splitlines()
        june = recall.Session().answer(db, every=["$"], since="2026-06-01", until="2026-06-03").splitlines()
        with pytest.raises(BrainError, match="is not a day like"):
            recall.Session().answer(db, every=["$"], since="spring")
        assert recall.Session().answer(db, every=["", "zebra"]) == "(0 matches; nothing for , zebra.)"
    assert listed[0] == "(5 matches; all shown.)"
    assert [line.split()[0] for line in listed[1:] if line.startswith("2026-05-01.md")] == [
        "2026-05-01.md:3", "2026-05-01.md:5", "2026-05-01.md:7", "2026-05-01.md:9", "2026-05-01.md:11"]
    assert steps[0] == "(1 matches; all shown; nothing for zebra.)" and "9,100 steps" in steps[2]
    settings = notes("9,100 steps\n")
    with store.database(settings) as db:
        assert recall.Session().answer(db, every=["steps $"]).startswith("(1 matches; all shown; no amount of money with steps.)")
    assert june == ["(1 matches; all shown.)", "2026-06-03:", "2026-05-01.md:11 2026-06-03 user: Coffees again: $1,002 this time"]


def go_on(answer):
    """What the first line of a cut list says to pass in after, or None."""
    found = re.search(r"ask again with after (\S+)\.\)$", answer.split("\n", 1)[0])
    return found and found[1]


def test_every_says_what_it_does_not_show(notes, monkeypatch):
    monkeypatch.setattr(recall, "LISTED", 1000)
    settings = notes("\n\n".join(f"2026-05-{day:02} the kiln {'x' * 60}" for day in range(1, 11)) + "\n")
    with store.database(settings) as db:
        some = recall.Session().answer(db, every=["kiln"])
        assert re.match(r"\(10 matches; only the first 5 shown, for the rest ask again with after [0-9a-f]{12}\.\)\n", some)
        rest = recall.Session().answer(db, every=["kiln"], after=go_on(some))
        assert rest.startswith("(10 matches; 6 to 10 shown, the end of the list.)")
        assert recall.Session().answer(db, every=["kiln"], after="2026-05-01.md:9") == rest  # a cite of the list does it too
        monkeypatch.setattr(recall, "LISTED", 450)
        assert recall.Session().answer(db, every=["kiln"]) == (
            "(10 matches; too many to list, ask again with rarer words that occur together, fewer items or a shorter period,"
            " or page through all with after start; kiln: 10.)")
        with pytest.raises(BrainError, match="not in this list"):
            recall.Session().answer(db, every=["kiln"], after="2026-05-01.md:2")


def test_a_list_goes_on_below_folders_with_long_names(tmp_path):
    from jsonschema import Draft202012Validator

    from brain_cli import mcp_server
    from brain_cli.settings import resolve_settings

    folder = tmp_path.joinpath("notes", *["z" * 180] * (4 if sys.platform == "darwin" else 6))  # macOS stops at 1,024 bytes a path
    folder.mkdir(parents=True)
    (folder / "2026-04-05.md").write_text(f"pebble {'x' * 120}\n\n" * 60, encoding="utf-8")
    brain = mcp_server.Brain(resolve_settings(types.SimpleNamespace(corpus=str(tmp_path / "notes"), database=str(tmp_path / "x.sqlite3"), config=None)))
    brain.index_on_start()
    after, seen = "start", 0
    while after is not None:
        answer = brain.call("recall", dict(every=["pebble"], after=after), Draft202012Validator)
        assert len(answer) <= recall.LISTED
        seen, after = seen + answer.count("pebble"), go_on(answer)
    assert seen == 60
    found = brain.call("recall", dict(request="pebble"), Draft202012Validator)
    assert len(found) < recall.ROOM + 1500
    cite = re.search(r"\[(\S+:\d+) ", found)[1]
    assert len(cite) > (700 if sys.platform == "darwin" else 1024) and "pebble" in brain.call("recall", dict(open=[cite]), Draft202012Validator)
    assert "pebble" in brain.call("recall", dict(open=[cite.rpartition(":")[0]]), Draft202012Validator)


@pytest.mark.parametrize("text", ["pebble " + "z" * 60_000 + "DONE", "z" * 60_000 + " pebble", "pebble" * 9000 + " pebble", "pebble " * 9000])
def test_a_row_is_cut_inside_a_long_word(notes, text):
    settings = notes("short\n")
    put(settings, "UPDATE chunks SET text = ?", text)
    put(settings, "INSERT INTO search_text(search_text) VALUES ('rebuild')")
    put(settings, "DELETE FROM search_text")
    put(settings, "INSERT INTO search_text(rowid, body, heading, path) SELECT id, text, '', '' FROM chunks")
    with store.database(settings) as db:
        for after in ("", "start"):
            answer = recall.Session().answer(db, every=["pebble"], after=after)
            assert answer.startswith("(1 matches; all shown.)") and "pebble" in answer and len(answer) < recall.ROW + 100


@pytest.mark.parametrize("count, first", [(220, ""), (2000, "start")])
def test_pages_reach_every_match_of_one_day(notes, count, first):
    settings = notes(f"pebble {'x' * 120}\n\n" * count)
    session, after, seen = recall.Session(), first, []
    with store.database(settings) as db:
        while True:
            head, *lines = session.answer(db, every=["pebble"], after=after).splitlines()
            seen += [line.split()[0] for line in lines]
            if not (after := go_on(head)):
                break
    assert seen == [f"2026-05-01.md:{line}" for line in range(1, 2 * count, 2)]


@pytest.mark.parametrize("message, reply, shown", [
    ("Project cobalt is red", "Project cobalt actually changed to green", 2), ("cobalt is red, not green", "cobalt is green, not red", 2),
    ("Is cobalt red or green?", "Cobalt is green.", 2), ("cobalt balance $50", "cobalt balance -$50", 2), ("cobalt is hot", "Got it, cobalt is hot!", 2),
    ("cobalt is hot", "Cobalt is hot", 2), ("cobalt is  hot", "cobalt is hot", 2), ("cobalt is hot", " cobalt is hot ", 1)])
def test_only_a_reply_with_the_same_text_is_left_out(notes, message, reply, shown):
    settings = notes(f"user: {message}\n\nassistant: {reply}\n")
    with store.database(settings) as db:
        answer = recall.Session().answer(db, every=["cobalt"])
    assert answer.startswith(f"({shown} matches; all shown") and answer.count("2026-05-01.md:") == shown
    assert ("1 assistant replies with the same text as the message before them left out" in answer) == (shown == 1)


def test_every_reversal_in_a_talk_is_listed(notes):
    talk = ["user: cobalt is red", "assistant: cobalt actually green", "user: cobalt is green, not yellow", "assistant: cobalt is yellow, not green"]
    settings = notes("\n\n".join(talk) + "\n")
    with store.database(settings) as db:
        assert [line.split(" ", 1)[1] for line in recall.Session().answer(db, every=["cobalt"]).splitlines()[1:]] == talk


@pytest.mark.parametrize("day", ["2026-04-05", "20260405", "2026-W14-7"])
def test_every_spelling_of_an_iso_day_means_that_day(notes, day):
    settings = notes("2026-04-04 kiln one\n\n2026-04-05 kiln two\n\n2026-04-06 kiln three\n")
    with store.database(settings) as db:
        session = recall.Session()
        assert "kiln two" in session.answer(db, every=["kiln"], since=day, until=day).splitlines()[2]
        found = session.answer(db, "kiln", since=day, until=day)
        assert "two" in found and "one" not in found and "three" not in found
        assert [hit["date"] for hit in recall.recall(db, "kiln", since=day)] == ["2026-04-05", "2026-04-06"]
        with pytest.raises(BrainError, match="later than until"):
            session.answer(db, "kiln", since="2026-04-06", until=day)


@pytest.mark.parametrize("day", ["04/05/2026", "2026-04-31", "2026-W54-1", "2026-W14", "2026W147", "2026W14-7", "2026-W147", "2026-095", "2026-0405", "202604", "２０２６-04-05", "2026-04-5", "spring"])
def test_any_other_day_is_refused(notes, day):
    settings = notes("kiln\n")
    with store.database(settings) as db:
        for ask in (dict(every=["kiln"]), dict(request="kiln")):
            with pytest.raises(BrainError, match="is not a day like 2026-12-05, 20261205 or 2026-W49-6"):
                recall.Session().answer(db, since=day, **ask)


def test_a_change_behind_a_cut_is_sent_again(notes):
    session = recall.Session()
    settings = notes("short\n")
    for ending in ("first", "second"):
        put(settings, "UPDATE chunks SET text = 'short ' || ?", "x" * 13_000 + ending)
        with store.database(settings) as db:
            assert "xxx" in session.answer(db, "short") and "shown earlier" in session.answer(db, "short")


def test_a_dollar_sign_finds_every_currency_and_an_emoji_itself(notes):
    settings = notes("tea €4\n\ntea 5 EUR\n\ntea $6\n\nno tea\n\nall is well 🐈\n")
    with store.database(settings) as db:
        assert recall.Session().answer(db, every=["tea $"]).startswith("(3 matches; all shown; 1 more have the words but no amount or sign.)")
        assert recall.Session().answer(db, every=["$"]).startswith("(3 matches; all shown.)")
        assert recall.Session().answer(db, every=["tea €"]).startswith("(1 matches; all shown; 3 more have the words but no amount or sign.)")
        assert "🐈" in recall.Session().answer(db, every=["🐈"])


def test_options_that_exclude_each_other_are_refused(notes):
    settings = notes("the kiln runs hot\n")
    with store.database(settings) as db:
        session = recall.Session()
        for others in ({}, dict(request="kiln")):
            with pytest.raises(BrainError, match="every and open exclude each other"):
                session.answer(db, every=["kiln"], open=["2026-05-01.md"], **others)
        alone = session.answer(db, every=["kiln"])
        for others, name in ((dict(request="hot"), "request"), (dict(topics=["hot"]), "topics"), (dict(request="hot", topics=["hot"]), "request and topics")):
            assert session.answer(db, every=["kiln"], **others) == (
                f"(Only the list was made. {name} not searched; if you still need that, ask again without every.)\n" + alone)
        with pytest.raises(BrainError, match="after continues a list"):
            session.answer(db, "kiln", after="2026-05-01.md:1")
        with pytest.raises(BrainError, match="later than until"):
            session.answer(db, "kiln", since="2026-05-02", until="2026-05-01")


def test_a_long_passage_is_listed_by_what_stands_around_the_match(notes):
    settings = notes(f"Ada: {'before ' * 60}the kiln{' after' * 60}\n")
    with store.database(settings) as db:
        line = recall.Session().answer(db, every=["kiln"]).splitlines()[1]
    assert line.startswith("2026-05-01.md:1 Ada: … before") and "the kiln after" in line and line.endswith("after …") and len(line) < 260


@pytest.mark.parametrize("key", KEYS)
def test_a_list_and_a_whole_note_show_no_key(notes, key):
    settings = notes(f"one {'word ' * 60}\n")
    put(settings, "UPDATE chunks SET text = text || ? || ' kiln ' || text", key)
    put(settings, "DELETE FROM search_text")
    put(settings, "INSERT INTO search_text(rowid, body, heading, path) SELECT id, text, '', '' FROM chunks")
    with store.database(settings) as db:
        listed, opened = recall.Session().answer(db, every=["kiln", key]), recall.Session().answer(db, open=["2026-05-01.md"])
    assert listed.startswith("(1 matches") and "one word" in listed and "kiln" in opened and key not in listed + opened and key[:12] not in listed + opened


def test_open_reads_a_whole_note_or_a_range_of_lines(notes, monkeypatch):
    settings = notes("---\ndate: 2026-05-01\n---\none\n\ntwo\n\nthree\n\nfour\n")
    with store.database(settings) as db:
        session = recall.Session()
        assert session.answer(db, open=["2026-05-01.md"]) == "[2026-05-01.md 2026-05-01]\n4 one\n6 two\n8 three\n10 four"
        assert session.answer(db, open=["2026-05-01.md:6-8"]) == "[2026-05-01.md 2026-05-01]\n6 two\n8 three"
        assert session.answer(db, open=["2026-05-01.md:2-4"]) == "[2026-05-01.md 2026-05-01]\n2 date: 2026-05-01\n---\none"
        assert session.answer(db, open=["2026-05-01.md:5-5"]) == "[2026-05-01.md] (no text in lines 5-5)"
        with pytest.raises(BrainError, match="not in the index"):
            session.answer(db, open=["../x.md:1-2"])
        with pytest.raises(BrainError, match="ends before it starts"):
            session.answer(db, open=["2026-05-01.md:8-6"])
        monkeypatch.setattr(recall, "ROOM", 12)
        assert session.answer(db, open=["2026-05-01.md"]).endswith("(cut here for the size limit; open 2026-05-01.md:8-10 for the rest)")


def test_open_returns_only_the_lines_asked_for(notes):
    settings = notes("alpha\nbeta\ngamma\ndelta\n\nepsilon\nzeta\n")
    with store.database(settings) as db:
        read = lambda lines: recall.Session().answer(db, open=[f"2026-05-01.md:{lines}"]).split("\n", 1)[1]  # noqa: E731
        assert read("2-2") == "2 beta" and read("2-3") == "2 beta\ngamma" and read("4-6") == "4 delta\n6 epsilon"


@pytest.mark.parametrize("cite", ["2026-05-01.md", "2026-05-01.md:1", "2026-05-01.md:1-3"])
def test_a_long_passage_can_be_read_to_its_end(notes, cite):
    settings = notes("short\n")
    long = "alpha\n" + " ".join(str(number) for number in range(8000)) + "\nomega"
    put(settings, "UPDATE chunks SET end = 3, text = ?", long)
    read, asked = "", cite
    with store.database(settings) as db:
        while True:
            answer = recall.Session().answer(db, open=[asked])
            body = re.sub(r"^\[[^\]]*\]\s\d* ?" if asked != "2026-05-01.md:1" else r"^\[[^\]]*\] ", "", answer)
            found = re.search(r"\s\(cut here for the size limit; open (\S+) for the rest\)$", body)
            read += body[:found.start()] if found else body
            if not found:
                break
            read += "\n" * ("+" not in found[1])
            asked = found[1]
    assert read == long


def test_a_heading_is_shown_once_in_an_answer(notes):
    settings = notes("# kiln plans\n\nthe kiln runs hot\n\nthe kiln was sold\n")
    with store.database(settings) as db:
        assert recall.Session().answer(db, "kiln").count("kiln plans") <= 2  # the heading's own passage, and once in front of one
