"""Write the work-note questions: python noteqs.py HISTORY COUNT

1. Notes, or items that several notes mention, are drawn with seed 1222. No search tool takes part.
2. Claude Sonnet writes a question from the drawn excerpts, or passes when they do not support one.
3. Claude Sonnet reads the WHOLE history in parts and lists every passage that bears on each question.
4. With all of those passages, Claude Sonnet confirms or rejects the expected answer. For "absent" nothing may answer it.
5. Claude Haiku answers without any notes. What it gets right that way is dropped.
6. A fixed shuffle and the quota per kind choose the tasks.
"""
import collections
import hashlib
import json
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor

from claude_cli import HAIKU, RUN, SONNET, ask

SEED = 1222
QUOTA = dict(single=8, changed=7, dates=6, joined=7, absent=9)  # for 37
WANT = 1.9  # candidates written per task kept
TEXT = {"type": "string"}
QUESTION = {"type": "object", "properties": {"usable": {"type": "boolean"}, "question": TEXT, "answer": TEXT, "why": TEXT},
            "required": ["usable", "question", "answer", "why"]}
WRITER = """You write test questions for a tool that helps people find things in a folder of work notes. The notes belong to the
person who asks. Write what a team member would really type weeks later: natural, one or two sentences, in your own words, no
file names, no hint at the answer. The question must stand alone, so it names the subject clearly enough that only one answer
is right in the whole folder. The expected answer is short and exact and rests only on the excerpts. Do not ask about trivia
such as links, attendance lists or formatting. If the excerpts do not support a good question of the kind asked for, set
usable to false and leave the rest empty."""
KINDS = dict(
    single="Kind: one fact. Ask for one specific fact stated in the excerpt: a number, a name, a decision, a reason, an owner or a limit.",
    changed="Kind: something that changed. The excerpts are in date order. Ask for the current state of something whose state, plan, value or "
            "decision was different in an earlier excerpt. The expected answer gives the latest state, and names the replaced one as outdated.",
    dates="Kind: dates and order. Ask when something happened, which of two things came first, or how much time lay between two things. The answer "
          "must follow from the dates of the notes or dates inside them. Give the dates in the answer.",
    joined="Kind: several facts joined. Ask one question whose answer needs facts from at least two different excerpts together, not one alone.",
    absent="Kind: never recorded. Ask for a specific detail that a reader would expect to find beside the matters in the excerpt but that is not "
           "stated there and probably nowhere in the notes, for example an amount, a name or a date that was left open. It must sound as "
           "natural as a question that has an answer. The expected answer is: the notes do not say. Put into why what is missing.")
KEY = re.compile(r"[\w.-]+/[\w.-]+#\d+|(?<![\w/])#\d{2,6}\b|github\.com/[\w.-]+/[\w.-]+/(?:issues|pull|discussions)/\d+|news\d{3} [\w-]+"
                 r"|\]\((?:\./|\.\./\d+\w*/)?([\w-]+)\.md\)")


def schema(**fields):
    return {"type": "object", "properties": fields, "required": list(fields)}


def excerpt(doc, at, before=900, after=1500):
    text = doc["text"]
    return f"[note {doc['path']}, dated {doc['date']}: {doc['title']}]\n{text[max(0, at - before):at + after]}"


def shared(docs):
    """Items that two to seven notes mention, with the place in each note."""
    places = collections.defaultdict(dict)
    for i, doc in enumerate(docs):
        for match in KEY.finditer(doc["text"]):
            number = re.search(r"\d+$", match.group())
            key = number.group() if number else match.group().split("/")[-1]
            places[key].setdefault(i, match.start())
    return {key: spots for key, spots in sorted(places.items()) if 2 <= len(spots) <= 7}


def write(hid, docs, count):
    rng = random.Random(f"{SEED}-{hid}")
    groups = shared(docs)
    keys = rng.sample(sorted(groups), len(groups))
    jobs = []
    for kind, quota in QUOTA.items():
        for number in range(round(quota * count / 37 * WANT * dict(changed=3.2, dates=1.6, joined=1.6).get(kind, 1.2))):
            if kind in ("single", "absent") or not keys:
                doc = rng.choice(docs)
                at = rng.randrange(max(1, len(doc["text"]) - 800))
                evidence = excerpt(doc, at, 1500, 2500)
            else:
                spots = groups[keys.pop()]
                evidence = "\n\n".join(excerpt(docs[i], at) for i, at in sorted(spots.items()))
            jobs.append((kind, evidence))

    def one(job):
        kind, evidence = job
        reply = ask(WRITER, f"{KINDS[kind]}\n\nExcerpts:\n\n{evidence}", model=SONNET, tag=f"write-{hid}", schema=QUESTION)
        return dict(kind=kind, evidence=evidence, question=reply["question"], answer=reply["answer"], why=reply["why"]) if reply["usable"] else None

    with ThreadPoolExecutor(8) as pool:
        found = [q for q in pool.map(one, jobs) if q]
    print(hid, "asked for", len(jobs), "written", len(found), collections.Counter(q["kind"] for q in found), flush=True)
    return found


