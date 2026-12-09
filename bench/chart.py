"""Plot the historical and embedded Brain Quora runs as a 1080 × 1350 PNG."""

import argparse
import csv
import io
import json
from pathlib import Path

import matplotlib.pyplot as plt
from PIL import Image

BG, TEXT, MUTED, GRID = "#f4f5f2", "#17272e", "#42545d", "#d6dedc"
COLORS = {"brain": "#08756a", "elastic": "#c25322", "other": "#566c79"}
LABELS = (
    "Brain FTS5", "Brain FTS5 · socket", "SQLite FTS5 OR",
    "Elasticsearch BM25", "Meilisearch", "Typesense", "MongoDB $text",
    "PostgreSQL FTS", "Brain Potion + FTS5", "Brain hybrid · socket",
    "pgvector HNSW", "PostgreSQL hybrid",
)
OFFSETS = (
    (8, 7), (-9, -17), (7, 7), (10, 10), (8, 7), (8, 7),
    (-13, -18), (8, 5), (9, 12), (-16, -15), (-13, -16), (8, 5),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("historical", type=Path, help="Original db-speed-1 chart.csv")
    parser.add_argument("keyword", type=Path, help="Embedded Brain keyword summary JSON")
    parser.add_argument("hybrid", type=Path, help="Embedded Brain hybrid summary JSON")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()

    with args.historical.open() as stream:
        previous = list(csv.DictReader(stream))
    if len(previous) != len(LABELS):
        raise ValueError("Expected all twelve original db-speed-1 chart rows")
    keyword, hybrid = [json.loads(path.read_text()) for path in (args.keyword, args.hybrid)]
    figure = plt.figure(figsize=(10.8, 13.5), dpi=100, facecolor=BG)
    figure.text(0.095, 0.951, "BEIR QUORA  /  LOCAL SEARCH", color=MUTED, fontsize=12, weight="bold")
    figure.text(0.092, 0.898, "Latency and ranking quality", color=TEXT, fontsize=29, weight="bold")
    figure.text(0.095, 0.864, "522,931 passages · 1,000 held-out queries · Intel Core i7-11800H",
                color=MUTED, fontsize=13)
    axis = figure.add_axes((0.105, 0.36, 0.80, 0.455), facecolor=BG)
    axis.set_xscale("log")
    axis.set_xlim(min(keyword["median"]["p50"], hybrid["median"]["p50"]) / 1.9, 650)
    axis.set_ylim(0.19, 0.91)
    ticks = [step for step in (0.01, 0.03, 0.1, 0.3, 1, 3, 10, 30, 100, 300)
             if step > axis.get_xlim()[0]]
    axis.set_xticks(ticks, labels=[f"{step:g}" for step in ticks])
    axis.set_yticks([0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9])
    axis.grid(color=GRID, linewidth=0.85)
    axis.set_axisbelow(True)
    for name, spine in axis.spines.items():
        spine.set_visible(name in ("left", "bottom"))
        spine.set_color(GRID)
    axis.tick_params(colors=MUTED, labelsize=11, length=0, pad=8)
    axis.set_ylabel("NDCG@10 (higher is better)", color=TEXT, fontsize=12, labelpad=10)
    axis.set_xlabel("Median query latency in milliseconds (log scale, lower is better)",
                    color=TEXT, fontsize=12, labelpad=12)

    for i, (row, offset) in enumerate(zip(previous, OFFSETS, strict=True), 1):
        x, y = float(row["p50_ms"]), float(row["ndcg10"])
        color = COLORS["elastic"] if i == 4 else COLORS["other"]
        axis.scatter(x, y, color=color, s=86 if i == 4 else 54,
                     marker="D" if i == 4 else "o", linewidths=0, zorder=3)
        axis.annotate(str(i), (x, y), xytext=offset, textcoords="offset points",
                      color=color, fontsize=11, weight="bold",
                      arrowprops={"arrowstyle": "-", "color": color, "lw": 0.7})
    for result, label, marker, offset in [
        (keyword, "Brain keyword", "o", (12, -55)),
        (hybrid, "Brain hybrid", "^", (9, 16)),
    ]:
        x, y = result["median"]["p50"], result["ndcg10"]
        axis.scatter(x, y, color=COLORS["brain"], marker=marker, s=150,
                     edgecolor=BG, linewidth=0.8, zorder=4)
        axis.annotate(f"{label}  ·  {x:.3f} ms / {y:.3f}", (x, y), xytext=offset,
                      textcoords="offset points", color=COLORS["brain"], fontsize=13,
                      weight="bold", arrowprops={"arrowstyle": "-", "color": COLORS["brain"],
                                                 "lw": 0.85} if marker == "o" else None)

    figure.text(0.095, 0.279, "HISTORICAL COMPARISONS", color=MUTED, fontsize=11, weight="bold")
    for i, label in enumerate(LABELS, 1):
        x = 0.095 if i <= 6 else 0.52
        y = 0.246 - (i - 1) % 6 * 0.027
        color = COLORS["elastic"] if i == 4 else MUTED
        figure.text(x, y, f"{i:>2}", color=color, fontsize=11, weight="bold")
        figure.text(x + 0.035, y, label, color=TEXT, fontsize=12)

    figure.text(0.095, 0.047,
                "Brain measurements Dec 8, 2026. Historical measurements Dec 6–7, 2026.\n"
                "Brain timings cover warm in-process retrieval. Historical engines ran at different loads.",
                color=MUTED, fontsize=10, linespacing=1.6)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=100, facecolor=BG)
    buffer.seek(0)
    with Image.open(buffer) as image:
        rgb = image.convert("RGB")
        Image.frombytes("RGB", rgb.size, rgb.tobytes()).save(args.output, format="PNG")
    plt.close(figure)


if __name__ == "__main__":
    main()
