#!/usr/bin/env python3
"""Compare the README benchmark table with the committed Quora and memory reports."""

import argparse
import csv
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def table_row(report, prefix):
    matches = [line for line in report.splitlines() if line.startswith(f"| {prefix}")]
    if len(matches) != 1:
        raise ValueError(f"expected one report row for {prefix}")
    return [cell.strip() for cell in matches[0].strip("|").split("|")]


def shown(row):
    """A score for the table. Where the report counts whole questions, the percentage comes from the count."""
    if not row["complete"]:
        return f"{Decimal(row['percent']).normalize()}%"
    percent = f"{100 * Decimal(row['complete']) / Decimal(row['questions']):.2f}"
    if Decimal(percent) != Decimal(row["percent"]):
        raise ValueError(f"{row['system']}: {row['complete']} of {row['questions']} is {percent}%, not {row['percent']}%")
    return f"{percent}% ({row['complete']}/{row['questions']})"


def expected_rows(inputs):
    speed = (inputs / "REPORT.md").read_text(encoding="utf-8")
    brain = table_row(speed, "Brain optimized ")
    pisa = table_row(speed, "PISA with optimized reader ")
    source = "[Dec 11, 2026 · i7-11800H](REPORT.md)"
    for label, column in (("warm median", 1), ("warm p99", 3)):
        yield (f"Quora · {label}", f"{Decimal(brain[column]):.3f} ms",
               f"PISA {Decimal(pisa[column]):.3f} ms", source)
    yield "Quora · queries/s with 16 clients", brain[4], f"PISA {pisa[4]}", source
    verification = inputs / "research/brain-speed-9/verification.json"
    parity = json.loads(verification.read_text(encoding="utf-8"))["reference_comparison"]
    matches = f"{parity['identical']:,}/{parity['queries']:,}"
    yield "Quora · exact rankings", matches, "Brain reference reader", source

    with (inputs / "bench/memory-retrieval-chart.csv").open(encoding="utf-8", newline="") as data:
        scores = {(r["benchmark"], r["system"]): shown(r) for r in csv.DictReader(data) if r["measure"].endswith("@5")}
    for dataset, label, rival, anchor in (
        ("LongMemEval-S", "all required sessions in top 5", "gbrain A2", "longmemeval-s"),
        ("LoCoMo", "fractional turn recall@5", "SuperLazy", "locomo-10"),
    ):
        yield (f"{dataset} · {label}", scores[dataset, "Brain calibrated"], f"{rival} {scores[dataset, rival]}",
               f"[Dec 10, 2026 UTC · i7-11800H](MEMORY-RESULTS.md#{anchor})")


def check(readme, inputs):
    section = readme.read_text(encoding="utf-8").split("## Benchmarks\n", 1)[1]
    rows = [line for line in section.splitlines() if line.startswith("|")]
    if rows[:2] != ["| Benchmark | Brain | Comparison | Brain run and report |", "| --- | ---: | ---: | --- |"]:
        raise ValueError("invalid benchmark header or separator")
    expected = ["| " + " | ".join(row) + " |" for row in expected_rows(inputs)]
    if rows[2:] != expected:
        raise ValueError("expected benchmark rows:\n" + "\n".join(expected))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, default=ROOT / "README.md")
    parser.add_argument("--inputs", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        check(args.readme, args.inputs)
    except (OSError, ValueError, KeyError, IndexError, ArithmeticError) as error:
        print(f"README-NUMBERS: FAIL — {error}")
        return 1
    print("README-NUMBERS: PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
