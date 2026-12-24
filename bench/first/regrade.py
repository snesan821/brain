"""Grade recorded answers again with the corrected cleaning step: python regrade.py RECORDED OUT

RECORDED is the folder of the finished test and is only read. Where the corrected cleaning (../number1/grade.py) shows the judge
the same text as before, the recorded verdict stands. Where it does not, the judge reads the answer again. OUT gets one line for
each of these. NUMBER1_RUN is a folder for the judge's logs.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "number1"))
from grade import clean, expected, grade


def main():
    recorded, out = map(Path, sys.argv[1:])
    tasks = {task["id"]: task for task in map(json.loads, (recorded / "tasks.jsonl").open())}
    lines, same = [], 0
    for path in sorted((recorded / "runs/final").glob("*/*/result.json")):
        run, before = json.loads(path.read_text()), json.loads((path.parent / "grade.json").read_text())
        task = tasks[run["task"]]
        if "shown" not in before or clean(run["answer"], expected(task)) == before["shown"]:
            same += 1
            continue
        after = grade(task, run["answer"], "judge-again")
        lines.append(dict(arm=run["arm"], task=run["task"], recorded=before["passed"], corrected=after["passed"]))
    out.write_text("".join(json.dumps(line) + "\n" for line in lines))
    print("same text for the judge, or no judge:", same, "judged again:", len(lines), "now right:", sum(line["corrected"] for line in lines))


if __name__ == "__main__":
    main()
