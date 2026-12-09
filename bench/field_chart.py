"""Render measured Quora p50 and p95 latencies as a 1080 × 1350 PNG."""

import argparse
import csv
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

NAMES = {
    "brain": "Brain keyword",
    "brain-bm25": "Brain plain BM25",
    "brain-hybrid": "Brain hybrid",
    "brain-scored": "Brain scored keyword",
    "brain-bm25-scored": "Brain scored BM25",
    "brain-hybrid-scored": "Brain scored hybrid",
    "bm25s": "bm25s",
    "duckdb": "DuckDB FTS",
    "elastic": "Elasticsearch",
    "infino": "Infino",
    "lance": "LanceDB",
    "lucene": "Lucene / Anserini",
    "meilisearch": "Meilisearch",
    "opensearch": "OpenSearch",
    "pisa": "PISA",
    "qdrant": "Qdrant BM25",
    "seekstorm": "SeekStorm",
    "sqlite": "SQLite FTS5",
    "tantivy": "Tantivy",
    "typesense": "Typesense",
}
BACKGROUND, TEXT, MUTED, GRID = "#102228", "#eff8f7", "#abc5c7", "#375258"
BRAIN, EMBEDDED, HTTP = "#56dfc6", "#8ea7d7", "#f4b781"


def font(size, *, bold=False):
    file = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(file, size)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    with args.results.open(newline="", encoding="utf-8") as stream:
        rows = [row for row in csv.DictReader(stream)
                if row["run"] == "median" and row["k"] == "10" and row["clients"] == "1"]
    if not rows:
        raise ValueError("No median top-10 latency measurements in CSV")

    image = Image.new("RGB", (1080, 1350), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.text((64, 61), "Quora search latency", font=font(58, bold=True), fill=TEXT)
    draw.text((66, 148), "522,931 passages · 1,000 held-out queries · Intel Core i7-11800H",
              font=font(24), fill=MUTED)
    draw.text((66, 201), "Warm top-10 latency · one client · lower is faster",
              font=font(28, bold=True), fill=BRAIN)

    groups = [(transport, sorted((r for r in rows if r["transport"] == transport),
                                key=lambda r: float(r["p50_ms"])))
              for transport in ("in-process", "loopback HTTP")]
    groups = [(title, group) for title, group in groups if group]
    values = [float(row["p50_ms"]) for row in rows]
    low = 10 ** math.floor(math.log10(min(values) / 1.3))
    high = max(10 ** math.ceil(math.log10(max(float(row["p95_ms"]) for row in rows))), low * 10)
    start, end = 400, 788
    draw.text((915, 256), "p50 ms", font=font(21, bold=True), fill=MUTED, anchor="ra")
    draw.text((1015, 256), "p95 ms", font=font(21, bold=True), fill=MUTED, anchor="ra")

    def x(value):
        return start + (end - start) * math.log(value / low) / math.log(high / low)

    spacing = min(92, 806 // (len(rows) + len(groups)))
    y = 298
    area_bottom = y + spacing * (len(rows) + len(groups)) + len(groups) * 6
    steps = range(math.ceil(math.log10(low)), math.floor(math.log10(high)) + 1)
    for power in steps:
        value = 10**power
        position = x(value)
        draw.line((position, y + 35, position, area_bottom), fill=GRID, width=1)
        draw.text((position, area_bottom + 14), f"{value:g}", font=font(19), fill=MUTED, anchor="mt")

    for title, group in groups:
        draw.text((65, y + 2), "In-process" if title == "in-process" else "Loopback HTTP",
                  font=font(22, bold=True), fill=MUTED)
        y += spacing
        for row in group:
            engine = row["engine"]
            value = float(row["p50_ms"])
            tail = float(row["p95_ms"])
            color = BRAIN if engine.startswith("brain") else HTTP if title == "loopback HTTP" else EMBEDDED
            draw.text((65, y), NAMES.get(engine, engine), font=font(25, bold=engine.startswith("brain")),
                      fill=TEXT, anchor="lm")
            left, right = x(value), x(tail)
            draw.line((left, y, right, y), fill=color, width=3)
            draw.ellipse((left - 7, y - 7, left + 7, y + 7), fill=color)
            draw.ellipse((right - 7, y - 7, right + 7, y + 7), fill=BACKGROUND, outline=color, width=3)
            for x_position, measure in ((915, value), (1015, tail)):
                draw.text((x_position, y), f"{measure:.3f}", font=font(21), fill=TEXT, anchor="rm")
            y += spacing
        y += 6

    draw.text(((start + end) / 2, area_bottom + 47), "Milliseconds · logarithmic scale",
              font=font(21), fill=MUTED, anchor="mt")
    draw.line((65, 1217, 1015, 1217), fill=GRID, width=2)
    draw.text((65, 1248), "Median of three passes per engine. Search through returned IDs.",
              font=font(21), fill=MUTED)
    draw.text((65, 1282), "Filled dot shows p50. Hollow dot shows p95.",
              font=font(21), fill=MUTED)
    image.save(args.output)


if __name__ == "__main__":
    main()
