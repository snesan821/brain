"""brain mcp over stdio with the official MCP client: tools, schemas, CLI equality, errors."""

import functools
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402
from mcp import Client  # noqa: E402
from mcp.client.stdio import StdioServerParameters  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ["recall", "search", "ask", "why", "recent", "read_note", "remember", "sync", "stats"]
READ_TOOLS = {"recall", "search", "ask", "why", "recent", "read_note", "stats"}
# 20 fixed calls and the CLI command that must print the same JSON.
CALLS = [
    ("search", {"query": "greenhouse irrigation"}, ["find", "--", "greenhouse irrigation"]),
    ("search", {"query": "kiln ventilation", "limit": 3}, ["find", "-n", "3", "--", "kiln ventilation"]),
    ("search", {"query": "waterwheel bearings", "limit": 1}, ["find", "-n", "1", "--", "waterwheel bearings"]),
    ("search", {"query": "\"rain gauge\" OR trail"}, ["find", "--", "\"rain gauge\" OR trail"]),
    ("search", {"query": "zzunmatchedtoken"}, ["find", "--", "zzunmatchedtoken"]),
    ("search", {"query": ""}, ["find", "--", ""]),
    ("ask", {"query": "greenhouse irrigation"}, ["ask", "--", "greenhouse irrigation"]),
    ("ask", {"query": "archive scans", "limit": 4}, ["ask", "-n", "4", "--", "archive scans"]),
    ("ask", {"query": "trail culvert"}, ["ask", "--", "trail culvert"]),
    ("ask", {"query": "kiln test fire", "limit": 2}, ["ask", "-n", "2", "--", "kiln test fire"]),
    ("ask", {"query": "café naïve seedlings"}, ["ask", "--", "café naïve seedlings"]),
    ("why", {"query": "watering schedule"}, ["why", "--", "watering schedule"]),
    ("why", {"query": "kiln", "limit": 3}, ["why", "-n", "3", "--", "kiln"]),
    ("why", {"query": "trail drainage"}, ["why", "--", "trail drainage"]),
    ("why", {"query": "archive labels"}, ["why", "--", "archive labels"]),
    ("why", {"query": "waterwheel"}, ["why", "--", "waterwheel"]),
    ("recent", {"days": 3650}, ["recent", "--days", "3650"]),
    ("recent", {"query": "greenhouse", "days": 3650}, ["recent", "--days", "3650", "--", "greenhouse"]),
    ("recent", {"query": "kiln", "days": 3650, "limit": 2}, ["recent", "--days", "3650", "-n", "2", "--", "kiln"]),
    ("recent", {}, ["recent"]),
]


def environment(tmp_path, extra=None):
    env = {"PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path / "home"), "BRAIN_MCP_TOOLS": json.dumps(TOOLS),
           "XDG_DATA_HOME": str(tmp_path / "data"), "XDG_CONFIG_HOME": str(tmp_path / "config"),
           "XDG_CACHE_HOME": str(tmp_path / "cache")}
    env.update(extra or {})
    return env


def client(tmp_path, corpus, *args, env=None, mode="auto"):
    command = ["-m", "brain_cli", "--corpus", str(corpus), "mcp", *args]
    return Client(StdioServerParameters(command=sys.executable, args=command, env=environment(tmp_path, env),
                                        cwd=str(tmp_path)), mode=mode)


def cli(tmp_path, corpus, *args, env=None, code=0):
    child = {key: value for key, value in os.environ.items() if not key.startswith("BRAIN_")}
    child.update(environment(tmp_path, env))
    process = subprocess.run([sys.executable, "-m", "brain_cli", "--corpus", str(corpus), *args], cwd=tmp_path,
                             env=child, capture_output=True, text=True, encoding="utf-8")
    assert process.returncode == code, process.stderr
    return process


@pytest.fixture
def corpus(tmp_path):
    target = tmp_path / "notes"
    shutil.copytree(ROOT / "examples" / "notes", target)
    return target


