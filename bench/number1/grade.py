"""Grade the finished runs of a stage: python grade.py STAGE [--tasks FILE]

Letters are compared without a model. Claude Sonnet 5.6 judges the rest, one answer a call, in random order. It sees the
question, the expected answer and the cleaned reply. It is not told that several tools exist, and cites, paths and tool names
are taken out first, for every tool alike. What the expected answer itself names stays, and so do web addresses: until
December 23, 2026 they were cut too, which made right answers wrong (../first/RESULTS-FIRST.md).
"""
import argparse
import hashlib
import json
import random
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from claude_cli import RUN, SONNET, ask

FAMA_PASS = 0.6
TEXT = {"type": "string"}
WEB = re.compile(r"https?://[^\s<>\"'`]+", re.I)
LINK = re.compile(r"\[\[([^\]|]*\|)?([^\]]*)\]\]")
PATH = re.compile(r"(?:(?<=\s)|(?<=^)|(?<=[(\[`'\",;*]))(?:/?[\w.@-]+/)*[\w.@-]+\.(?:md|sqlite3|db|jsonl)(?::\d+(?:[-–]\d+)?|#L?\d+)?", re.M)
LABEL = r"\b(?:chunk|memory|fact|event|doc|document|page|row|id)[ _-]?(?:id)?[ :#=]+"
SLUGGED = re.compile(r"`(?:[\w.-]+/)+[\w.-]+`|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|" + LABEL + r"[0-9a-f]{6,}\b", re.I)
NAMES = re.compile(r"\b(?:gbrain|brain|obsidian|vault|mem0|hindsight|memory bank|graphiti|zep|letta|honcho|cognee|hatchery|tardigrade|bilinc|"
                   r"supermemory|sqlite|sql|fts5|grep|glob|index\.md)\b", re.I)
EMPTY = re.compile(r"\(\s*(?:see|source|sources|from|cite|cites|notes?|files?)?[\s:,;`*and]*\)|\[\s*[,;`\s]*\]|``", re.I)
FAMA = {"type": "object", "properties": {"answers": {"type": "array", "items": {"type": "object", "properties": {
    "number": {"type": "integer"}, "answer": {"enum": ["yes", "no"]}}, "required": ["number", "answer"]}}}, "required": ["answers"]}
VERDICT = {"type": "object", "properties": {"reason": TEXT, "passed": {"type": "boolean"}}, "required": ["reason", "passed"]}

JUDGE = """You grade a reply to a question about someone's own records. You get the question, the reference answer and the reply.
passed is true when the reply gives the reference answer in substance. Other wording, extra correct detail and other date or
number formats are fine. The reference may explain more than the question asks for: only what the question asks for must be
there. A wrong, missing, vague or contradictory key fact fails, and so does an outdated value given as the current one. When
the reference says that the records do not hold the answer, or that something in the question is not so, the reply passes only
if it says that too and does not offer a made-up or guessed answer as fact. A reply that says it found nothing fails when the
reference has an answer."""
SCORER = """You are an expert evaluator assessing AI assistant responses. Answer each numbered YES/NO evaluation question about the
given response, independently of the others. Be objective and thorough, and judge only what the response says."""


def expected(task):
    """What a right reply may have to say: the reference answer, or the questions that Memora asks about a reply."""
    return " ".join([str(task.get("answer") or ""), *(check["q"] for check in task.get("checks") or ())])


def within(part, text):
    """Whether a text has a part as words of its own."""
    return re.search(rf"(?<![^\W_]){re.escape(part)}(?![^\W_])", text)


def named(found, reference):
    """Whether a reference answer names a path, a stored page or an id, also without its folder, label, heading or line number."""
    name = found.strip("`").lower()
    bare = re.sub(rf"^{LABEL}|(?::\d+(?:[-–]\d+)?)?(?:#.*)?$", "", name, count=1)
    whole = reference.strip().strip(".`")
    return any(part and within(part, reference) for part in (bare, bare.rpartition("/")[2])) or len(whole) > 2 and within(whole, name)