def scan(hid, docs, questions):
    """Every passage of the whole history that bears on a question, by reading all of it."""
    parts, size = [[]], 0
    for doc in docs:
        text = f"=== note {doc['path']}, dated {doc['date']} ===\n{doc['text']}\n"
        for start in range(0, len(text), 150000):
            if size + len(text[start:start + 150000]) > 170000:
                parts.append([])
                size = 0
            parts[-1].append(text[start:start + 150000])
            size += len(parts[-1][-1])
    listing = "\n".join(f"{i}. {q['question']}" for i, q in enumerate(questions))
    want = schema(found={"type": "array", "items": schema(question={"type": "integer"}, date=TEXT, quote=TEXT)})

    def read(part):
        return ask("You check test questions against a folder of notes. Read everything and be exhaustive.",
                   "".join(part) + f"\n\nQuestions:\n{listing}\n\nFor each question list every passage above that answers it, answers a part of it, "
                   "changes the answer or contradicts it. Quote each passage word for word, at most 60 words, with the date of its note. "
                   "Leave out questions with nothing here.", model=SONNET, tag=f"scan-{hid}", schema=want, timeout=900)["found"]

    with ThreadPoolExecutor(4) as pool:
        found = [f for part in pool.map(read, parts) for f in part]
    passages = collections.defaultdict(list)
    for f in found:
        passages[f["question"]].append(f"[{f['date']}] {f['quote']}")
    return passages


def check(hid, question, passages):
    """Whether the expected answer stands against everything found in the whole history."""
    absent = question["kind"] == "absent"
    evidence = question["evidence"] + "\n\nPassages found anywhere in the notes:\n" + "\n".join(passages or ["(none)"])
    reply = ask("You check test questions strictly. Reject when in doubt.",
                f"{evidence}\n\nQuestion: {question['question']}\nExpected answer: {question['answer']}\n\n" +
                ("The question is meant to have NO answer in the notes. Is it true that nothing above states the answer, not even roughly?" if absent else
                 "Is the expected answer correct and complete, is it the only right answer given ALL the evidence including later notes, and is the "
                 "question clear without seeing the excerpts?"),
                model=SONNET, tag=f"check-{hid}", schema=schema(reason=TEXT, good={"type": "boolean"}))
    if not reply["good"]:
        return "rejected"
    if absent:
        return "good"
    blind = ask("Answer from what you know. If you do not know, say so.", question["question"], model=HAIKU, tag=f"blind-{hid}")
    known = ask("You grade answers.", f"Question: {question['question']}\nCorrect answer: {question['answer']}\nGiven answer: {blind}\n\nIs the given "
                "answer correct in substance?", model=SONNET, tag=f"check-{hid}", schema=schema(correct={"type": "boolean"}))
    return "known without notes" if known["correct"] else "good"


def main():
    hid, count = sys.argv[1], int(sys.argv[2])
    if "--choose" in sys.argv:  # again from the checked questions
        meta = json.loads((RUN / "corpora" / hid / "meta.json").read_text())
        choose(hid, json.loads((RUN / f"questions/{hid}-checked.json").read_text()), meta["today"], count)
        return
    root = RUN / "corpora" / hid
    docs = [json.loads(line) for line in (root / "docs.jsonl").open()]
    meta = json.loads((root / "meta.json").read_text())
    draft = RUN / f"questions/{hid}-draft.json"
    draft.parent.mkdir(exist_ok=True)
    if not draft.exists():
        draft.write_text(json.dumps(write(hid, docs, count), ensure_ascii=False, indent=1))
    questions = json.loads(draft.read_text())
    passages = scan(hid, docs, questions)
    with ThreadPoolExecutor(8) as pool:
        verdicts = list(pool.map(lambda pair: check(hid, pair[1], passages.get(pair[0])), enumerate(questions)))
    for i, (q, verdict) in enumerate(zip(questions, verdicts)):
        q.update(verdict=verdict, passages=passages.get(i, []))
    (RUN / f"questions/{hid}-checked.json").write_text(json.dumps(questions, ensure_ascii=False, indent=1))
    print(hid, collections.Counter((q["kind"], q["verdict"]) for q in questions), flush=True)
    choose(hid, questions, meta["today"], count)


def choose(hid, questions, today, count):
    words = lambda q: set(re.findall(r"\w+", q["question"].lower()))
    good = sorted((q for i, q in enumerate(questions) if q["verdict"] == "good" and not any(
        len(words(q) & words(other)) > 0.6 * len(words(q) | words(other)) for other in questions[:i])), key=lambda q: hashlib.sha256(f"{SEED}{q['question']}".encode()).hexdigest())
    chosen = [q for kind, quota in QUOTA.items() for q in [g for g in good if g["kind"] == kind][:round(quota * count / 37)]]
    chosen += [q for q in good if q not in chosen][:max(0, count - len(chosen))]  # another kind fills a gap
    with (RUN / f"questions/{hid}-tasks.jsonl").open("w") as out:
        for i, q in enumerate(chosen, 1):
            print(json.dumps(dict(history=hid, source="Work notes", kind=q["kind"], id=f"{hid}/{i:02d}", today=today, question=q["question"],
                                  answer=q["answer"], grade="judge"), ensure_ascii=False), file=out)
    print(hid, "kept", len(chosen), collections.Counter(q["kind"] for q in chosen), flush=True)


if __name__ == "__main__":
    main()
