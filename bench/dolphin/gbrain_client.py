"""One in-memory PGLite engine per process. Use only its local keyword path."""
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / "build"


@contextmanager
def engine():
    home = WORK / "gb-home"
    with subprocess.Popen([home / "package/bin/bun", HERE / "gbrain.ts"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True, cwd=home,
                          env=dict(PATH=os.environ["PATH"], HOME=str(home), TMPDIR=str(WORK/"tmp"))) as process:
        def request(**data):
            print(json.dumps(data), file=process.stdin, flush=True)
            return json.loads(process.stdout.readline())

        try:
            yield request
        finally:
            process.stdin.close()
            if process.wait(timeout=20):
                raise RuntimeError("gbrain failed")
