"""Verify a benign note read on Linux. Run with Python, strace, and a brain binary."""

import re
import subprocess
import sys
import tempfile
from pathlib import Path


def check(binary, workspace):
    corpus = workspace / "notes"
    corpus.mkdir()
    note = corpus / "ordinary.md"
    note.write_text("Synthetic Markdown.\n", encoding="utf-8")
    trace = workspace / "trace"
    subprocess.run(
        ["strace", "-qq", "-y", "-o", str(trace), "-e",
         "trace=openat,openat2,statx,newfstatat,fstat,read", str(binary), "index",
         "--corpus", str(corpus), "--db", str(workspace / "index.sqlite3")],
        capture_output=True, check=True,
    )
    lines = trace.read_text(encoding="utf-8").splitlines()
    opening = next(
        index for index, line in enumerate(lines)
        if line.startswith(("openat(", "openat2(")) and f'{note.name}"' in line
    )
    assert re.match(r'openat2?\(\d+<[^>]+>, "ordinary\.md",', lines[opening]), (
        "expected a directory-relative note open"
    )
    assert "O_NOFOLLOW" in lines[opening], "note open did not set O_NOFOLLOW"
    match = re.search(r"= (\d+)<[^>]+>$", lines[opening])
    assert match, "note open did not return an annotated file descriptor"
    descriptor = f"{match[1]}<{note}>"
    first_read = next(
        index for index, line in enumerate(lines[opening + 1:], opening + 1)
        if line.startswith(f"read({descriptor},")
    )
    assert any(
        line.startswith(("fstat(", "newfstatat(", "statx(")) and descriptor in line
        for line in lines[opening + 1:first_read]
    ), "the opened note descriptor was read before its metadata was checked"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="brain-note-open-") as directory:
        check(Path(sys.argv[1]).resolve(strict=True), Path(directory).resolve())
    print("note opened relative to directory, without following links, and checked before read")
