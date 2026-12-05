"""Replace key-shaped strings with [redacted], keeping every line so file:line cites stay exact."""

import re

REDACTED = "[redacted]"
# A key must start at a word edge, so text such as "risk-1026-notes" is left alone.
TOKENS = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join((
    r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
    r"[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
    r"AIza[0-9A-Za-z_-]{30,}",
    r"hf_[A-Za-z0-9]{30,}",
    r"xai-[A-Za-z0-9]{20,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{30,}",
    r"glpat-[A-Za-z0-9_-]{20,}",
    r"npm_[A-Za-z0-9]{30,}",
    r"xox[abprs]-[A-Za-z0-9-]{10,}",
    r"(?:AKIA|ASIA)[0-9A-Z]{16}",
)) + ")")
# Built from parts so this file does not look like a key block itself.
BLOCK_START = re.compile("-----" + "BEGIN" + r" [A-Z0-9 ]*PRIVATE KEY-----")
BLOCK_END = re.compile("-----" + "END" + r" [A-Z0-9 ]*PRIVATE KEY-----")


def redact_lines(lines):
    """Return (lines, counts): each line with keys replaced, and how many keys each line held.

    A private key block is replaced line by line from its first line through its end line, or
    through the line before the next blank line when the end line is missing.
    """
    output, counts = [], []
    inside = False
    for line in lines:
        if inside:
            if not line.strip():
                inside = False
            else:
                output.append(REDACTED)
                counts.append(0)
                inside = not BLOCK_END.search(line)
                continue
        if BLOCK_START.search(line):
            output.append(REDACTED)
            counts.append(1)
            inside = not BLOCK_END.search(line)
            continue
        replaced, count = TOKENS.subn(REDACTED, line)
        output.append(replaced)
        counts.append(count)
    return output, counts


def redact_text(text):
    lines, counts = redact_lines(text.split("\n"))
    return "\n".join(lines), sum(counts)
