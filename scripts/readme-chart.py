#!/usr/bin/env python3
"""Render the README chart from the scored-index Quora job report."""

import argparse
from io import BytesIO
from pathlib import Path

from matplotlib.figure import Figure
from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
REPORT = "brain-speed-4.final.md"
LABELS = {
    "Brain plain BM25": "Brain scored BM25",
    "Brain keyword": "Brain scored keyword",
    "Brain hybrid": "Brain hybrid",
    "PISA (re-measured)": "PISA",
}
INK = "#182832"
MUTED = "#435866"
BACKGROUND = "#f7f8f7"
DPI = 120


def plot(fig, rows, bottom, title, note, metric, descending):
    fig.text(0.055, bottom + 0.347, title, size=32, weight="bold", color=INK)
    fig.text(0.055, bottom + 0.314, note, size=23, color=MUTED)
    ax = fig.add_axes((0.055, bottom, 0.89, 0.29), frame_on=False)
    ax.set_axis_off()
    ax.set_ylim(-0.5, len(rows) - 0.5)
    ax.set_xlim(0, 1)
    ordered = sorted(rows, key=lambda row: float(row[metric].replace(",", "")), reverse=descending)
    maximum = max(float(row[metric].replace(",", "")) for row in rows)
    for y, (name, latency, qps) in enumerate(reversed(ordered)):
        label = latency if metric == 1 else qps
        width = 0.37 * float(label.replace(",", "")) / maximum
        color = "#007466" if name.startswith("Brain") else "#2f4657" if name == "PISA" else "#a5b6bc"
        ax.barh(y, 0.37, left=0.485, height=0.45, color="#e7ebeb")
        ax.barh(y, width, left=0.485, height=0.45, color=color)
        weight = "bold" if name.startswith("Brain") or name == "PISA" else "normal"
        ax.text(0, y, name, va="center", size=24, color=INK, weight=weight)
        ax.text(1, y, label, ha="right", va="center", size=24, color=INK, weight=weight)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", type=Path, default=ROOT / "inputs")
    parser.add_argument("--output", type=Path, default=ROOT / "docs/benchmarks-beir-quora.png")
    args = parser.parse_args()
    report = (args.inputs / REPORT).read_text(encoding="utf-8").splitlines()
    rows = []
    # Lines 7–13 are the seven scored-index test results in the report.
    for line in report[6:13]:
        name, p50, _, qps, _ = (cell.strip() for cell in line.strip("|").split("|"))
        rows.append((LABELS.get(name, name), p50, qps))
    if len(rows) != 7:
        parser.error(f"expected seven results in {REPORT}:7–13")

    fig = Figure(figsize=(10, 14), dpi=DPI, facecolor=BACKGROUND)
    fig.text(0.055, 0.949, "Search on BEIR Quora", size=43, weight="bold", color=INK)
    fig.text(0.055, 0.914, "Dell XPS 15 · Intel i7-11800H · Dec 8, 2026", size=24, color=MUTED)
    fig.text(0.055, 0.882, "Scored-index run · Brain’s scored postings are opt-in", size=22, color=MUTED)
    plot(fig, rows, 0.487, "Median latency (p50)", "Milliseconds · one client · lower is better", 1, False)
    plot(fig, rows, 0.056, "Throughput (QPS)", "Queries per second · 16 clients · higher is better", 2, True)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    with BytesIO() as rendered:
        fig.savefig(rendered, format="png", dpi=DPI)
        rendered.seek(0)
        with Image.open(rendered) as chart:
            chart.convert("RGB").save(args.output, dpi=(DPI, DPI), optimize=True)


if __name__ == "__main__":
    main()
