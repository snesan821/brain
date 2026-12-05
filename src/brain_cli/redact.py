"""Replace key-shaped strings with [redacted], keeping every line so file:line cites stay exact.

The Rust CLI (rust/src/redact.rs) applies the same rules, and both apply them to note text
before indexing, so the index never stores what they replace.
"""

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
# Built from parts so this file does not look like a key block itself. PGP armor adds " BLOCK",
# and PGP 2 wrote SECRET for PRIVATE: -----BEGIN PGP SECRET KEY BLOCK-----.
BLOCK_START = re.compile("-----" + "BEGIN" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----")
BLOCK_END = re.compile("-----" + "END" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)?-----")
FENCE = re.compile(r" {0,3}(?:```|~~~)")
# An armor header line, such as "Version: GnuPG" in a PGP key or "Proc-Type: 4,ENCRYPTED" in PEM,
# and a line of key data, both also when the key is indented or quoted.
ARMOR_HEADER = re.compile(r"[ \t>]*[A-Za-z][A-Za-z0-9-]*: ")
KEY_DATA = re.compile(r"[ \t>]*[A-Za-z0-9+/=]{16,}[ \t]*")


def blank(line):
    return not line.strip(" \t")


def block_ends(lines):
    """For each line, the index of the last line of a key block that starts there.

    A complete block runs through its end line, as long as no blank line comes first, even past a
    stray code fence. A block with no end line stops before the next blank line or code fence.
    The blank line right after the start line, or after armor header lines that follow it, is part
    of the block when a line of key data follows it: PGP and encrypted PEM keys put one between
    their headers and the key data. Prose after a start line keeps its blank line and stays.
    Built in one backward pass, so many block starts in one note never cost more than one scan.
    """
    size = len(lines)
    # For the lines after index: the next blank line, the blank line after that, the next blank
    # line reached through armor header lines only (or size), the next end line and code fence,
    # whether key data follows the next blank line, and whether the next line is key data.
    blank_at = after_blank = header_blank = end_at = fence_at = size
    data_after_blank = next_is_data = False
    ends = [0] * size
    for index in range(size - 1, -1, -1):
        line = lines[index]
        stop = after_blank if header_blank == blank_at < size and data_after_blank else blank_at
        if BLOCK_END.search(line):
            ends[index] = index
        elif end_at < stop:
            ends[index] = end_at
        else:
            ends[index] = min(stop, fence_at) - 1
        if blank(line):
            after_blank, blank_at, header_blank = blank_at, index, index
            data_after_blank = next_is_data
        elif not ARMOR_HEADER.match(line):
            header_blank = size
        next_is_data = KEY_DATA.fullmatch(line) is not None
        if BLOCK_END.search(line):
            end_at = index
        if FENCE.match(line):
            fence_at = index
    return ends


def redact_lines(lines):
    """Return (lines, counts): each line with keys replaced, and how many replacements each line got.

    A private key block is replaced line by line from its first line through its end line. When
    the end line is missing, it stops at the next blank line or code fence, which stays as it is.
    A blank line that only follows the start line and its armor headers, and comes before key
    data, does not end a block.
    Each replaced block line counts as one replacement.
    """
    lines = list(lines)
    output, counts = [], []
    ends = None
    index = 0
    while index < len(lines):
        line = lines[index]
        if BLOCK_START.search(line):
            if ends is None:
                ends = block_ends(lines)
            last = max(ends[index], index)
            output.extend([REDACTED] * (last - index + 1))
            counts.extend([1] * (last - index + 1))
            index = last + 1
            continue
        replaced, count = TOKENS.subn(REDACTED, line)
        output.append(replaced)
        counts.append(count)
        index += 1
    return output, counts


def redact_text(text):
    """Return the text with keys replaced and the number of replacements.

    A final newline ends the last line, as it does for the indexer, instead of adding an empty one.
    """
    body = text.removesuffix("\n")
    lines, counts = redact_lines(body.split("\n"))
    return "\n".join(lines) + text[len(body):], sum(counts)


def key_shaped(text):
    """Whether text holds anything redact_text would replace."""
    return bool(TOKENS.search(text) or BLOCK_START.search(text))
