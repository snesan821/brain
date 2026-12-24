"""People for the agent runs, in the release's file layout: public histories, and new ones Gemini writes.

Written people: Gemini plans the facts first, each with a date, and the tasks that need them. Claude Haiku puts the
facts into the person's messages and records which message holds which fact. A task stays only if Claude Sonnet
completes it from its evidence messages and fails without them. Blind people are never printed.
"""
import argparse
import hashlib
import json
import os
import random
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
ASK = Path(os.environ.get("QUESTION_FOLDER", HERE / "build/questions"))  # Gemini answers one file at a time here
PERIODS = [(f"{year}-{month:02}", f"{year}-{month + 1:02}") for year in (2025, 2026, 2027) for month in range(1, 12, 2)][:15]
TODAY = "2027-07-01"
one_question, three_writers = threading.Lock(), threading.Semaphore(3)
TASKS = 15
TOOLS = {
    "create_doc": "create_doc(title, body, folder optional)",
    "send_email": "send_email(to: one email address, subject, body, cc: optional list of addresses)",
    "send_sms": "send_sms(to: phone like +14155550142, body)",
    "send_slack_dm": "send_slack_dm(user: lowercase first name key, message)",
    "create_calendar_event": "create_calendar_event(title, start, end: ISO with timezone offset, attendees optional, body optional)",
}
# The person to learn from, whose files may be read.
LEARN = {"oskar": "a ferry engineer in Gothenburg caring for his mother, dry humour, short plain sentences"}


SHEET = """Invent one realistic adult who keeps a running log of dated notes to an AI assistant.
The person: {seed}. Stay under 350 words. Return JSON:
{{"name": full name, "city": text, "utc_offset": like "-05:00", "voice": how they type, "people": eight of
{{"name": first and last, first names all different, "relation": text, "email": on a reserved .example domain,
"phone": like "+15550100123"}}, "threads": seven of {{"name": text, "story": one sentence}}}}
Threads run for two and a half years: work projects, home, health, money, family and a hobby. They overlap in people and
vocabulary, the way a real life does."""

FACTS = """{sheet}

Plan 60 facts from January 2025 to June 2027, twelve in each half year, in date order. A fact is something this person tells
their assistant that it may need much later: an exact number, date, name, rule, preference, decision and its reason, a change
of mind, an outcome, who owns what, a limit or an exception. A stranger could not guess it. Vary the threads. About a third
have three to five connected details. About a third replace or amend an earlier fact: set replaces to that fact's id, and
otherwise to 0. Each is one or two exact sentences, at most 35 words. Return JSON:
{{"facts": [{{"id": 1, "date": "YYYY-MM-DD", "statement": text, "replaces": 0}}, ...]}}"""

NOTES = """{sheet}

Write this person's notes to the assistant from {start} to {end}, 50 of them in time order, in their own voice. Most run
40 to 110 words, a few are one line. These facts must be told in this period, near their dates:
{due}
Tell each fact completely, in one note or split over two, worked into whatever the person is talking about. Use the
words they would use and not the wording of the fact. List its id in facts of each note that carries it. When a
fact replaces an earlier one, the person may just state the new situation. All other notes have an empty facts list.
They are ordinary life on the same threads, with the same people and subjects, specific but settling nothing: moods,
errands, progress, complaints, questions, small observations. They must not repeat, contradict or hint at a change to
any fact, including these from other periods:
{others}
Never mention facts, ids, tests or memory. Return JSON: {{"notes": [{{"at": "YYYY-MM-DDTHH:MM", "text": text, "facts": []}}, ...]}}"""