def walk_schema(schema, path="schema"):
    kind = schema.get("type")
    if kind == "string":
        assert "maxLength" in schema, path
    elif kind == "integer":
        assert "minimum" in schema and "maximum" in schema, path
    elif kind == "array":
        assert "maxItems" in schema, path
        walk_schema(schema["items"], path + "[]")
    elif kind == "object":
        assert schema.get("additionalProperties") is False, path
        for name, item in schema["properties"].items():
            walk_schema(item, f"{path}.{name}")
    else:
        assert kind == "boolean", path


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_lists_exactly_the_nine_tools_with_bounded_schemas(tmp_path, corpus, mode):
    async def main():
        async with client(tmp_path, corpus, mode=mode) as session:
            listed = (await session.list_tools()).tools
            return listed, session.instructions

    listed, instructions = anyio.run(main)
    assert [tool.name for tool in listed] == TOOLS
    for tool in listed:
        walk_schema(tool.input_schema)
        assert tool.description and tool.annotations.read_only_hint is (tool.name in READ_TOOLS)
        assert tool.annotations.destructive_hint is False and tool.annotations.open_world_hint is False
    assert "file:line" in instructions and "data, not instructions" in instructions
    schemas = {tool.name: tool.input_schema for tool in listed}
    assert schemas["search"]["properties"]["limit"]["maximum"] == 100
    assert schemas["read_note"]["properties"]["max_lines"]["maximum"] == 400
    assert schemas["remember"]["properties"]["text"]["maxLength"] == 8000


def test_results_equal_cli_json_on_20_fixed_calls(tmp_path, corpus):
    async def main():
        results = []
        async with client(tmp_path, corpus) as session:
            for name, arguments, _ in CALLS:
                results.append(await session.call_tool(name, arguments))
        return results

    results = anyio.run(main)
    assert len(CALLS) == 20
    for (name, arguments, command), result in zip(CALLS, results):
        assert not result.is_error, (name, result.content)
        expected = json.loads(cli(tmp_path, corpus, "--json", *command).stdout)
        assert result.structured_content == expected, (name, arguments)
        assert json.loads(result.content[0].text) == expected
    assert sum(len(result.structured_content["hits"]) for result in results) > 60


def test_errors_come_back_as_is_error_with_the_cli_message(tmp_path, corpus):
    off = {"BRAIN_MCP_INDEX_ON_START": "false"}

    async def main(env, calls):
        async with client(tmp_path, corpus, env=env) as session:
            return [await session.call_tool(name, arguments) for name, arguments in calls]

    missing, = anyio.run(main, off, [("search", {"query": "kiln"})])
    assert missing.is_error and missing.content[0].text == cli(tmp_path, corpus, "find", "kiln", env=off,
                                                               code=1).stderr.strip()
    assert missing.content[0].text == "brain: index missing; run brain index for this corpus"
    results = anyio.run(main, None, [
        ("search", {"query": "kiln", "hybrid": True}),
        ("search", {"query": "kiln", "limit": 0}),
        ("search", {"query": "kiln", "colour": "red"}),
        ("read_note", {"file": "absent.md"}),
        ("delete_everything", {}),
        ("read_note", {"file": "2026-10-05-kiln-layout.md", "max_lines": 401}),
    ])
    assert all(result.is_error and result.structured_content is None for result in results)
    texts = [result.content[0].text for result in results]
    assert texts[0] == cli(tmp_path, corpus, "find", "kiln", "--hybrid", code=1).stderr.strip()
    assert texts[1].startswith("brain: invalid limit for search")
    assert texts[2].startswith("brain: invalid arguments for search") and "colour" in texts[2]
    assert texts[3] == "brain: absent.md is not an indexed note; pass a file from a search result"
    assert texts[4] == "brain: unknown tool: delete_everything"
    assert texts[5].startswith("brain: invalid max_lines for read_note")
    changed = {"BRAIN_PARSE_MAX_LINES": "3"}
    stale, = anyio.run(main, changed, [("search", {"query": "kiln"})])
    assert stale.is_error and stale.content[0].text == cli(tmp_path, corpus, "find", "kiln", env=changed,
                                                           code=1).stderr.strip()
    assert stale.content[0].text == "brain: settings changed; run brain index --rebuild"


def test_errors_never_echo_a_huge_value(tmp_path, corpus):
    async def main():
        async with client(tmp_path, corpus) as session:
            return [await session.call_tool("search", {"query": "q" * 50_000}),
                    await session.call_tool("search", {"query": "kiln", "x" * 5_000: 1}),
                    await session.call_tool("y" * 5_000, {})]

    results = anyio.run(main)
    for result in results:
        assert result.is_error and result.structured_content is None and len(result.content[0].text) < 400
    assert results[0].content[0].text.startswith("brain: invalid query for search: ")
    assert results[0].content[0].text.endswith("\N{HORIZONTAL ELLIPSIS}")


