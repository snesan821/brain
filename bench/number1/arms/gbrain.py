"""gbrain v0.60.879.0 (3ea8190), its local PGLite engine with free local embeddings (nomic-embed-text through a private Ollama).

load HISTORY   gbrain init --pglite --embedding-model ollama:nomic-embed-text, then gbrain import --no-embed on the plain notes
embed HISTORY  gbrain embed --stale
start [HISTORY...] / stop   one shared local HTTP server per history: a PGLite brain can be open in one process only, and
               docs/mcp/CLAUDE_DESKTOP.md, Option B, gives this as the way for several sessions
mcp HISTORY    that server with a read-only token

The conversation archive, the background upkeep and telemetry are off. Everything else is what init chose.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
STORES = RUN / "stores/gbrain"
GBRAIN = str(RUN / "tools/gbrain/gbrain")
SURFACE = ["--surface", "starter", *(["--advertise", os.environ["GBRAIN_ADVERTISE"]] if "GBRAIN_ADVERTISE" in os.environ else [])]


def env(hid):
    return dict(PATH=f"{RUN}/tools/gbrain/package/bin:/usr/bin:/bin", HOME=str(STORES / hid), GBRAIN_TELEMETRY="off", TMPDIR=str(RUN / "tmp"),
                OLLAMA_BASE_URL=os.environ.get("EMBED_URL", "http://localhost:18199/v1"), LANG="C.UTF-8")


def call(hid, *args, timeout=7200):
    done = subprocess.run([GBRAIN, *args], env=env(hid), cwd=RUN / "tmp", capture_output=True, text=True, timeout=timeout)
    with (RUN / f"logs/gbrain-{hid}.log").open("a") as log:
        print(args[:2], done.returncode, done.stdout[-3000:], done.stderr[-2000:], file=log)
    if done.returncode:
        raise RuntimeError(f"gbrain {args[0]}: {done.stderr[-500:]}")
    return done.stdout


def port(hid):
    names = sorted(p.name for p in (RUN / "corpora").iterdir())
    return 18200 + names.index(hid)


def load(hid):
    if (STORES / f"{hid}.imported").exists() or (STORES / f"{hid}.json").exists():
        return
    shutil.rmtree(STORES / hid, ignore_errors=True)
    (STORES / hid).mkdir(parents=True)
    start = time.time()
    call(hid, "init", "--pglite", "--embedding-model", "ollama:nomic-embed-text", "--embedding-dimensions", "768")
    call(hid, "transcripts", "archive", "off")
    call(hid, "config", "set", "maintenance.auto", "false")
    ready = time.time()
    out = call(hid, "import", str(RUN / f"corpora/{hid}/plain"), "--no-embed")
    seconds = time.time() - ready
    token = call(hid, "auth", "create", "agent", "--scopes", "read")
    (STORES / hid / "token").write_text(re.search(r"gbrain_[A-Za-z0-9_\-]+", token).group())
    counts = re.findall(r"(\d+) (pages imported|chunks created)", out)
    (STORES / f"{hid}.imported").write_text(json.dumps(dict(
        tool="gbrain", version="v0.60.879.0 (3ea8190)", history=hid, notes=counts, seconds=seconds, init_seconds=ready - start,
        llm_calls=0, llm_input_tokens=0, llm_output_tokens=0, settings="PGLite, ollama:nomic-embed-text, mode chosen by init")))
    print(hid, counts, round(seconds), flush=True)


def embed(hid):
    """The vectors, on the graphics card and behind its lock, because the same model on three busy cores took hours."""
    if (STORES / f"{hid}.json").exists() or not (STORES / f"{hid}.imported").exists():
        return
    start = time.time()
    call(hid, "embed", "--stale")
    receipt = json.loads((STORES / f"{hid}.imported").read_text())
    receipt["embed_seconds_on_graphics_card"] = time.time() - start
    receipt["seconds"] += time.time() - start
    (STORES / f"{hid}.json").write_text(json.dumps(receipt))
    print("embedded", hid, round(time.time() - start), flush=True)


def start(hid):
    log = (RUN / f"logs/gbrain-serve-{hid}.log").open("ab")
    process = subprocess.Popen([GBRAIN, "serve", "--http", "--port", str(port(hid)), *SURFACE], env=env(hid), cwd=RUN / "tmp",
                               stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
    with (STORES / "pids").open("a") as f:
        print(process.pid, hid, file=f)
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://localhost:{port(hid)}/health", timeout=2)
            break
        except OSError:
            time.sleep(1)
    print("started", hid, port(hid), flush=True)


def stop():
    file = STORES / "pids"
    for line in file.read_text().splitlines() if file.exists() else []:
        try:
            os.killpg(int(line.split()[0]), signal.SIGTERM)
        except ProcessLookupError:
            pass
    file.unlink(missing_ok=True)


if __name__ == "__main__":
    command, names = sys.argv[1], sys.argv[2:]
    if command == "mcp":
        print(json.dumps(dict(type="http", url=f"http://localhost:{port(names[0])}/mcp",
                              headers=dict(Authorization="Bearer " + (STORES / names[0] / "token").read_text()))))
    elif command == "stop":
        stop()
    else:
        for name in names or [p.stem for p in sorted(STORES.glob("*.json"))]:
            globals()[command](name)
