"""Settings sources, precedence, validation, [parse] options, the settings fingerprint, and init."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from brain_cli import markdown, settings, store
from brain_cli.settings import ConfigError, Parse, Settings, resolve_settings

ROOT = Path(__file__).resolve().parents[1]


def cli(tmp_path, *args, code=0, env=None, cwd=None):
    child = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
    child["PYTHONPATH"] = str(ROOT / "src")
    child.update(env or {})
    process = subprocess.run([sys.executable, "-m", "brain_cli", *map(str, args)], cwd=cwd or tmp_path,
                             capture_output=True, text=True, encoding="utf-8", env=child)
    assert process.returncode == code, process.stderr
    return process


def toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, dict):
        return "{" + ", ".join(f"{key} = {toml_value(item)}" for key, item in value.items()) + "}"
    return "[" + ", ".join(toml_value(item) for item in value) + "]"


# key, user, project, (variable, text), expected value from the environment, flag
MATRIX = (
    ("brain.inbox", "u-in", "p-in", ("BRAIN_INBOX", "e-in"), "e-in", None),
    ("brain.read_only", True, False, ("BRAIN_READ_ONLY", "1"), True, ("--read-only", True)),
    ("search.limit", 3, 4, ("BRAIN_SEARCH_LIMIT", "5"), 5, ("--limit", 6)),
    ("search.hybrid", True, False, ("BRAIN_SEARCH_HYBRID", "true"), True, ("--no-hybrid", False)),
    ("search.weights", {"body": 2.0}, {"heading": 1.5}, ("BRAIN_SEARCH_WEIGHTS", "{path = 0.9}"),
     {"body": 1.0, "heading": 0.6, "path": 0.9}, None),
    ("parse.exclude", ["u/**"], ["p/**"], ("BRAIN_PARSE_EXCLUDE", '["e/**"]'), ["e/**"], None),
    ("parse.decision_markers", ["U:"], ["P:"], ("BRAIN_PARSE_DECISION_MARKERS", '["E:"]'), ["E:"], None),
    ("parse.max_lines", 5, 6, ("BRAIN_PARSE_MAX_LINES", "7"), 7, None),
    ("parse.max_chars", 500, 600, ("BRAIN_PARSE_MAX_CHARS", "700"), 700, None),
    ("parse.frontmatter_date_keys", ["u"], ["p"], ("BRAIN_PARSE_FRONTMATTER_DATE_KEYS", '["e"]'), ["e"], None),
    ("mcp.tools", ["search"], ["ask", "search"], ("BRAIN_MCP_TOOLS", '["why"]'), ["why"], None),
    ("mcp.index_on_start", False, True, ("BRAIN_MCP_INDEX_ON_START", "0"), False, None),
)


def entry(resolved, key):
    return resolved.source(key)


@pytest.mark.parametrize("key, user, project, variable, from_env, flag", MATRIX, ids=[row[0] for row in MATRIX])
def test_every_key_follows_flag_env_project_user_default(tmp_path, monkeypatch, key, user, project, variable,
                                                         from_env, flag):
    table, name = key.split(".")
    monkeypatch.chdir(tmp_path)
    user_file = Path(os.environ["XDG_CONFIG_HOME"]) / "brain" / "brain.toml"
    user_file.parent.mkdir(parents=True, exist_ok=True)
    default = next(item for item in settings.KEYS if item.id == key).default
    args = SimpleNamespace()
    assert entry(resolve_settings(args), key) == {"key": key, "value": default, "source": "default", "from": None}

    user_file.write_text(f"[{table}]\n{name} = {toml_value(user)}\n", encoding="utf-8")
    found = entry(resolve_settings(args), key)
    assert (found["source"], found["from"]) == ("user", str(user_file.resolve()))
    (tmp_path / "brain.toml").write_text(f"[{table}]\n{name} = {toml_value(project)}\n", encoding="utf-8")
    found = entry(resolve_settings(args), key)
    assert (found["source"], found["from"]) == ("project", str((tmp_path / "brain.toml").resolve()))
    monkeypatch.setenv(*variable)
    found = entry(resolve_settings(args), key)
    assert found == {"key": key, "value": from_env, "source": "env", "from": variable[0]}
    if flag:
        found = entry(resolve_settings(args, {key: (flag[1], flag[0])}), key)
        assert found == {"key": key, "value": flag[1], "source": "flag", "from": flag[0]}


def test_path_keys_resolve_beside_their_source(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    user_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "brain"
    user_dir.mkdir(parents=True)
    (user_dir / "brain.toml").write_text('[brain]\ncorpus = "u-notes"\ndatabase = "u.sqlite3"\n', encoding="utf-8")
    resolved = resolve_settings(SimpleNamespace())
    assert resolved.corpus == (user_dir / "u-notes").resolve() and not resolved.private
    (tmp_path / "brain.toml").write_text('[brain]\ncorpus = "p-notes"\n', encoding="utf-8")
    resolved = resolve_settings(SimpleNamespace())
    assert resolved.corpus == tmp_path.resolve() / "p-notes" and resolved.database == (user_dir / "u.sqlite3").resolve()
    monkeypatch.setenv("BRAIN_CORPUS", "e-notes")
    assert resolve_settings(SimpleNamespace()).corpus == tmp_path.resolve() / "e-notes"
    resolved = resolve_settings(SimpleNamespace(corpus="f-notes", database="f.sqlite3"))
    assert resolved.corpus == tmp_path.resolve() / "f-notes" and resolved.source("brain.database")["source"] == "flag"


@pytest.mark.parametrize("text, message", [
    ("[serach]\nlimit = 1\n", "unknown setting 'serach'"),
    ("[search]\nlimt = 1\n", "unknown setting 'search.limt'"),
    ("[search]\nweights = {title = 1.0}\n", "unknown setting 'search.weights.title'"),
    ("[[import]]\nkind = \"files\"\nfrom = \"x\"\nfolder = \"y\"\n", "unknown setting 'import.folder'"),
    ("[search]\nlimit = true\n", "invalid setting 'search.limit'"),
    ("[parse]\nmax_chars = 0\n", "invalid setting 'parse.max_chars'"),
    ("[brain]\ninbox = \"a/../b\"\n", "invalid setting 'brain.inbox'"),
    ("[mcp]\ntools = [\"search\", \"delete\"]\n", "invalid setting 'mcp.tools'"),
    ("[brain]\ninbox = \" \"\n", "invalid setting 'brain.inbox'"),
    ("[brain]\ninbox = \"~\"\n", "invalid setting 'brain.inbox'"),
    ("[brain]\ninbox = \"notes/~drafts\"\n", "invalid setting 'brain.inbox'"),
    ("[brain]\ninbox = \"in box \"\n", "invalid setting 'brain.inbox'"),
    ("[brain]\ninbox = \"a\\bb\"\n", "invalid setting 'brain.inbox'"),
])
def test_unknown_and_invalid_settings_exit_2_and_name_the_key(tmp_path, text, message):
    (tmp_path / "brain.toml").write_text(text, encoding="utf-8")
    for command in (("config",), ("find", "x"), ("index",)):
        process = cli(tmp_path, *command, code=2)
        assert process.stderr.startswith(f"brain: {message} in ") and process.stdout == ""


def test_inbox_accepts_ordinary_folder_names(tmp_path):
    (tmp_path / "brain.toml").write_text('[brain]\ninbox = "notes/my inbox"\n', encoding="utf-8")
    payload = json.loads(cli(tmp_path, "config", "--json").stdout)
    assert next(item for item in payload["settings"] if item["key"] == "brain.inbox")["value"] == "notes/my inbox"
    assert "invalid BRAIN_INBOX" in cli(tmp_path, "config", env={"BRAIN_INBOX": " "}, code=2).stderr


@pytest.mark.parametrize("flag", ["--corpus", "--config"])
def test_empty_path_flags_exit_2(tmp_path, flag):
    assert "a value is required" in cli(tmp_path, flag, "", "config", code=2).stderr


def test_unreadable_config_files_name_the_file(tmp_path):
    missing = tmp_path / "missing.toml"
    expected = f"brain: could not read config {missing}: No such file or directory (os error 2)\n"
    assert cli(tmp_path, "--config", missing, "config", code=1).stderr == expected
    assert cli(tmp_path, "config", env={"BRAIN_CONFIG": str(missing)}, code=1).stderr == expected


def test_config_json_reports_every_key_with_its_source(tmp_path):
    (tmp_path / "brain.toml").write_text('[search]\nlimit = 7\n[[import]]\nkind = "chatgpt"\nfrom = "export.zip"\n',
                                         encoding="utf-8")
    payload = json.loads(cli(tmp_path, "config", "--json", env={"BRAIN_PARSE_MAX_LINES": "9"}).stdout)
    assert [item["key"] for item in payload["settings"]] == [item.id for item in settings.KEYS]
    sources = {item["key"]: item["source"] for item in payload["settings"]}
    assert sources["search.limit"] == "project" and sources["parse.max_lines"] == "env"
    assert sources["brain.corpus"] == "default" and payload["files"]["user"] is None
    assert payload["imports"] == [{"kind": "chatgpt", "from": "export.zip", "to": None, "include": [], "exclude": [],
                                   "redact": True, "source": "project",
                                   "file": str((tmp_path / "brain.toml").resolve())}]
    assert "search.limit = 7  (project " in cli(tmp_path, "config").stdout


def test_default_markers_reproduce_the_original_decision_rule():
    pattern = Parse().decision
    for line, expected in [("Decision: keep it", True), ("- **We chose** x", True), ("2) decided", True),
                           ("we agreed.", True), ("decisional", False), ("we chose_x", False), ("Indecision", False),
                           ("DECİSİON x", True)]:
        assert bool(pattern.match(line)) is expected, line
    assert Parse(decision_markers=()).decision is None


def test_exclude_globs_match_notes_and_their_folders():
    parse = Parse(exclude=("archive/**", "*.tmp.md", "**/drafts", "/top?.md"))
    assert parse.excluded("archive/x/y.md") and parse.excluded("x.tmp.md") and parse.excluded("a/b/drafts/c.md")
    assert parse.excluded("top1.md")
    assert not parse.excluded("sub/x.tmp.md") and not parse.excluded("archived/a.md")
    assert not parse.excluded("top12.md")


def test_frontmatter_dates_follow_the_key_order():
    lines = ["---", "updated: 2026-03-04", "date: 2026-01-02", "---", "Body"]
    assert markdown.frontmatter_date(lines, ("date", "updated")) == "2026-01-02"
    assert markdown.frontmatter_date(lines, ("updated",)) == "2026-03-04"
    assert markdown.frontmatter_date(lines, ()) is None
    assert markdown.frontmatter_date(["---", "date: 2026-01-02", "Body"], ("date",)) is None
    assert markdown.frontmatter_date(["---", "date : '2026-01-02T10:00'", "..."], ("date",)) == "2026-01-02"


def test_parse_settings_change_the_index_and_need_a_rebuild(tmp_path):
    corpus = tmp_path / "notes"
    (corpus / "archive").mkdir(parents=True)
    (corpus / "a.md").write_text("---\ncreated: 2026-02-03\n---\nStatus: kiln one\nkiln two\nkiln three\n",
                                 encoding="utf-8")
    (corpus / "archive" / "b.md").write_text("kiln archived\n", encoding="utf-8")
    base = Settings(corpus.resolve(), tmp_path / "index.sqlite3")
    assert store.index(base)["notes"] == 2
    custom = Settings(corpus.resolve(), tmp_path / "index.sqlite3",
                      parse=Parse(exclude=("archive/**",), decision_markers=("Status",), max_lines=1,
                                  frontmatter_date_keys=("created",)))
    for action in (lambda: store.index(custom), lambda: store.database(custom).__enter__()):
        with pytest.raises(settings.BrainError, match="settings changed; run brain index --rebuild"):
            action()
    counts = store.index(custom, rebuild=True)
    assert (counts["added"], counts["notes"], counts["chunks"]) == (1, 1, 6)
    with store.database(custom) as db:
        rows = db.execute("SELECT line, date, decision FROM chunks ORDER BY line").fetchall()
    assert [tuple(row) for row in rows][3] == (4, "2026-02-03", 1)
    assert store.index(custom)["unchanged"] == 1


def test_init_writes_the_user_config_and_indexes(tmp_path):
    notes = tmp_path / "my notes"
    first = json.loads(cli(tmp_path, "init", notes, "--json").stdout)
    assert first["created_corpus"] and first["created_config"] and first["index"]["notes"] == 0
    config = Path(os.environ["XDG_CONFIG_HOME"]) / "brain" / "brain.toml"
    assert settings.read_layer(config)[0]["brain.corpus"] == str(notes.resolve())
    (notes / "n.md").write_text("Decision: use init.\n", encoding="utf-8")
    again = json.loads(cli(tmp_path, "init", notes, "--json").stdout)
    assert not again["created_config"] and again["index"]["added"] == 1
    elsewhere = tmp_path / "elsewhere"
    assert "already exists" in cli(tmp_path, "init", elsewhere, code=1).stderr
    assert json.loads(cli(tmp_path / "my notes", "why", "init", "--json").stdout)["hits"][0]["cite"] == "n.md:1"


def test_toml_string_round_trips():
    import tomllib

    for value in ('plain', 'quote " and \\ slash', "tab\tnew\nline\x7f", "é中"):
        assert tomllib.loads(f"v = {settings.toml_string(value)}")["v"] == value


def test_environment_lists_must_be_toml(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("BRAIN_PARSE_EXCLUDE", "archive/**")
    with pytest.raises(ConfigError, match="invalid BRAIN_PARSE_EXCLUDE"):
        resolve_settings(SimpleNamespace())