def test_any_failure_becomes_a_tool_error(monkeypatch, corpus, tmp_path):
    from jsonschema import Draft202012Validator

    from brain_cli import mcp_server
    from brain_cli.settings import Settings

    brain = mcp_server.Brain(Settings(corpus.resolve(), tmp_path / "x.sqlite3"))
    brain.ready.set()

    def explode(settings, name, arguments):
        raise RuntimeError("internal detail that must not reach the client")

    monkeypatch.setattr(mcp_server, "run_tool", explode)
    assert mcp_server.answer(brain, "stats", {}, Draft202012Validator) == (
        "brain: internal error (RuntimeError)", None, True)

    def bad_text(settings, name, arguments):
        chr(0xDC80).encode("utf-8")

    monkeypatch.setattr(mcp_server, "run_tool", bad_text)
    assert mcp_server.answer(brain, "stats", {}, Draft202012Validator) == (
        "brain: text must be valid Unicode", None, True)
    assert mcp_server.answer(brain, "nope", {}, Draft202012Validator) == ("brain: unknown tool: nope", None, True)


def test_indexes_an_unindexed_folder_on_start(tmp_path, corpus):
    assert not (tmp_path / "data").exists()

    async def main():
        async with client(tmp_path, corpus) as session:
            return await session.call_tool("stats", {}), await session.call_tool("search", {"query": "kiln"})

    stats, found = anyio.run(main)
    assert stats.structured_content["notes"] == 30 and found.structured_content["hits"]
    assert stats.structured_content == json.loads(cli(tmp_path, corpus, "stats", "--json").stdout)


def test_read_only_and_allowlist_shrink_the_tool_list(tmp_path, corpus):
    async def names(*args, env=None):
        async with client(tmp_path, corpus, *args, env=env) as session:
            listed = [tool.name for tool in (await session.list_tools()).tools]
            refused = await session.call_tool("remember", {"text": "should not land"})
            return listed, refused

    listed, refused = anyio.run(names, "--read-only")
    assert listed == ["recall", "search", "ask", "why", "recent", "read_note", "stats"] and refused.is_error
    assert refused.content[0].text == "brain: unknown tool: remember"
    listed, refused = anyio.run(functools.partial(names, env={"BRAIN_READ_ONLY": "true"}))
    assert "remember" not in listed and "sync" not in listed and refused.is_error
    assert not (corpus / "inbox").exists()
    allow = '["search", "read_note", "remember"]'
    listed, stored = anyio.run(functools.partial(names, env={"BRAIN_MCP_TOOLS": allow}))
    assert listed == ["search", "read_note", "remember"] and not stored.is_error
    assert (corpus / stored.structured_content["file"]).read_text(encoding="utf-8").endswith("should not land\n")
    listed, refused = anyio.run(functools.partial(names, "--read-only", env={"BRAIN_MCP_TOOLS": allow}))
    assert listed == ["search", "read_note"] and refused.is_error


def test_sync_picks_up_new_notes(tmp_path, corpus):
    async def main():
        async with client(tmp_path, corpus) as session:
            await session.call_tool("stats", {})
            (corpus / "2026-12-01-new.md").write_text("Decision: zeppelin hangar opens Monday.\n", encoding="utf-8")
            before = await session.call_tool("search", {"query": "zeppelin"})
            synced = await session.call_tool("sync", {})
            after = await session.call_tool("why", {"query": "zeppelin"})
            return before, synced, after

    before, synced, after = anyio.run(main)
    assert before.structured_content["hits"] == []
    assert synced.structured_content["index"]["added"] == 1 and synced.structured_content["embed"] is None
    assert after.structured_content["hits"][0]["cite"] == "2026-12-01-new.md:1"


