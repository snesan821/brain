"""Unicode 14.0.0 query classification shared with the Rust CLI."""

import re
import unicodedata
from functools import cache
from pathlib import Path


def range_pattern(specification):
    ranges = (pair.split("-") for pair in specification.split(","))
    members = "".join(
        f"{re.escape(chr(int(start, 16)))}-{re.escape(chr(int(end, 16)))}"
        for start, end in ranges
    )
    return re.compile(f"[{members}]+")


@cache
def tables():
    lines = Path(__file__).with_name("query_unicode.txt").read_text(encoding="ascii").splitlines()
    data = dict(line.split("=", 1) for line in lines if not line.startswith("#"))
    lower = {}
    for entry in data["lower"].split(","):
        point, mapping = entry.split(":")
        lower[chr(int(point, 16))] = "".join(chr(int(value, 16)) for value in mapping.split("+"))
    return (range_pattern(data["assigned"]), range_pattern(data["word"]),
            range_pattern(data["cased"]), range_pattern(data["ignorable"]), lower)


def words(query):
    assigned, word, _, _, _ = tables()
    # NFC is stable across Unicode versions for characters already assigned in 14.0.
    # Treat later additions as separators before normalization.
    for span in assigned.finditer(query):
        yield from word.findall(unicodedata.normalize("NFC", span.group()))


def lowercase(word):
    _, _, cased, ignorable, lower = tables()
    if "Σ" not in word:
        return "".join(lower.get(char, char) for char in word)

    def neighbor_is_cased(indices):
        for index in indices:
            char = word[index]
            if not ignorable.fullmatch(char):
                return cased.fullmatch(char) is not None
        return False

    result = []
    for index, char in enumerate(word):
        if (char == "Σ"
                and neighbor_is_cased(range(index - 1, -1, -1))
                and not neighbor_is_cased(range(index + 1, len(word)))):
            result.append("ς")
        else:
            result.append(lower.get(char, char))
    return "".join(result)