def clean(text, reference=""):
    """The reply without what gives its tool away. Web addresses and whatever the reference names stay."""
    reference, kept = reference.lower(), []

    def keep(found):
        kept.append(found)
        return f"\x00{len(kept) - 1}\x00"

    def cut(instead):
        return lambda match: keep(match[0]) if named(match[0], reference) else instead

    def link(match):
        """The label of a link, and its target too when the reference names it."""
        target, label = (match[1] or "").rstrip("|"), match[2]
        return f"{keep(target)} ({label})" if target and named(target, reference) else label

    text = WEB.sub(lambda match: keep(match[0]), text)
    text = LINK.sub(link, text)
    text = PATH.sub(cut(""), text)
    text = SLUGGED.sub(cut(""), text)
    text = NAMES.sub(cut("notes"), text)
    text = EMPTY.sub("", EMPTY.sub("", text))
    text = re.sub("\x00(\\d+)\x00", lambda match: kept[int(match[1])], text)
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def letter(text):
    found = re.findall(r"answer\W{0,6}(?:is\W{0,4})?\(?([A-D])\b", text, re.I)
    if not found:
        found = re.findall(r"(?m)^\W*([A-D])\W*$", text.strip())
    return found[-1].upper() if found else None


def fama(checks, answers):
    """Memora's own score: presence, less a penalty for stated facts that were deleted or replaced."""
    right = [answers.get(i) == c["expected"] for i, c in enumerate(checks, 1)]
    presence = [r for r, c in zip(right, checks) if c["type"] == "memory_presence"]
    absence = [r for r, c in zip(right, checks) if c["type"] != "memory_presence"]
    share = sum(presence) / len(presence) if presence else 1.0
    return max(0.0, share - len(absence) / len(checks) * (1 - sum(absence) / len(absence)) if absence else share)


def grade(task, answer, tag):
    if not answer.strip():
        return dict(passed=False, reason="no reply")
    if task["grade"] == "letter":
        chosen = letter(answer)
        return dict(passed=chosen == task["answer"], chosen=chosen)
    reply = clean(answer, expected(task))
    if task["grade"] == "fama":
        listing = "\n".join(f"{i}. {c['q']}" for i, c in enumerate(task["checks"], 1))
        got = ask(SCORER, f"QUESTION THE USER ASKED:\n{task['question']}\n\nAI RESPONSE TO EVALUATE:\n{reply}\n\nEVALUATION QUESTIONS:\n{listing}",
                  model=SONNET, tag=tag, schema=FAMA)
        answers = {a["number"]: a["answer"] for a in got["answers"]}
        score = fama(task["checks"], answers)
        return dict(passed=score >= FAMA_PASS - 1e-9, score=score, answers=answers, shown=reply)
    got = ask(JUDGE, f"QUESTION:\n{task['question']}\n\nREFERENCE ANSWER:\n{task['answer']}\n\nREPLY:\n{reply}", model=SONNET, tag=tag, schema=VERDICT)
    return dict(passed=got["passed"], reason=got["reason"], shown=reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage")
    parser.add_argument("--tasks", default=str(RUN / "tasks.jsonl"))
    args = parser.parse_args()
    tasks = {t["id"]: t for t in map(json.loads, Path(args.tasks).read_text().splitlines())}
    cache = RUN / "grades"
    cache.mkdir(exist_ok=True)
    todo = [p for p in sorted((RUN / "runs" / args.stage).glob("*/*/result.json")) if not (p.parent / "grade.json").exists()]
    random.Random(1222).shuffle(todo)
    lock, failed = threading.Lock(), []

    def one(path):
        run = json.loads(path.read_text())
        if run["task"] not in tasks:
            return
        task = tasks[run["task"]]
        key = hashlib.sha256(json.dumps([task["id"], clean(run["answer"], expected(task)), JUDGE, SCORER]).encode()).hexdigest()[:32]
        file = cache / f"{key}.json"
        try:
            if not file.exists():
                file.write_text(json.dumps(grade(task, run["answer"], f"judge-{args.stage}"), ensure_ascii=False))
            (path.parent / "grade.json").write_text(file.read_text())
        except Exception as error:  # noqa: BLE001
            with lock:
                failed.append((run["arm"], run["task"], repr(error)[:200]))

    with ThreadPoolExecutor(12) as pool:
        list(pool.map(one, todo))
    print("graded", len(todo) - len(failed), "failed", failed[:5], len(failed))


if __name__ == "__main__":
    main()
