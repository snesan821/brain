"""Brain at 66924cf, installed with `uv pip install 'brain-notes-cli[mcp,hybrid]'` into its own environment, unchanged.

load HISTORY   brain init on the plain notes, then brain embed
mcp HISTORY    the entry for `brain mcp`, with writing tools hidden (its own read_only setting), because the history is frozen
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
BRAIN = RUN / "envs/brain/bin/brain"
STORES = RUN / "stores/brain"


def settings(hid):
    return {"BRAIN_CORPUS": str(RUN / f"corpora/{hid}/plain"), "BRAIN_DB": str(STORES / hid / "index.sqlite3"),
            "BRAIN_READ_ONLY": "true", "XDG_CONFIG_HOME": str(RUN / "cache/brain-config"), "XDG_DATA_HOME": str(RUN / "cache/brain-data"),
            "XDG_CACHE_HOME": str(RUN / "cache/brain-cache")}


def load(hid):
    if (STORES / f"{hid}.json").exists():
        return
    (STORES / hid).mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, **settings(hid))
    start = time.time()
    for command in (["index"], ["embed"]):
        done = subprocess.run([BRAIN, *command], env=env, cwd=RUN / "tmp", capture_output=True, text=True, check=True)
        print(hid, command, done.stdout[-200:].strip(), done.stderr[-200:].strip(), round(time.time() - start, 1), flush=True)
    seconds = time.time() - start
    (STORES / f"{hid}.json").write_text(json.dumps(dict(
        tool="brain", version="0.2.0 at 66924cf", history=hid, seconds=seconds, llm_calls=0, llm_input_tokens=0, llm_output_tokens=0,
        settings="defaults, hybrid extra, brain embed")))


if __name__ == "__main__":
    if sys.argv[1] == "load":
        for name in sys.argv[2:]:
            load(name)
    else:
        print(json.dumps(dict(command=str(BRAIN), args=["mcp"], env=settings(sys.argv[2]))))
