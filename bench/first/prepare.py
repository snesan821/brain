"""Everything between the public data and the first run, in this order: python prepare.py data | last | practice | tools | mem0

    data       folders, and the data sets at the versions that were used, under $NUMBER1_LAST/data (about 1 GB; $NUMBER1_RUN gets a link)
    last       after corpora.py and the questions of the last test: its two task lists, tasks-pilot.jsonl and tasks.jsonl
    practice   after `draw.py practice` and its questions: practice.jsonl, the 340 tasks that practice and check.py draw from
    tools      $NUMBER1_RUN/envs: Brain as measured (first; also brain, which builds the indexes), as in the third check (fixed) and as here (again)
    mem0       after `draw.py test`: mem0-histories.txt, the 27 histories planned for Mem0, and Mem0's own environment and models

The order on the page (RESULTS-FIRST.md, "Repeat it") says which step comes when. Needs git, curl and uv.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE, ROOT = Path(__file__).resolve().parent, Path(__file__).resolve().parents[2]
RUN, LAST = Path(os.environ["NUMBER1_RUN"]).resolve(), Path(os.environ["NUMBER1_LAST"]).resolve()
DATA = LAST / "data"
BASE = "8c77d1c"  # the public commit that the patches start from
HF = "https://huggingface.co/datasets"
REPOSITORIES = {
    "Memora": ("geniesinc/Memora", "a6493188efc836d6511ed5e4163fe3ba87da30ff"),
    "notes/ipfs_team-mgmt": ("ipfs/team-mgmt", "d8b8c40277510fe327f346385ded0b77c50ca009"),
    "notes/nodejs_TSC": ("nodejs/TSC", "f79333a493cd0382d6f0bc12cf3686b40f31dcda"),
    "notes/nodejs_security-wg": ("nodejs/security-wg", "451e6e32d136e7e3871179ba62bb38c9a28771c4"),
    "notes/openjs-foundation_cross-project-council": ("openjs-foundation/cross-project-council", "26ed5eb2d7f6b586a606f53db7afa578fba9fdef"),
    "notes/optech": ("bitcoinops/bitcoinops.github.io", "93c44d530c305fb90374a44a4d6b182c197271b0"),
    "notes/rust-lang_compiler-team": ("rust-lang/compiler-team", "bf1f457a8f0d8e01958903183f32e648539c6802"),
    "notes/rust-lang_lang-team": ("rust-lang/lang-team", "c45345e32e81e273aab6c805b0d3cd7b1a666045"),
    "notes/rust-lang_leadership-council": ("rust-lang/leadership-council", "72bcc4e12cb9797ce0991b6106b2367bafb8c250"),
    "notes/rust-lang_project-goals": ("rust-lang/rust-project-goals", "cdf6e1e6f4bad39d76262bc2f73bcf0715307847")}
FILES = {f"evermem/{topic}/{name}": f"EverMind-AI/EverMemBench-Dynamic/resolve/a6b210a3/{topic}/{name}"
         for topic in ("01", "02", "03", "04", "05") for name in ("dialogue.json", f"qa_{topic}.json")} | {
         "pm2/benchmark.csv": "bowen-upenn/PersonaMem-v2/resolve/ed956dea/benchmark/text/benchmark.csv"}


def run(*command, **options):
    print("+", *command, flush=True)
    return subprocess.run([str(part) for part in command], check=True, **options)


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def join(target, *parts):
    """One task list from several, in this order. A missing part is an error, not a shorter list."""
    tasks = [task for part in parts for task in rows(part)]
    assert len({task["id"] for task in tasks}) == len(tasks), "a task stands in two lists"
    target.write_text("".join(json.dumps(task, ensure_ascii=False) + "\n" for task in tasks), encoding="utf-8")
    print(target, len(tasks), "tasks")


def data():
    for folder in (RUN, LAST):
        for name in ("logs", "tmp", "slots", "questions", "runs", "corpora", "stores"):
            (folder / name).mkdir(parents=True, exist_ok=True)
    for name, (repository, commit) in REPOSITORIES.items():
        folder = DATA / name
        if not (folder / ".git").exists():
            folder.mkdir(parents=True, exist_ok=True)
            run("git", "init", "-q", folder)
        run("git", "-C", folder, "fetch", "-q", "--depth", "1", f"https://github.com/{repository}", commit)
        run("git", "-C", folder, "checkout", "-q", commit)
    for name, address in FILES.items():
        file = DATA / name
        if not file.exists():
            file.parent.mkdir(parents=True, exist_ok=True)
            run("curl", "-sfL", f"{HF}/{address}", "-o", f"{file}.part")
            Path(f"{file}.part").rename(file)
    if not (RUN / "data").exists():
        (RUN / "data").symlink_to(DATA)


def last():
    join(LAST / "tasks-pilot.jsonl", LAST / "tasks-pilot-public.jsonl", LAST / "questions/pilot-n1-tasks.jsonl")
    join(LAST / "tasks.jsonl", LAST / "tasks-public.jsonl", *(LAST / f"questions/n-{name}-tasks.jsonl" for name in ("council", "openjs", "goals", "optech")))


def practice():
    join(RUN / "practice.jsonl", LAST / "tasks-pilot.jsonl", RUN / "practice-public.jsonl", RUN / "questions/n-tsc23-tasks.jsonl")
    for history in sorted((LAST / "corpora").glob("pilot-*")):  # the pilots of the last test are practice here
        if not (RUN / "corpora" / history.name).exists():
            (RUN / "corpora" / history.name).symlink_to(history)


def tools():
    for name, patch in (("first", "measured.patch"), ("fixed", "third-check.patch"), ("rows", None)):
        source, home = RUN / "tools" / f"brain-{name}", RUN / "envs" / name
        if not source.exists():
            source.mkdir(parents=True)
            archive = run("git", "-C", ROOT, "archive", BASE if patch else "HEAD", stdout=subprocess.PIPE).stdout
            run("tar", "x", "-C", source, input=archive)
            if patch:
                run("git", "init", "-q", source)
                run("git", "-C", source, "apply", HERE / patch)
        if not (home / "bin/brain").exists():
            run("uv", "venv", "-q", "--allow-existing", "--python", "3.12", home)
            run("uv", "pip", "install", "-q", "--python", home / "bin/python", f"{source}[mcp,hybrid]")
    if not (RUN / "envs/brain").exists():
        (RUN / "envs/brain").symlink_to("first")  # the index format is the same


def mem0():
    drawn = list(dict.fromkeys(task["history"] for task in rows(RUN / "test-public.jsonl")))
    notes = [f"n-{name}" for name in "lang21 langdesign triage21 ipfs18 optech21 optech24".split()]
    chosen = [name for name in drawn if name[0] in "mw"] + notes + [name for name in drawn if name[0] == "p"][:13]
    (RUN / "mem0-histories.txt").write_text("\n".join(chosen) + "\n")
    print("histories for Mem0:", len(chosen))
    if "--list" in sys.argv:
        return
    home = RUN / "tools/mem0"
    python = home / "venv/bin/python"
    if not python.exists():
        run("uv", "venv", "-q", "--python", "3.12", home / "venv")
    model = "https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl"
    run("uv", "pip", "install", "-q", "--python", python, "mem0ai==2.2.1", "mcp==2.4.0", "fastembed==0.10.0", "qdrant-client==1.21.0", "spacy==3.8.21", model)
    fetch = "from fastembed import SparseTextEmbedding, TextEmbedding\nTextEmbedding('thenlper/gte-large'); SparseTextEmbedding('Qdrant/bm25')"
    run(python, "-c", fetch, env={**os.environ, "FASTEMBED_CACHE_PATH": str(home / "fastembed"), "HF_HOME": str(home / "hf")})


if __name__ == "__main__":
    dict(data=data, last=last, practice=practice, tools=tools, mem0=mem0)[sys.argv[1]]()