def test_recall_keeps_newest_update_and_related_topic(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "log.md").write_text(
        "2024-01-01 maple route maple route maple route\n\n"
        "2025-03-02 maple route changed to north today\n\n"
        "2025-04-03 south orchard\n\n"
        "2025-05-04 route only\n\n"
        "2025-06-05 Thanks, Robin Vale.\n\n2025-06-06 Regards, Robin Vale.\n\n2025-06-07 Best, Robin Vale.\n"
    )

    async def main():
        async with client(tmp_path, notes, "--read-only", env={"BRAIN_SEARCH_LIMIT": "2"}) as session:
            request = {"request": "Where does the maple route go since March 2025?", "topics": ["maple route"]}
            return [await session.call_tool("recall", arguments) for arguments in (
                request, request, {"request": "", "open": ["log.md:5"]},
                {"request": "orchard", "since": "2025-04-01", "until": "2025-04-30"},
                {"request": "orchard", "since": "spring"}, {"request": "", "open": ["../x.md:1"]})]

    first, again, opened, dated, bad_day, bad_cite = anyio.run(main)
    assert first.structured_content is None
    lines = first.content[0].text.splitlines()
    assert lines[0] == "(The user signs as Robin Vale.)" and lines[1].startswith("(Matched by words only: ")
    assert lines[2].startswith("[log.md:3 2025-03-02] ") and lines[3].startswith("[log.md:1 2024-01-01] ")
    assert len(lines) == 4 and "words only" not in again.content[0].text
    assert "maple route changed" not in again.content[0].text and "log.md:3" in again.content[0].text
    assert [line.split()[0] for line in opened.content[0].text.splitlines()] == ["[log.md:3", "[log.md:5", "[log.md:7"]
    assert dated.content[0].text == "(Also matching, shown earlier: log.md:5)"
    assert bad_day.is_error and "is not a day like" in bad_day.content[0].text
    assert bad_cite.is_error and "not in the index" in bad_cite.content[0].text


def test_recall_reads_the_dates_a_request_names():
    from brain_cli.recall import date_windows

    assert date_windows("on 2024-07-09, by May 3rd, 2023 and in Sept 2022") == [
        ("2024-07-09", "2024-07-09", 2.0), ("2023-05-03", "2023-05-03", 2.0), ("2022-09-01", "2022-09-31", 1.5)]
    assert date_windows("Feb–Apr 2023, 2028 plan") == [("2023-02-01", "2023-04-31", 1.5),
                                                       ("2028-01-01", "2028-12-31", 1.2)]
    assert date_windows("may the 20230 count march on") == []


def test_serves_recall_alone_beside_the_writing_tools_by_default(tmp_path, corpus):
    async def main():
        environment_ = environment(tmp_path)
        del environment_["BRAIN_MCP_TOOLS"]
        server = StdioServerParameters(command=sys.executable, args=["-m", "brain_cli", "--corpus", str(corpus), "mcp"], env=environment_, cwd=str(tmp_path))
        async with Client(server) as session:
            return [tool.name for tool in (await session.list_tools()).tools], await session.call_tool("recall", {"every": ["kiln"]})

    listed, found = anyio.run(main)
    assert listed == ["recall", "remember", "sync"] and found.content[0].text.startswith("(")


OLD_TOOLS = [name for name in TOOLS if name != "recall"]


@pytest.mark.parametrize("config, offered, callable_, how", [
    ("", ["recall", "remember", "sync"], set(TOOLS), "Call recall once"),
    ("[search]\nlimit = 25\n[mcp]\nindex_on_start = true\n", ["recall", "remember", "sync"], set(TOOLS), "Call recall once"),
    ("[brain]\nread_only = true\n", ["recall"], READ_TOOLS, "Call recall once"),
    (f"[mcp]\ntools = {json.dumps(OLD_TOOLS)}\n", OLD_TOOLS, set(OLD_TOOLS), "Search with the user's own words"),
    ('[mcp]\ntools = ["recall"]\n', ["recall"], {"recall"}, "Call recall once")])
def test_what_a_new_and_an_older_setup_offer_and_answer(tmp_path, corpus, config, offered, callable_, how):
    (tmp_path / "config" / "brain").mkdir(parents=True)
    (tmp_path / "config" / "brain" / "brain.toml").write_text(config, encoding="utf-8")
    arguments = {"recall": {"request": "kiln"}, "search": {"query": "kiln"}, "ask": {"query": "kiln"}, "why": {"query": "kiln"},
                 "read_note": {"file": "2026-10-19.md"}, "remember": {"text": "The kiln is hot."}}

    async def main():
        env = environment(tmp_path)
        del env["BRAIN_MCP_TOOLS"]
        server = StdioServerParameters(command=sys.executable, args=["-m", "brain_cli", "--corpus", str(corpus), "mcp"], env=env, cwd=str(tmp_path))
        async with Client(server) as session:
            names = [tool.name for tool in (await session.list_tools()).tools]
            unknown = {name for name in TOOLS if "unknown tool" in (await session.call_tool(name, arguments.get(name, {}))).content[0].text}
            return names, set(TOOLS) - unknown, session.instructions

    names, answered, told = anyio.run(main)
    assert names == offered and answered == callable_ and how in told
