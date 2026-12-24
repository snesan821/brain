"""Draw the histories and the public tasks, and write every history once as plain dated Markdown.

    corpora/ID/plain/...md     what Brain, SQLite, gbrain and the loaders of the other tools read
    corpora/ID/vault/...md     the same notes for the plain-files arm, with an index and links between notes
    corpora/ID/docs.jsonl      the same notes in order, with date, title and (for chats) the turns
    corpora/ID/meta.json       source, kind and the day the questions are asked

Seed 1222. Nothing here looks at any tool's output.
"""
import collections
import csv
import json
import os
import random
import re
import shutil
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

RUN = Path(os.environ.get("NUMBER1_RUN", "number1-run")).resolve()
DATA, OUT = RUN / "data", RUN / "corpora"
SEED = 1222
csv.field_size_limit(10**9)
HF = "https://huggingface.co/datasets"
MEMORA = "academic_researcher business_executive content_writer creative_designer financial_analyst " \
         "management_consultant marketing_manager sales_manager software_engineer startup_founder".split()


def clean(text):
    return re.sub(r"[ \t]+\n", "\n", str(text).replace("\r", "")).strip()


def slug(text, size=50):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:size].strip("-")


def short(text, size=90):
    text = " ".join(str(text).split())
    return text if len(text) <= size else text[:size - 1].rsplit(" ", 1)[0] + "…"


