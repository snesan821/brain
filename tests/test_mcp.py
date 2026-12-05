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
TOOLS = ["search", "ask", "why", "recent", "read_note", "remember", "sync", "stats"]
READ_TOOLS = {"search", "ask", "why", "recent", "read_note", "stats"}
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
    env = {"PYTHONPATH": str(ROOT / "src"), "HOME": str(tmp_path / "home"),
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
def test_lists_exactly_the_eight_tools_with_bounded_schemas(tmp_path, corpus, mode):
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
    assert listed == ["search", "ask", "why", "recent", "read_note", "stats"] and refused.is_error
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
