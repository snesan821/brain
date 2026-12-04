"""Extract line-addressable Markdown passages and metadata."""

import re
from dataclasses import dataclass
from datetime import date

ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
DECISION = re.compile(
    r"^\s*(?:[-*+]\s+|\d+[.)]\s+)?(?:\*\*|__)?"
    r"(?:decisions?\b|decided\b|we (?:decided|chose|agreed)\b)", re.IGNORECASE,
)
LINK = re.compile(r"\[\[([^\]\n|]+)(?:\|[^\]\n]*)?\]\]|(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)")


@dataclass(frozen=True)
class Passage:
    line: int
    end: int
    heading: str
    date: str | None
    decision: bool
    text: str


def date_in(text):
    for match in ISO_DATE.finditer(text):
        try:
            return date.fromisoformat(match.group()).isoformat()
        except ValueError:
            continue
    return None


def passages(lines, file_date):
    headings = []
    block = []
    fence = None
    characters = 0

    def make_passage():
        heading = headings[-1][1] if headings else ""
        heading_date = next((item[2] for item in reversed(headings) if item[2]), file_date)
        text = "\n".join(value for _, value, _ in block)
        prose = [value for _, value, in_fence in block if not in_fence]
        decision = any(DECISION.match(value) for value in prose)
        decision = decision or any(DECISION.match(item[1]) for item in headings)
        return Passage(block[0][0], block[-1][0], heading,
                       date_in("\n".join(prose)) or heading_date, decision, text)

    for number, line in enumerate(lines, 1):
        marker = FENCE.match(line)
        heading = HEADING.match(line) if fence is None else None
        if block and (heading or (not line.strip() and fence is None)
                      or len(block) >= 15 or characters + len(line) > 1600):
            yield make_passage()
            block.clear()
            characters = 0
        if heading:
            level, label = len(heading[1]), heading[2]
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, label, date_in(label)))
        if line.strip() or fence:
            block.append((number, line, fence is not None or marker is not None))
            characters += len(line)
        if marker and fence is None:
            fence = marker[1]
        elif marker and marker[1].startswith(fence) and not marker[2].strip():
            fence = None
    if block:
        yield make_passage()


def note_links(lines):
    fence = None
    for number, line in enumerate(lines, 1):
        marker = FENCE.match(line)
        if marker:
            if fence is None:
                fence = marker[1]
                continue
            if marker[1].startswith(fence) and not marker[2].strip():
                fence = None
                continue
        if fence is None:
            for match in LINK.finditer(line):
                yield number, (match[1] or match[2]).strip()
