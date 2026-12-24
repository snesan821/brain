"""Regression checks for the public install and benchmark instructions."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_readme_numbers_match_reports_and_reject_changed_results(tmp_path):
    check = [sys.executable, str(ROOT / "scripts/check-readme-numbers.py")]
    subprocess.run(check, check=True)
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    changed = tmp_path / "README.md"
    counts = {name: f"{100 * complete / questions:.2f}% ({complete}/{questions})"
              for name, complete, questions in (("Brain", 346, 367), ("gbrain", 352, 367))}
    assert f"451 of 470, {100 * 451 / 470:.2f}%" in readme
    for number in ("0.261", "1.493", "7,265", "1,000/1,000", *counts.values(), "68.45%"):
        assert number in readme
        changed.write_text(readme.replace(number, "0"), encoding="utf-8")
        result = subprocess.run([*check, "--readme", changed], capture_output=True, text=True)
        assert result.returncode == 1
        assert "README-NUMBERS: FAIL" in result.stdout


def cli_benchmarks():
    assert "[CLI measurements](benchmarks/RESULTS-cli.md)" in (ROOT / "README.md").read_text(encoding="utf-8")
    return (ROOT / "benchmarks/RESULTS-cli.md").read_text(encoding="utf-8").split("## Benchmarks\n", 1)[1]


def test_benchmark_reports_workloads_and_variance():
    section = cli_benchmarks()
    rows = [line.strip("|").split("|") for line in section.splitlines() if line.startswith("|")]
    header = [cell.strip().lower() for cell in rows[0]]
    count = header.index("result count")
    output = header.index("output format")
    timing_rows = rows[2:]
    assert len(timing_rows) == 6
    assert all(row[count].strip() and row[output].strip() for row in timing_rows)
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


def test_readme_links_the_measured_embedded_search_comparison():
    section = cli_benchmarks()
    assert "Rust `brain find --legacy-fts5`" in section
    assert "embedded BM25" in section
    assert (
        "[On the 522,931-passage BEIR Quora corpus with 1,000 held-out queries on an Intel Core i7-11800H, "
        "Brain BM25 returned warm, single-threaded top-10 results at 0.376 ms p50 (NDCG@10 0.803577); "
        "PISA was the fastest measured rival at 0.234 ms p50.](https://github.com/snesan821/brain/blob/e7ff2e31d692e78692840cdd9c526c1f3de7cbdc/REPORT.md)"
    ) in section


def test_rust_crate_declares_its_minimum_rust_version():
    assert 'rust-version = "1.88"' in (ROOT / "rust" / "Cargo.toml").read_text(encoding="utf-8")


def test_agent_guides_cover_the_rust_binary_and_demo():
    for name in ("AGENTS.md", "llms.txt"):
        text = (ROOT / name).read_text(encoding="utf-8")
        assert "cargo install --locked --git https://github.com/snesan821/brain brain-notes-cli" in text, name
        assert "brain demo" in text, name


def test_ci_requires_the_strace_note_open_check():
    workflow = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "install -y strace" in workflow and 'BRAIN_REQUIRE_STRACE: "1"' in workflow
    assert "check_note_open.py" in (ROOT / "rust" / "tests" / "note_open.rs").read_text(encoding="utf-8")


def test_docs_point_only_at_commits_and_files_that_a_release_contains():
    """A release squashes its development branch, so commits of that branch cannot be checked out later."""
    public = {"8c77d1c", "e9fa28e", "ffa6482", "71ad346", "c3a77d8", "43f3724"}
    for path in [*ROOT.glob("*.md"), *ROOT.glob("bench/**/*.md"), *ROOT.glob("benchmarks/*.md")]:
        if "build" in path.parts or path.name == "PROTOCOL.md":  # the protocol names them as marks in time and says so
            continue
        named = set(re.findall(r"`([0-9a-f]{7})`", path.read_text(encoding="utf-8")))
        assert named <= public, (path.name, named - public)
    assert "cannot be checked out" in (ROOT / "bench/dolphin/PROTOCOL.md").read_text(encoding="utf-8")


def test_the_older_benchmark_code_comes_back_from_the_patch(tmp_path):
    base = subprocess.run(["git", "archive", "8c77d1c", "src", "bench"], cwd=ROOT, capture_output=True)
    if base.returncode:
        pytest.skip("needs the repository's history")
    subprocess.run(["tar", "x", "-C", tmp_path], input=base.stdout, check=True)
    subprocess.run(["git", "init", "-q", tmp_path], check=True)
    subprocess.run(["git", "apply", ROOT / "bench/dolphin/older-runs.patch"], cwd=tmp_path, check=True)
    assert (tmp_path / "bench/dolphin/gbrain_arm.py").is_file() and (tmp_path / "bench/dolphin/run.py").is_file()


def test_the_rematch_is_reported_with_its_limits():
    for name in ("README.md", "bench/dolphin/README.md", "bench/dolphin/RESULTS.md"):
        text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
        assert "SQLite kept its weak matches" in text, name
        assert "loaded its model beforehand" in text or "loaded its model when it started" in text, name
        assert "not all ranking" in text and "about 37 MB" in text, name