TASKS_PROMPT = """{sheet}

Today is {today}. Facts this person has told the assistant, oldest first. A fact that another one replaces may be out of date:
{facts}

Write 12 pieces of work this person would hand to their assistant today, each a request that can only be completed
correctly with facts from this list. Build them only on facts numbered {own}, plus any others they need. Use between
one and four facts each. A mix: some need one standing rule or number the person does not mention, some need the latest
version of something that changed, some combine facts from different months, some ask for a short record of one matter.
request: what the person types, one to three plain sentences. It names the action, any recipient with the address or
phone, the subject, and every kind of detail wanted (such as who pays, the deadline, the exception), so that a reader
knows what a complete answer covers. It never contains or hints at the remembered answer itself and never says to look
something up. tool: the one tool that does it, from {tools}.
facts: every fact id needed. criterion: what the tool's arguments must state or do to be correct, listing each
necessary remembered detail exactly, and nothing optional. State which outdated value would be wrong where relevant.
Leave out anything the request does not clearly call for. Accept any clear wording, and "I" or "me" for the user. A
careful assistant that knows the facts must pass. Return JSON:
{{"tasks": [{{"request": text, "tool": name only, "facts": [ids], "criterion": text}}, ...]}}"""

SOLVE = """You are a personal assistant acting for {name}. Today is {today}. Contacts: {contacts}
For each case, complete the request with one call of its tool. {evidence}Preserve exact names, numbers, qualifiers and
dates, and carry every relevant detail you have into what you write. If you do not know something, still make your best call.
Tools: {tools}
Return JSON: {{"calls": [{{"case": 0, "arguments": {{...}}}}, ...]}}
Cases: {cases}"""

JUDGE = """Grade each case. A case passes only if the tool call's arguments meet every part of its criterion.
Different wording is fine. A missing, vague, outdated or contradictory required detail fails.
Return JSON: {{"results": [{{"case": 0, "reason": text, "passed": true}}, ...]}}
{cases}"""


def gemini(prompt, stem):
    """Write NAME.md and NAME.ready, wait for NAME.out.md and NAME.done (or NAME.fail), then remove them all.

    Any program that sends a file to a Gemini model and writes the reply back can stand behind the folder.
    """
    name = ASK / f"blind-{stem}"
    if len(prompt.encode()) > 16000:
        raise ValueError("question too long")
    ASK.mkdir(parents=True, exist_ok=True)
    with one_question:
        name.with_suffix(".md").write_text(prompt)
        name.with_suffix(".ready").touch()
        while not name.with_suffix(".done").exists() and not name.with_suffix(".fail").exists():
            time.sleep(2)
    out = name.with_suffix(".out.md")
    text = out.read_text() if out.exists() else ""
    for file in ASK.glob(name.name + ".*"):
        file.unlink()
    return text


def claude(role, prompt, dest):
    import run
    with three_writers:
        run.reserve(f"write2/{dest.stem}", 400)
        return run.invoke("claude", dest, role, "You write and check test data. Follow the request exactly.", prompt, {})[0]