def write(hid, source, kind, today, docs, about):
    """docs: dicts with path, date, title, and turns [(speaker, time, text)] or body."""
    root = OUT / hid
    shutil.rmtree(root, ignore_errors=True)
    lines = []
    for number, doc in enumerate(docs, 1):
        if "turns" in doc:
            said = [f"{speaker}: {text}" if kind == "assistant_chat" else f"**{speaker}** {time}: {text}"
                    for speaker, time, text in doc["turns"]]
            head = f"---\ndate: {doc['date']}\n---\n# {doc['title']}\n\n" + (doc["people"] + "\n\n" if doc.get("people") else "")
            body = head + "\n\n".join(said) + "\n"
        else:
            body = doc["body"]
        path = root / "plain" / doc["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            raise ValueError(f"two notes at {path}")
        path.write_text(body)
        lines.append(json.dumps(dict(id=f"{number:05d}", path=doc["path"], date=doc["date"], title=doc["title"], text=body,
                                     turns=doc.get("turns")), ensure_ascii=False))
    (root / "docs.jsonl").write_text("\n".join(lines) + "\n")
    (root / "meta.json").write_text(json.dumps(dict(id=hid, source=source, kind=kind, today=today, about=about, docs=len(docs))))
    vault(root, docs, about)
    print(hid, len(docs), "notes", sum(len(json.loads(line)["text"]) for line in lines), "characters", flush=True)


def vault(root, docs, about):
    """The notes again with a link to the note before and after, an Index note and, for a large vault, one map per month or day."""
    link = lambda doc: f"[[{doc['path'].removesuffix('.md')}|{doc['title'].replace('[', '(').replace(']', ')').replace('|', '/')}]]"
    for i, doc in enumerate(docs):
        path = root / "vault" / doc["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        near = [f"{word}: {link(docs[j])}" for word, j in (("Previous", i - 1), ("Next", i + 1)) if 0 <= j < len(docs)]
        path.write_text((root / "plain" / doc["path"]).read_text().rstrip("\n") + "\n\n---\n" + " · ".join(near + ["[[Index]]"]) + "\n")
    entry = lambda doc: f"- {doc['date'] or 'undated'} {link(doc)}"
    if len(docs) <= 150:
        listing = "\n".join(map(entry, docs))
    else:
        months = collections.defaultdict(list)
        for doc in docs:
            months[doc["date"][:7]].append(doc)
        if max(map(len, months.values())) > 200:  # then one map per day
            months = collections.defaultdict(list)
            for doc in docs:
                months[doc["date"]].append(doc)
        for month, group in months.items():
            (root / "vault/Maps").mkdir(exist_ok=True)
            (root / f"vault/Maps/{month}.md").write_text(f"# Notes of {month}\n\n" + "\n".join(map(entry, group)) + "\n\n[[Index]]\n")
        listing = "\n".join(f"- [[Maps/{month}]] ({len(group)} notes, {group[0]['date']} to {group[-1]['date']})"
                            for month, group in sorted(months.items()))
    (root / "vault/Index.md").write_text(f"# Index\n\n{about}\n\n{listing}\n")


def memora(period, persona, hid):
    folder = DATA / f"Memora/data/{period}/{persona}"
    docs = []
    for path in sorted((folder / "conversations").glob("session_*.json")):
        row = json.loads(path.read_text())
        turns = [("user" if t["speaker"] == "user_agent" else "assistant", "", clean(t["message"])) for t in row["conversation"]
                 if clean(t["message"])]
        asked = [text for who, _, text in turns if who == "user"]
        title = short(asked[1] if len(asked) > 1 else (asked or ["conversation"])[0], 70)
        docs.append(dict(path=f"{row['date'][:7]}/{row['date']}-{row['session_id']:04d}.md", date=row["date"],
                         title=f"{row['date']} {title}", turns=turns))
    asked = json.loads((folder / f"evaluation_questions_{persona}.json").read_text())["questions"]
    today = next(iter(asked.values()))[0]["question_date"]
    write(hid, "Memora", "assistant_chat", today, docs, "Conversations between the user and their assistant, one note each.")
    tasks = []
    for kind, questions in asked.items():
        for i, q in enumerate(questions, 1):
            checks = [dict(q=e["evaluation_question"], expected=e["expected_answer"], type=e["evaluation_type"])
                      for e in q["evaluation"]["evaluation_questions"]]
            tasks.append(dict(history=hid, source="Memora", kind=kind, id=f"{hid}/{kind[:4]}{i:02d}", today=q["question_date"],
                              question=q["question"], grade="fama", checks=checks))
    return tasks


def evermem(topic, hid, counts):
    docs, last = [], None
    for day in sorted(json.loads((DATA / f"evermem/{topic}/dialogue.json").read_text()), key=lambda d: d["date"]):
        for group, said in sorted(day["dialogues"].items()):
            if said:
                turns = [(m["speaker"], m["time"][11:16], clean(m["dialogue"])) for m in said if clean(m["dialogue"])]
                docs.append(dict(path=f"{group.replace(' ', '-')}/{day['date']}.md", date=day["date"],
                                 title=f"{group} chat {day['date']}", turns=turns))
                last = day["date"]
    write(hid, "EverMemBench", "group_chat", last, docs, "Team chats of a company, one note per group and day.")
    rows = json.loads((DATA / f"evermem/{topic}/qa_{topic}.json").read_text())
    rng, tasks = random.Random(f"{SEED}-{hid}"), []
    for kind, count in counts.items():
        pool = sorted((r for r in rows if r["id"].startswith(kind)), key=lambda r: r["id"])
        for r in rng.sample(pool, count):
            choice = r.get("options")
            tasks.append(dict(history=hid, source="EverMemBench", kind=kind, id=f"{hid}/{r['id']}", today=last,
                              question=r["Q"], options=choice, answer=r["A"], grade="letter" if choice else "judge"))
    return tasks


def groupmem(domain, hid, counts):
    channels = json.loads(next((DATA / f"GroupMemBench/data/final/{domain}").glob("*.json")).read_text())
    days = collections.defaultdict(list)
    for channel, said in channels.items():
        for m in said:
            days[m["timestamp"][:10], channel].append(m)
    docs = []
    for (day, channel), said in sorted(days.items()):
        said.sort(key=lambda m: m["timestamp"])
        turns = [(m["author"], f"({m['phase_name']}) {m['timestamp'][11:16]}", clean(m["content"])) for m in said
                 if clean(m["content"])]
        docs.append(dict(path=f"{slug(channel)}/{day}.md", date=day, title=f"{channel} channel {day}", turns=turns,
                         people="People: " + ", ".join(f"{who} {role}" for who, role in sorted({(m["author"], m["role"]) for m in said}))))
    last = docs[-1]["date"]
    write(hid, "GroupMemBench", "group_chat", last, docs, "Channels of a workplace chat, one note per channel and day.")
    rng, tasks = random.Random(f"{SEED}-{hid}"), []
    for kind, count in counts.items():
        pool = [json.loads(line) for line in (DATA / f"GroupMemBench/questions/{domain}/{kind}.jsonl").read_text().splitlines()]
        for r in rng.sample(pool, count):
            tasks.append(dict(history=hid, source="GroupMemBench", kind=kind, id=f"{hid}/{r['id']}", today=last,
                              question=f"(I am {r['asking_user_id']}.) {r['question']}", answer=str(r["answer"]), grade="judge"))
    return tasks


def personamem(rows, person, hid, count):
    link = rows[0]["chat_history_32k_link"]
    file = DATA / "pm2" / Path(link).name
    if not file.exists():
        subprocess.run(["curl", "-sfL", f"{HF}/bowen-upenn/PersonaMem-v2/resolve/ed956dea/{link}", "-o", file], check=True)
    # The first message is the whole persona in clear, which is the answer sheet. It is left out.
    said = [m for m in json.loads(file.read_text())["chat_history"] if m["role"] != "system" and clean(m["content"])]
    docs, day = [], date(2025, 1, 1)
    for start in range(0, len(said), 8):  # the release has no dates or breaks: eight messages a day keep the order
        group = said[start:start + 8]
        docs.append(dict(path=f"{day.isoformat()}.md", date=day.isoformat(), title=f"{day} {short(group[0]['content'], 70)}",
                         turns=[(m["role"], "", clean(m["content"])) for m in group]))
        day += timedelta(days=1)
    write(hid, "PersonaMem-v2", "assistant_chat", day.isoformat(), docs, "Conversations between the user and their assistant.")
    rng, tasks = random.Random(f"{SEED}-{hid}"), []
    for i, r in enumerate(rng.sample(rows, count), 1):
        replies = [r["correct_answer"], *json.loads(r["incorrect_answers"])]
        rng.shuffle(replies)
        asked = json.loads(r["user_query"].replace("'", '"')) if False else r["user_query"]
        asked = re.sub(r"^\{'role': 'user', 'content': (['\"])(.*)\1\}$", r"\2", asked, flags=re.DOTALL).replace("\\'", "'")
        tasks.append(dict(history=hid, source="PersonaMem-v2", kind=("updated " if r["updated"] == "True" else "") + r["pref_type"],
                          id=f"{hid}/{i:02d}", today=day.isoformat(), question=asked, options=dict(zip("ABCD", replies)),
                          answer="ABCD"[replies.index(r["correct_answer"])], grade="letter", choose="reply"))
    return tasks


NOTES = {  # repository folder, notes, what it is
    "council": ("rust-lang_leadership-council/minutes", r"20\d\d-\d\d-\d\d", "Minutes of the Rust leadership council."),
    "openjs": ("openjs-foundation_cross-project-council/meetings", r"202[3-6]-\d\d-\d\d", "Minutes of the OpenJS cross project council."),
    "goals": ("rust-lang_project-goals/src/2026", r"\.md$", "Project goals of the Rust project for 2026, one note per goal."),
    "optech": ("optech/_posts/en/newsletters", r"2026-\d\d-\d\d-newsletter\.md$", "Weekly notes on Bitcoin development in 2026."),
    "nodesec": ("nodejs_security-wg/meetings", r"20\d\d-\d\d-\d\d", "Minutes of the Node.js security working group."),
}


def notes(name, hid):
    folder, pattern, about = NOTES[name]
    docs = []
    for path in sorted((DATA / "notes" / folder).rglob("*.md")):
        body = path.read_text(errors="replace")
        if not re.search(pattern, path.name) or not body.strip():
            continue
        found = re.search(r"20\d\d-\d\d-\d\d", path.name)
        head = re.search(r"(?m)^(?:title: *['\"]?|# +)(.+?)['\"]?$", body)
        docs.append(dict(path=str(path.relative_to(DATA / "notes" / folder)), date=found.group() if found else "2026-12-01",
                         title=short(head.group(1) if head else path.stem, 90), body=body))
    docs.sort(key=lambda d: (d["date"], d["path"]))
    write(hid, "Work notes", "notes", "2026-12-21", docs, about)


def main():
    rng = random.Random(SEED)
    rows = collections.defaultdict(list)
    for r in csv.DictReader((DATA / "pm2/benchmark.csv").open()):
        if r["pref_type"] not in ("ask_to_forget", "sensitive_info"):  # there the right reply is the one that uses nothing
            rows[r["persona_id"]].append(r)
    people = sorted((p for p in rows if len(rows[p]) >= 5), key=int)
    drawn = rng.sample(people, 15)
    rest = [p for p in people if p not in drawn]
    chosen = rng.sample(MEMORA, 6)
    # Six were drawn. The last two were dropped before any scored run, because indexing all six did not fit the machine's limits.
    topic, domain = rng.choice(["01", "02", "03", "04", "05"]), rng.choice(["Manufacturing", "Healthcare"])
    pilot = []
    other = [p for p in MEMORA if p not in chosen]
    pilot += memora("weekly", other[0], "pilot-m1")
    pilot += memora("weekly", other[1], "pilot-m2")
    for i, person in enumerate(random.Random("pilot").sample(rest, 4), 1):
        pilot += personamem(rows[person], person, f"pilot-p{i}", 5)
    notes("nodesec", "pilot-n1")
    (RUN / "tasks-pilot-public.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in pilot))
    if "pilot" in sys.argv:
        return
    tasks = [t for persona in chosen[:4] for t in memora("monthly", persona, f"m-{persona}")]
    tasks += evermem(topic, f"e-{topic}", dict(F_SH=26, F_MH=22, F_TP=22, MA_C=20, MA_P=16, MA_U=24))
    # GroupMemBench (drawn: Healthcare) was built and then dropped before any scored run: 30,000 messages were a third of all
    # passages to index on a busy machine. groupmem() stays here as the record.
    for person in drawn:
        tasks += personamem(rows[person], person, f"p-{person}", 5)
    for name in ("council", "openjs", "goals", "optech"):
        notes(name, f"n-{name}")
    (RUN / "tasks-public.jsonl").write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks))
    print(len(tasks), "public tasks", collections.Counter(t["source"] for t in tasks))


if __name__ == "__main__":
    main()
