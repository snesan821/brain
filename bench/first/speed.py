"""Times in the quiet pass: python speed.py. Each measurement starts only while the 1-minute load is at most 12, and is repeated if it is above at its end.

1. One `recall` request, old Brain and new Brain in turns, on three histories (search speed).
2. `brain index` and `brain embed` on the processor for three histories, for the score with loading. Writes RUN/loading.json.
"""
import json
import os
import shutil
import sqlite3
import statistics
import subprocess
import time
from pathlib import Path

RUN = Path(os.environ["NUMBER1_RUN"])
ASK = """import json, sys, time
from pathlib import Path
from brain_cli import hybrid, recall, store
from brain_cli.settings import Settings
s = Settings(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
hybrid.load_encoder()
took = []
with store.database(s) as db:
    for text in ("What did we decide about the budget", "Which movie should I watch tonight", "When does the next meeting take place") * 3:
        start = time.perf_counter(); recall.Session().answer(db, text, ["plan", "meeting notes"]); took.append(time.perf_counter() - start)
print(json.dumps(took[3:]))"""


def quiet(work):
    while True:
        while os.getloadavg()[0] > 12:
            time.sleep(5)
        value = work()
        if os.getloadavg()[0] <= 12:
            return value


def env(history, database):
    return dict(os.environ, BRAIN_CORPUS=str(RUN / f"corpora/{history}/plain"), BRAIN_DB=str(database), XDG_CACHE_HOME=str(RUN / "cache/brain-cache"),
                XDG_CONFIG_HOME=str(RUN / "cache/none"))


def main():
    took = {"brain": [], "first": []}
    for _ in range(3):
        for history in ("p-986", "m-sales_manager", "e-02"):
            for name in took:
                took[name].append((history, quiet(lambda: json.loads(subprocess.run(
                    [RUN / f"envs/{name}/bin/python", "-c", ASK, RUN / f"corpora/{history}/plain", RUN / f"stores/brain/{history}/index.sqlite3"],
                    env=env(history, "x"), capture_output=True, text=True, check=True).stdout))))
    for history in ("p-986", "m-sales_manager", "e-02"):
        print(history, "median milliseconds of a request:", {("old" if name == "brain" else "new"): round(1000 * statistics.median(
            v for h, values in took[name] if h == history for v in values)) for name in took}, flush=True)
    spent = {"index": [0, 0], "embed": [0, 0]}
    for history in ("p-986", "w-sales_manager", "n-optech21"):
        for step in spent:
            def work():
                folder = RUN / "tmp/speed"
                if step == "index":
                    shutil.rmtree(folder, ignore_errors=True)
                    folder.mkdir()
                start = time.perf_counter()
                subprocess.run([RUN / "envs/first/bin/brain", step], env=env(history, folder / "x.sqlite3"), capture_output=True, check=True)
                return time.perf_counter() - start
            seconds = quiet(work)
            count = sqlite3.connect(RUN / "tmp/speed/x.sqlite3").execute("SELECT count(*) FROM chunks").fetchone()[0]
            spent[step] = [spent[step][0] + seconds, spent[step][1] + count]
            print(history, step, round(seconds, 1), "s for", count, "passages", flush=True)
    index, embed = (a / b for a, b in spent.values())
    passages = {path.parent.name: sqlite3.connect(path).execute("SELECT count(*) FROM chunks").fetchone()[0] for path in (RUN / "stores/brain").glob("*/index.sqlite3")
                if not path.parent.is_symlink()}
    (RUN / "loading.json").write_text(json.dumps(dict(passages=passages, brain=index + embed, sqlite=index)))
    print("seconds a passage: index", round(index, 5), "embed", round(embed, 5))


main()
