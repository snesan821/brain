"""Draw the practice histories and the histories of the new test, with the code of the last test (../number1/corpora.py).

    NUMBER1_RUN=/a/folder NUMBER1_LAST=/the/folder/of/the/last/test python draw.py practice|test|more

It needs two files that the last test wrote there, to leave out its people: tasks-pilot-public.jsonl and tasks.jsonl.

Nothing here looks at any tool's output. Seed 1223; the order of the tasks counts too, because plan.py draws from the list. No history of the 413 or 74 tasks of the last test is drawn.
"""
import collections
import csv
import json
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "number1"))
import corpora
from corpora import DATA, MEMORA, RUN, evermem, memora, personamem, short

LAST = Path(os.environ["NUMBER1_LAST"])
USED = "academic_researcher creative_designer marketing_manager software_engineer".split()  # their month was in the last test
ASIDE = {"737", "644", "548", "859", "753", "938", "30", "411", "995", "741", "716", "361", "679", "309", "529"}  # and these people
corpora.SEED = 1223
# folder, file names, what it is; all with an open licence in the repository (Apache 2.0 or MIT, IPFS CC BY-SA 3.0)
NOTES = {
    "lang21": ("rust-lang_lang-team/minutes", r"^2021-", "Minutes of the Rust language team in 2021."),
    "langdesign": ("rust-lang_lang-team/design-meeting-minutes", r"^20\d\d-", "Design meetings of the Rust language team."),
    "triage21": ("rust-lang_compiler-team/content/minutes/triage-meeting", r"2021-", "Weekly meetings of the Rust compiler team in 2021."),
    "ipfs18": ("ipfs_team-mgmt/meeting-notes/2018", r"2018-", "Meeting notes of the IPFS team in 2018."),
    "optech21": ("optech/_posts/en/newsletters", r"^2021-", "Weekly notes on Bitcoin development in 2021."),
    "optech24": ("optech/_posts/en/newsletters", r"^2024-", "Weekly notes on Bitcoin development in 2024."),
    # Second part of the test, for the tools that load without a language model
    "triage23": ("rust-lang_compiler-team/content/minutes/triage-meeting", r"2023-", "Weekly meetings of the Rust compiler team in 2023."),
    "ipfs19": ("ipfs_team-mgmt/meeting-notes/2019", r"2019-", "Meeting notes of the IPFS team in 2019."),
    "optech19": ("optech/_posts/en/newsletters", r"^2019-", "Weekly notes on Bitcoin development in 2019."),
    "optech23": ("optech/_posts/en/newsletters", r"^2023-", "Weekly notes on Bitcoin development in 2023."),
    "tsc23": ("nodejs_TSC/meetings", r"2023-", "Minutes of the Node.js technical steering committee in 2023."),
}


def notes(name, hid):
    """As corpora.notes, but a note without a day in its file name is left out, so that no date is made up."""
    folder, pattern, about = NOTES[name]
    docs = []
    for path in sorted((DATA / "notes" / folder).rglob("*.md")):
        body, day = path.read_text(errors="replace"), re.search(r"20\d\d-\d\d-\d\d", path.name)
        if not re.search(pattern, path.name) or not day or len(body.strip()) < 200:
            continue
        head = re.search(r"(?m)^(?:title: *['\"]?|# +)(.+?)['\"]?$", body)
        docs.append(dict(path=str(path.relative_to(DATA / "notes" / folder)), date=day.group(), title=short(head.group(1) if head else path.stem, 90), body=body))
    docs.sort(key=lambda d: (d["date"], d["path"]))
    corpora.write(hid, "Work notes", "notes", docs[-1]["date"], docs, about)


def people():
    rows = collections.defaultdict(list)
    for r in csv.DictReader((DATA / "pm2/benchmark.csv").open()):
        if r["pref_type"] not in ("ask_to_forget", "sensitive_info"):
            rows[r["persona_id"]].append(r)
    return rows


def save(name, tasks):
    (RUN / name).write_text("".join(json.dumps(t, ensure_ascii=False) + "\n" for t in tasks))
    print(name, len(tasks), collections.Counter(t["source"] for t in tasks), len({t["history"] for t in tasks}), "histories")