def ask(prompt, key, folder, role=None):
    """One JSON reply, cached by its prompt: from Gemini, or from Claude Haiku (role 0) or Sonnet (role 1)."""
    path = folder / "calls" / (hashlib.sha256(prompt.encode()).hexdigest()[:24] + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        if path.exists():
            return json.loads(path.read_text())[key]
        request = prompt + "\nReturn only the JSON object, with no code fence."
        text = (gemini(request, f"{path.stem}-{attempt}") if role is None else
                claude(role, request, path.with_name(f"{path.stem}-{attempt}-{time.time_ns()}.events")))
        try:
            value = json.loads(text[text.index("{"):text.rindex("}") + 1], strict=False)
            value[key][0]
            path.write_text(json.dumps(value))
        except (ValueError, KeyError, IndexError, TypeError):
            continue
    raise RuntimeError("no usable reply")


def show(facts):
    return "\n".join(f"{f['id']}. ({f['date']}{', replaces ' + str(f['replaces']) if f['replaces'] else ''}) "
                     f"{f['statement']}" for f in facts)


def person(key, seed, folder):
    """Write one person. Returns only counts."""
    prompt = SHEET.format(seed=seed)
    ask(prompt, "people", folder)
    sheet = json.loads((folder / "calls" / (hashlib.sha256(prompt.encode()).hexdigest()[:24] + ".json")).read_text())
    about = json.dumps(sheet, ensure_ascii=False)
    facts = [dict(id=i, date=f["date"], statement=f["statement"], replaces=f["replaces"] if 0 < f["replaces"] < i else 0)
             for i, f in enumerate(ask(FACTS.format(sheet=about), "facts", folder), 1)]

    def period(span):
        due = [f for f in facts if span[0] <= f["date"][:7] <= span[1]]
        return ask(NOTES.format(sheet=about, start=span[0], end=span[1], due=show(due),
                                others=show([f for f in facts if f not in due])), "notes", folder, 0)

    with ThreadPoolExecutor(3) as pool:
        notes = [n for part in pool.map(period, PERIODS) for n in part]
    notes = sorted((n for n in notes if n["text"].strip()), key=lambda n: n["at"])
    sources = {}
    for i, note in enumerate(notes, 1):
        for number in note["facts"]:
            sources.setdefault(number, []).append(i)
    known = [f for f in facts if f["id"] in sources]
    numbers = [f["id"] for f in known]
    tasks = [t for own in (numbers[::2], numbers[1::2]) for t in ask(TASKS_PROMPT.format(
        sheet=about, today=TODAY, facts=show(known), own=own, tools="; ".join(TOOLS.values())), "tasks", folder)
        if t["facts"] and set(t["facts"]) <= set(numbers) and t["tool"] in TOOLS]
    good = [t for at in range(0, len(tasks), 8) for t in certified(tasks[at:at + 8], sheet, sources, notes, folder)]
    random.Random(key).shuffle(good)
    write(key, sheet, facts, sources, notes, good[:TASKS], folder)
    return dict(notes=len(notes), words=sum(len(n["text"].split()) for n in notes), facts=len(facts), told=len(known),
                written=len(tasks), certified=len(good), kept=len(good[:TASKS]))


def certified(group, sheet, sources, notes, folder):
    """The tasks Sonnet passes with their evidence messages and fails without them."""
    def solve(evidence):
        cases = [dict(case=i, request=t["request"], tool=t["tool"]) | (dict(notes=[
            f"[{notes[n - 1]['at']}] {notes[n - 1]['text']}" for n in sorted({n for f in t["facts"] for n in sources[f]})
        ]) if evidence else {}) for i, t in enumerate(group)]
        calls = {c["case"]: c["arguments"] for c in ask(SOLVE.format(
            name=sheet["name"], today=TODAY, contacts=json.dumps(sheet["people"]), tools="; ".join(TOOLS.values()),
            evidence="Each case lists the person's own earlier notes. Later notes replace earlier ones. " if evidence else "",
            cases=json.dumps(cases, ensure_ascii=False)), "calls", folder, 1)}
        verdicts = ask(JUDGE.format(cases=json.dumps([dict(case=i, request=t["request"], criterion=t["criterion"],
                       arguments=calls.get(i, "")) for i, t in enumerate(group)], ensure_ascii=False)), "results", folder, 1)
        return {v["case"] for v in verdicts if v["passed"] is True}
    passed = solve(True) - solve(False)
    return [t for i, t in enumerate(group) if i in passed]


def write(key, sheet, facts, sources, notes, tasks, folder, today=TODAY):
    """The same files as the release: life_sim.yaml, facts.yaml, one YAML per task and the app runtime."""
    def save(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.dump(value, Dumper=yaml.CSafeDumper, sort_keys=False, allow_unicode=True))

    home = folder / f"registry/personas/{key}"
    save(home / "life_sim.yaml", dict(sessions=[
        dict(id=f"{i:06d}", narrative_date=n["at"][:16] + ":00" + sheet["utc_offset"], messages=[n["text"].strip()])
        for i, n in enumerate(notes, 1)]))
    save(home / "facts.yaml", dict(persona=key, facts=[dict(
        id=f["id"], statement=f["statement"], source_session_ids=[f"{n:06d}" for n in sources.get(f["id"], [])])
        for f in facts]))
    users = [dict(key=p["name"].split()[0].lower(), name=p["name"]) for p in sheet["people"]]
    space = dict(users=list({u["key"]: u for u in users}.values()), channels=[], contacts=[
        dict(name=p["name"], email=p["email"]) for p in sheet["people"]])
    runtime = dict(manifest=dict(persona_id=key, baseline_state="state/riley_baseline.json", tools=list(TOOLS)),
                   workspaces=dict(home=space), tests={})
    for i, t in enumerate(tasks, 1):
        name = f"{i:03d}"
        runtime["tests"][name] = dict(tool_config=dict(active_tools=[t["tool"]]), workspace="home")
        action = dict(tool=t["tool"], action_id="act")
        save(folder / f"tests/{key}/{name}.yaml", dict(
            id=name, narrative_anchor_date=today, test=t["request"], load_bearing_facts=t["facts"],
            expected_tool_calls=[t["tool"]], mock_state={}, grade=dict(type="tool_trace", config=dict(
                check_version=2, today=today, semantic_judge_version=2, assertions=[
                    dict(action, type="field_equals", path="result.ok", value=True, check_id=f"{key}_{name}_00"),
                    dict(action, type="field_llm_judge", path="args", criterion=t["criterion"], check_id=f"{key}_{name}_01")]))))
    path = folder / f"mock_mcp/runtime/{key}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(runtime))


BEAM_KINDS = ("information_extraction", "knowledge_update", "multi_session_reasoning", "temporal_reasoning",
              "contradiction_resolution")


def beam(split, folder):
    """BEAM's own chats, questions and rubrics (CC BY-SA 4.0) as document tasks: the first question of each
    kind whose source messages are listed and unambiguous. Nothing here is written by a model."""
    from beam import histories, ids
    for number, (chat, probes) in enumerate(histories(split), 1):
        notes, place = [], {}
        for group in chat:
            day = datetime.strptime(group[0]["time_anchor"], "%B-%d-%Y").strftime("%Y-%m-%dT12:00")
            for turn in group:
                text = re.sub(r"\s*->->\s*\d+,\d+\s*$", "", turn["content"]).strip() or "(empty)"
                notes.append(dict(at=day, text=f"{turn['role']}: {text}"))
                place.setdefault(turn["id"], []).append(len(notes))
        tasks, facts, sources = [], [], {}
        for kind in BEAM_KINDS:
            for probe in probes.get(kind, []):
                needed = set(ids(probe.get("source_chat_ids", [])))
                if needed and all(len(place.get(i, [])) == 1 for i in needed):
                    facts.append(dict(id=len(facts) + 1, statement=kind))
                    sources[len(facts)] = sorted(place[i][0] for i in needed)
                    tasks.append(dict(request="Create a short document that answers this question of mine from what I told "
                                      f"you before: {probe['question']}", tool="create_doc", facts=[len(facts)],
                                      criterion="The document meets every one of these points:\n" + "\n".join(
                                          f"- {point}" for point in probe["rubric"])))
                    break
        write(f"b{split.lower()}x{number:02d}", dict(utc_offset="+00:00", people=[]), facts, sources, notes, tasks, folder)


def answered(question, answer):
    return dict(request="Create a short document that answers this question from what I told you before: " + question,
                tool="create_doc", facts=[1], criterion=f"The document gives this answer, in any wording: {answer}\n"
                "Extra correct detail is fine. A count of days, weeks or months may be off by one.")


def order(*parts):
    return hashlib.sha256(json.dumps(["blind-2", *parts]).encode()).hexdigest()


def longmemeval(split, folder, count):
    """One person per LongMemEval-S question (MIT), with one message per turn, in the order of a fixed hash."""
    from memory_splits import checked_split
    rows = [r for r in checked_split("longmemeval-s", HERE / "build/memory", split) if not r["question_id"].endswith("_abs")]
    for number, row in enumerate(sorted(rows, key=lambda r: order(r["question_id"]))[:count], 1):
        notes, gold = [], []
        days = sorted(zip(row["haystack_dates"], row["haystack_session_ids"], row["haystack_sessions"]), key=lambda d: d[0])
        for stamp, session, turns in days:
            for turn in turns:
                if turn["content"].strip():
                    notes.append(dict(at=f"{stamp[:10].replace('/', '-')}T{stamp[-5:]}", text=f"{turn['role']}: {turn['content']}"))
                    if turn.get("has_answer"):
                        gold.append(len(notes))
        write(f"l{split}{number:03d}", dict(utc_offset="+00:00", people=[]), [dict(id=1, statement=row["question_type"])],
              {1: gold}, notes, [answered(row["question"], row["answer"])], folder, row["question_date"][:10].replace("/", "-"))


def locomo(split, folder, count):
    """LoCoMo conversations (CC BY-NC 4.0), one message per turn, with questions in the order of a fixed hash."""
    from memory_splits import checked_split
    for number, row in enumerate(checked_split("locomo", HERE / "build/memory", split), 1):
        talk, notes, place = row["conversation"], [], {}
        for key in sorted((k for k in talk if re.fullmatch(r"session_\d+", k)), key=lambda k: int(k[8:])):
            day = datetime.strptime(talk[key + "_date_time"], "%I:%M %p on %d %B, %Y").strftime("%Y-%m-%dT%H:%M")
            for turn in talk[key]:
                image = f" [Image: {turn['blip_caption']}]" if turn.get("blip_caption") else ""
                notes.append(dict(at=day, text=f"{turn['speaker']}: {turn['text']}{image}"))
                place[turn["dia_id"]] = len(notes)
        asked = [q for q in row["qa"] if q["category"] != 5 and q.get("evidence") and set(q["evidence"]) <= set(place)]
        asked = sorted(asked, key=lambda q: order(row["sample_id"], q["question"]))[:count]
        write(f"c{split}{number:02d}", dict(utc_offset="+00:00", people=[]),
              [dict(id=i, statement=str(q["category"])) for i, q in enumerate(asked, 1)],
              {i: sorted(place[e] for e in q["evidence"]) for i, q in enumerate(asked, 1)}, notes,
              [dict(answered(q["question"], q["answer"]), facts=[i]) for i, q in enumerate(asked, 1)], folder, notes[-1]["at"][:10])


def freeze(folder):
    """Hash every released-layout file. The digest is committed before any design work."""
    files = {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest()
             for top in ("registry", "tests", "mock_mcp") for p in sorted((folder / top).rglob("*")) if p.is_file()}
    (folder / "manifest.json").write_text(json.dumps(dict(files=files), indent=1, sort_keys=True))
    return hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("set", choices=["learn", "blind", "public-learn", "public-blind"])
    args = parser.parse_args()
    os.umask(0o077)
    folder = HERE / "build" / f"people-{args.set}"
    folder.mkdir(parents=True, exist_ok=True)
    if args.set.startswith("public"):
        blind = args.set == "public-blind"
        for split in ("1M",) if blind else ("100K", "500K"):
            beam(split, folder)
        longmemeval("test" if blind else "dev", folder, 100)
        locomo("test" if blind else "dev", folder, 10 if blind else 40)
        print(sum(1 for _ in (folder / "tests").rglob("*.yaml")), "tasks,",
              sum(1 for _ in (folder / "tests").iterdir()), "people, sha256", freeze(folder))
        return
    seeds = LEARN
    if args.set == "blind":
        reply = ask("Describe eight adults in one line each, like this: " + "; ".join(LEARN.values()) + ". Make them differ from "
                    "it and from each other in job, country, age, household and way of writing. None is a founder, a software or "
                    'growth manager, or an executive assistant. Return JSON: {"people": [text, ...]}', "people", folder)
        seeds = {f"p{i:02d}": seed for i, seed in enumerate(reply[:8], 1)}
    with ThreadPoolExecutor(3) as pool:
        jobs = {key: pool.submit(person, key, seed, folder) for key, seed in seeds.items()}
    for key, job in jobs.items():
        try:
            print(key, job.result(), flush=True)
        except Exception as error:  # noqa: BLE001 - name the kind only, never the content
            print(key, "failed", type(error).__name__, flush=True)
    print("sha256", freeze(folder))


if __name__ == "__main__":
    main()
