"""Compare two arms on the same tasks: passes, tokens, seconds, combined score and 95% paired ranges."""
import json
import random
import sys
from pathlib import Path

from report import HERE, effective

RECEIPTS = HERE / "paired.jsonl"


def source(person):
    """Riley, Morgan and Alex stand alone. The converted and the written people group by where they come from."""
    return next((name for start, name in (("b100k", "BEAM"), ("b500k", "BEAM"), ("b1m", "BEAM"), ("ldev", "LongMemEval"),
                                          ("ltest", "LongMemEval"), ("cdev", "LoCoMo"), ("ctest", "LoCoMo"),
                                          ("p0", "written")) if person.startswith(start)), person)


def collect(stages):
    rows = []
    for stage in stages:
        for path in sorted((HERE / "build" / stage).glob("*/*/apps/*/*/result.json")):
            row = json.loads(path.read_bytes())
            rows.append(dict(stage=stage, **{k: row[k] for k in ("arm", "persona", "task", "passed", "seconds", "search_ms",
                                                                "usage", "judge", "seen", "crashed") if row.get(k) is not None}))
    if not rows:
        raise ValueError("no local results")
    kept = [json.loads(line) for line in RECEIPTS.read_text().splitlines()] if RECEIPTS.exists() else []
    rows = [row for row in kept if row["stage"] not in stages] + rows
    RECEIPTS.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))


def measure(rows):
    tokens = [r["usage"]["input_tokens"] + r["usage"]["output_tokens"] for r in rows]
    seconds = [r["seconds"] for r in rows]
    passed, n = sum(r["passed"] for r in rows), len(rows)
    return dict(passed=passed, percent=100 * passed / n, tokens=sum(tokens) / n, seconds=sum(seconds) / n,
                calls=sum(len(r["search_ms"]) for r in rows) / n,
                combined=effective(passed, n, sum(seconds), sum(tokens)))


def compare(rows, first, second, rounds=10000, people=False):
    """Differences first minus second, resampling whole tasks so each keeps both of its runs, or whole people."""
    runs = {(r["arm"], r["persona"], r["task"]): r for r in rows}
    if len(runs) != len(rows):
        raise ValueError("duplicate task")
    keys = sorted({key[1:] for key in runs})
    if any((arm, *key) not in runs for key in keys for arm in (first, second)):
        raise ValueError("unpaired task")
    pairs = [(runs[first, *key], runs[second, *key]) for key in keys]
    a, b = (measure([pair[i] for pair in pairs]) for i in (0, 1))
    rng = random.Random(1221)
    units = {}
    for key, pair in zip(keys, pairs):
        units.setdefault(key[0] if people else key, []).append(pair)
    units, draws = list(units.values()), []
    for _ in range(rounds):
        sample = [pair for unit in rng.choices(units, k=len(units)) for pair in unit]
        x, y = (measure([pair[i] for pair in sample]) for i in (0, 1))
        draws.append({k: x[k] - y[k] for k in a})
    ranges = {k: [sorted(d[k] for d in draws)[int(q * rounds)] for q in (.025, .975)] for k in a}
    only = [sum(p[i]["passed"] and not p[1 - i]["passed"] for p in pairs) for i in (0, 1)]
    return dict(tasks=len(pairs), only_first=only[0], only_second=only[1], first=a, second=b,
                difference={k: a[k] - b[k] for k in a}, range95=ranges)


def main():
    if "--collect" in sys.argv:
        collect(sys.argv[sys.argv.index("--collect") + 1:])
    rows = list(map(json.loads, RECEIPTS.read_text().splitlines()))
    for stage in dict.fromkeys(r["stage"] for r in rows):
        group = [r for r in rows if r["stage"] == stage]
        plain = next(arm for arm in ("sqlite-matched", "sqlite-name", "sqlite") if any(r["arm"] == arm for r in group))
        sources = list(dict.fromkeys(source(r["persona"]) for r in group))
        for names in [[name] for name in sources] + ([sources] if len(sources) > 1 else []):
            part = [r for r in group if source(r["persona"]) in names]
            result, clustered = compare(part, "brain", plain), compare(part, "brain", plain, people=True)
            print(f"\n{stage} {'+'.join(names)}: {result['tasks']} tasks, {len({r['persona'] for r in part})} people, only Brain "
                  f"passed {result['only_first']}, only SQLite passed {result['only_second']}")
            if all("seen" in r for r in part):
                print("  every needed message shown: " + ", ".join(
                    f"{arm} {sum(r['seen'] for r in part if r['arm'] == arm)}" for arm in ("brain", plain)))
            for key in result["first"]:
                (low, high), wide = result["range95"][key], clustered["range95"][key]
                print(f"  {key:9} Brain {result['first'][key]:10.2f}  SQLite {result['second'][key]:10.2f}  difference "
                      f"{result['difference'][key]:+10.2f}  95% {low:+.2f} to {high:+.2f}"
                      + (f"  by person {wide[0]:+.2f} to {wide[1]:+.2f}" if wide[0] < wide[1] else ""))
    rounds(rows)


def rounds(rows):
    """The four runs of the same 453 tasks side by side, as a Markdown table."""
    runs = [("blind", "sqlite-name"), ("rematch", "sqlite-matched"), ("rematch", "brain"), ("blind", "brain")]
    if not all(any((r["stage"], r["arm"]) == run for r in rows) for run in runs):
        return
    print("\n| Tasks | Run | Arm | Passed | Tokens | Seconds | Searches |\n| --- | --- | --- | ---: | ---: | ---: | ---: |")
    for name in ("BEAM", "LongMemEval", "LoCoMo", "written", "all"):
        for stage, arm in runs:
            part = [r for r in rows if (r["stage"], r["arm"]) == (stage, arm) and name in ("all", source(r["persona"]))]
            m = measure(part)
            print(f"| {name}, {len(part)} | {stage} | {arm} | {m['passed']} ({m['percent']:.1f}%) | {m['tokens']:,.0f} "
                  f"| {m['seconds']:.2f} | {m['calls']:.2f} |")


if __name__ == "__main__":
    main()
