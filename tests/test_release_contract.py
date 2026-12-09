"""Regression checks for the public install and benchmark instructions."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_benchmark_reports_workloads_and_variance():
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("## Benchmarks\n", 1)[1]
    rows = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip().lower() for cell in rows[0]]
    count = header.index("result count")
    output = header.index("output format")
    timing_rows = rows[2:]
    assert len(timing_rows) == 7
    assert all(row[count].strip() and row[output].strip() for row in timing_rows)
    assert any("brain find` (embedded)" in row[0] for row in timing_rows)
    assert any("brain find --legacy-fts5" in row[0] for row in timing_rows)
    baselines = [row[0] for row in timing_rows if "rg" in row[0] or "LIKE" in row[0]]
    assert len(baselines) == 2
    assert all("substring baseline" in name.lower() for name in baselines)
    assert "index-run variance" in section.lower()
    assert "warm Rust and Python" in section


def test_install_explains_replacing_shadowed_binary():
    section = (ROOT / "README.md").read_text(encoding="utf-8").split("### Tell your agent", 1)[0]
    assert "cargo uninstall brain-notes-cli" in section
    assert "uv tool uninstall brain-notes-cli" in section
    assert "PATH" in section
    assert "command -v brain" in section