def more(rows, known):
    """The second part: 82 instead of 47 histories, so that right answers alone can be settled against plain files."""
    first = [json.loads(line) for line in (RUN / "test-public.jsonl").read_text().splitlines()]
    ids, histories = {t["id"] for t in first}, {t["history"] for t in first}
    fresh = ("financial_analyst", "management_consultant", "sales_manager", "startup_founder")
    tasks = [t for persona in fresh for t in memora("quarterly", persona, f"q-{persona}")]
    for topic in ("02", "04", "05"):  # more questions about the same three companies; the histories stay as they are
        for r_kind, count in dict(F_SH=8, F_MH=8, F_TP=8, MA_C=5, MA_P=5, MA_U=6).items():
            asked = json.loads((DATA / f"evermem/{topic}/qa_{topic}.json").read_text())
            pool = sorted((r for r in asked if r["id"].startswith(r_kind) and f"e-{topic}/{r['id']}" not in ids), key=lambda r: r["id"])
            for r in random.Random(f"more-{topic}-{r_kind}").sample(pool, count):
                tasks.append(dict(history=f"e-{topic}", source="EverMemBench", kind=r_kind, id=f"e-{topic}/{r['id']}", today=next(t["today"] for t in first if t["history"] == f"e-{topic}"),
                                  question=r["Q"], options=r.get("options"), answer=r["A"], grade="letter" if r.get("options") else "judge"))
    pool = sorted((p for p in rows if len(rows[p]) >= 8 and p not in known and f"p-{p}" not in histories), key=int)
    for person in random.Random("more").sample(pool, 27):
        tasks += personamem(rows[person], person, f"p-{person}", 8)
    for name in ("triage23", "ipfs19", "optech19", "optech23"):
        notes(name, f"n-{name}")
    save("more-public.jsonl", tasks)


def main():
    rows = people()
    pilots = [json.loads(line) for line in (LAST / "tasks-pilot-public.jsonl").read_text().splitlines()]
    asked = {t["question"] for t in pilots}
    pilot_people = [p for p in rows if any(r["user_query"] and any(q[:80] in r["user_query"].replace("\\'", "'") for q in asked if len(q) > 40) for r in rows[p])]
    known = ASIDE | set(pilot_people)
    if sys.argv[1] == "practice":
        others = [p for p in MEMORA if p not in "academic_researcher creative_designer marketing_manager software_engineer financial_analyst startup_founder".split()]
        tasks = [t for persona in USED + others[:2] for t in memora("weekly", persona, f"w-{persona}")]
        for person in sorted(set(pilot_people) - ASIDE, key=int):
            tasks += personamem(rows[person], person, f"p-{person}", min(10, len(rows[person])))
        tasks += evermem("01", "e-01", dict(F_SH=12, F_MH=14, F_TP=14, MA_C=10, MA_P=10, MA_U=14))
        # Three months of two people whose single month was in the last test: long enough for sums over a month.
        tasks += [t for persona in ("academic_researcher", "marketing_manager") for t in memora("quarterly", persona, f"q-{persona}")]
        notes("tsc23", "n-tsc23")
        save("practice-public.jsonl", tasks)
        return
    if sys.argv[1] == "more":
        return more(rows, known)
    practice = {json.loads(line)["question"] for line in (RUN / "practice-public.jsonl").read_text().splitlines()} | asked
    last = {json.loads(line)["question"] for line in (LAST / "tasks.jsonl").read_text().splitlines()}
    print("people left out", len(known), sorted(known, key=int))
    rng = random.Random(1223)
    pool = sorted((p for p in rows if len(rows[p]) >= 8 and p not in known), key=int)
    # The four people that neither the last test nor any practice run has used: a month and a week of each, written apart.
    fresh = ("financial_analyst", "management_consultant", "sales_manager", "startup_founder")
    tasks = [t for span in ("monthly", "weekly") for persona in fresh for t in memora(span, persona, f"{span[0]}-{persona}")]
    for topic in ("02", "04", "05"):
        tasks += evermem(topic, f"e-{topic}", dict(F_SH=14, F_MH=14, F_TP=14, MA_C=12, MA_P=10, MA_U=16))
    for person in rng.sample(pool, 30):
        tasks += personamem(rows[person], person, f"p-{person}", 8)
    for name in ("lang21", "langdesign", "triage21", "ipfs18", "optech21", "optech24"):
        notes(name, f"n-{name}")
    before = len(tasks)
    # Only Memora repeats wordings such as "What tasks remain on my todo list": the same words about another life are another task.
    print("questions whose words also occur in practice or in the last test:", sum(t["question"] in practice | last for t in tasks), "of", before)
    save("test-public.jsonl", tasks)


if __name__ == "__main__":
    main()
