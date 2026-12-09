#!/usr/bin/env python3
"""Check the cited BEIR Quora results in the README against their report rows."""

import argparse
from decimal import Decimal
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
TABLE = re.compile(r"^<!-- quora-results -->\n(.*?)\n<!-- /quora-results -->$", re.M | re.S)
CITE = re.compile(r"<!-- ([\w.-]+\.md):([1-9][0-9]*) -->$")
NUMBER = re.compile(r"[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?")
METRICS = ("p50 (ms)", "QPS", "NDCG@10")
REPORT_COLUMNS = (("p50 (ms)", "p50 ms"), ("QPS@16", "QPS @16"), ("NDCG@10",))


def cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def value(cell):
    cell = cell.strip("*")
    return Decimal(cell.replace(",", "")) if NUMBER.fullmatch(cell) else None


def check(readme, inputs):
    tables = TABLE.findall(readme.read_text(encoding="utf-8"))
    if len(tables) != 1:
        return ["expected one table between the quora-results markers"]
    header, separator, *rows = tables[0].splitlines()
    if cells(header) != ["Engine", *METRICS] or not re.fullmatch(r"[| :\-]+", separator):
        return ["invalid Quora table header or separator"]
    if not rows:
        return ["the Quora table has no results"]

    errors = []
    reports = {}
    for row in rows:
        engine, *numbers = cells(row)
        cite = CITE.search(engine)
        label = engine.split("<!--", 1)[0].strip()
        if not cite or not row.startswith("|") or not row.endswith("|") or len(numbers) != len(METRICS):
            errors.append(f"{label}: expected three metric values and a report filename:line citation ({row})")
            continue

        filename, line = cite.groups()
        source = f"{filename}:{line}"
        try:
            if filename not in reports:
                reports[filename] = (inputs / filename).read_text(encoding="utf-8").splitlines()
            before = reports[filename][:int(line) - 1]
            report_row = cells(reports[filename][int(line) - 1])
            report_header = next(
                cells(candidate) for candidate in reversed(before)
                if candidate.startswith("|") and "NDCG@10" in candidate
            )
            indexes = [next(i for i, name in enumerate(report_header) if name in aliases)
                       for aliases in REPORT_COLUMNS]
            expected = [report_row[i] for i in indexes]
        except (OSError, UnicodeError, IndexError, StopIteration) as error:
            detail = str(error) or "missing result row or metric columns"
            errors.append(f"{label}: cannot verify {', '.join(numbers)} at {source}: {detail}")
            continue

        for metric, reported, original in zip(METRICS, numbers, expected, strict=True):
            if value(reported) is None or value(reported) != value(original):
                errors.append(f"{label}, {metric}: README has {reported!r}; {source} has {original!r}")
        for number in re.findall(r"(?<![\w])\d[\d,.]*(?![\w])", label):
            errors.append(f"{label}: number {number!r} outside the metric columns has no citation at {source}")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--readme", type=Path, default=ROOT / "README.md")
    parser.add_argument("--inputs", type=Path, default=ROOT / "inputs")
    args = parser.parse_args()
    try:
        errors = check(args.readme, args.inputs)
    except (OSError, UnicodeError, ValueError) as error:
        errors = [str(error)]
    print("README-NUMBERS: FAIL" if errors else "README-NUMBERS: PASS")
    for error in errors:
        print(f"  {error}")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
