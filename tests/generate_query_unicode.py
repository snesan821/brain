"""Regenerate the shared query tables using Python 3.11's Unicode 14.0.0 data."""

import sys
import unicodedata
from itertools import groupby
from pathlib import Path


def ranges(codepoints):
    for _, consecutive in groupby(enumerate(codepoints), key=lambda item: item[1] - item[0]):
        points = [point for _, point in consecutive]
        yield f"{points[0]:x}-{points[-1]:x}"


def final_sigma_context(char):
    # In a word, Final_Sigma ignores case-ignorable characters before checking
    # whether a neighbor is cased. Record the effective property for each character.
    if f"AΣ{char}".lower()[1] == "σ":
        return "cased"
    if f"AΣ{char}A".lower()[1] == "σ":
        return "ignorable"
    return None


def main():
    if unicodedata.unidata_version != "14.0.0":
        sys.exit("This generator requires Unicode 14.0.0 data (Python 3.11).")
    assigned, word, cased, ignorable = [], [], [], []
    lower = []
    for point in range(sys.maxunicode + 1):
        char = chr(point)
        category = unicodedata.category(char)
        if category not in {"Cn", "Cs"}:
            assigned.append(point)
        if category[0] not in "LN":
            continue
        word.append(point)
        context = final_sigma_context(char)
        if context == "cased":
            cased.append(point)
        elif context == "ignorable":
            ignorable.append(point)
        mapped = char.lower()
        if mapped != char:
            lower.append(f"{point:x}:" + "+".join(f"{ord(character):x}" for character in mapped))
    output = Path(__file__).resolve().parents[1] / "src" / "brain_cli" / "query_unicode.txt"
    lines = [
        "# Unicode 14.0.0 query tables. Regenerate with Python 3.11 and tests/generate_query_unicode.py.",
        f"assigned={','.join(ranges(assigned))}",
        f"word={','.join(ranges(word))}",
        f"cased={','.join(ranges(cased))}",
        f"ignorable={','.join(ranges(ignorable))}",
        f"lower={','.join(lower)}",
    ]
    output.write_text("\n".join(lines) + "\n", encoding="ascii")


if __name__ == "__main__":
    main()
