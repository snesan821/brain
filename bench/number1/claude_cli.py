"""One headless `claude -p` call without tools, for the judge, the question writer and the loaders of other tools.

A library for this test only: it is imported, it listens nowhere. At most as many calls run at once, over all
processes, as the number in slots/limit says. Every call is written to logs/calls-TAG.jsonl with its tokens and time.
"""
import contextlib
import fcntl
import json
import os
import pwd
import re
import subprocess
import tempfile
import time
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
SLOTS = RUN / "slots"
HAIKU, SONNET = "claude-haiku-5-5", "claude-sonnet-5-6"
LIMITED = re.compile(r"usage limit|rate limit|limit reached|hit your .*limit|overloaded|too many requests|\b429\b|\b529\b", re.I)


class Limited(RuntimeError):
    """The plan or the service asks for a pause."""


@contextlib.contextmanager
def slot():
    SLOTS.mkdir(exist_ok=True)
    while True:
        limit = int((SLOTS / "limit").read_text()) if (SLOTS / "limit").exists() else 12
        for number in range(limit):
            file = (SLOTS / f"{number:03d}").open("w")
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                file.close()
                continue
            try:
                yield
            finally:
                file.close()
            return
        time.sleep(0.3)


def environment():
    env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "PYTHON", "VIRTUAL_ENV"))}
    return dict(env, HOME=pwd.getpwuid(os.getuid()).pw_dir, MCP_CONNECTION_NONBLOCKING="0", ENABLE_TOOL_SEARCH="false", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
                DISABLE_TELEMETRY="1", DISABLE_ERROR_REPORTING="1", DISABLE_AUTOUPDATER="1", TMPDIR=str(RUN / "tmp"),
                CLAUDE_CODE_MAX_OUTPUT_TOKENS="32000")


def tokens(result):
    """Input with cache reads and writes counted once, and output with thinking, over all models of a run."""
    models = result["modelUsage"].values()
    read, written = (sum(m[k] for m in models) for k in ("cacheReadInputTokens", "cacheCreationInputTokens"))
    return dict(input_tokens=sum(m["inputTokens"] for m in models) + read + written, cached_input_tokens=read,
                cache_write_input_tokens=written, output_tokens=sum(m["outputTokens"] for m in models))


def ask(system, prompt, *, model=HAIKU, effort="medium", tag="misc", schema=None, timeout=600, attempts=4):
    """The model's reply as text, or as a dict when a JSON schema is given."""
    command = ["taskset", "-c", "0-15", "claude", "-p", "--model", model, "--effort", effort, "--system-prompt", system or "Follow the request exactly.",
               "--tools", "", "--strict-mcp-config", "--setting-sources", "", "--permission-mode", "dontAsk",
               "--no-session-persistence", "--disable-slash-commands", "--output-format", "json"]
    # taskset: a loader that is kept on a few cores must not hold the waiting client there as well
    if schema:
        command += ["--json-schema", json.dumps(schema)]
    error = None
    for attempt in range(attempts):
        with slot(), tempfile.TemporaryDirectory(prefix="ask-", dir=RUN / "tmp") as home:
            start = time.perf_counter()
            try:
                done = subprocess.run(command, input=prompt.encode(), cwd=home, env=environment(), capture_output=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                error = "timeout"
                continue
            seconds = time.perf_counter() - start
        try:
            result = json.loads(done.stdout)
            result = result[-1] if isinstance(result, list) else result
        except ValueError:
            error = (done.stdout + done.stderr).decode(errors="replace")[-400:]
            result = None
        bad = result is None or result.get("is_error")
        with (RUN / f"logs/calls-{tag}.jsonl").open("a") as log:
            print(json.dumps(dict(at=time.time(), seconds=seconds, model=model, ok=not bad, usage=None if result is None else tokens(result),
                                  chars=len(prompt))), file=log, flush=True)
        if not bad:
            value = result.get("structured_output") if schema else result["result"]
            if value is not None:
                return value
            error = "no structured output: " + str(result.get("result"))[:200]
            continue
        error = str(result.get("result")) if result else error
        if LIMITED.search(error or ""):
            with (RUN / "logs/limits.log").open("a") as log:
                print(time.ctime(), tag, error[:300], file=log, flush=True)
            time.sleep(1200)
        else:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"no reply after {attempts} attempts: {error}")
