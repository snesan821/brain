"""Extract line-addressable Markdown passages and metadata."""

import re
from datetime import date
from typing import NamedTuple

from .settings import DEFAULT_PARSE

ISO_DATE = re.compile(r"(?<!\d)\d{4}-\d{2}-\d{2}(?!\d)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
DECISION = DEFAULT_PARSE.decision
UNESCAPED_BRACKET = re.compile(r"(?<!!)\[")

# heading() and link_targets() give the same results as these patterns in linear time.
# Python's backtracking engine needs quadratic time for them on long malformed lines.
#   heading:  ^ {0,3}(#{1,6})[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$
#   links:    \[\[([^\]\n|]+)(?:\|[^\]\n]*)?\]\]|(?<!!)\[[^\]\n]+\]\(([^)\n]+)\)


class Passage(NamedTuple):
    line: int
    end: int
    heading: str
    date: str | None
    decision: bool
    text: str


def heading(line):
    """Return the marks and label of an ATX heading line, or None."""
    indent = len(line) - len(line.lstrip(" "))
    if indent > 3 or line[indent:indent + 1] != "#":
        return None
    rest = line[indent:]
    marks = rest[:len(rest) - len(rest.lstrip("#"))]
    if len(marks) > 6:
        return None
    body = rest[len(marks):]
    label = body.lstrip(" \t")
    gap = len(body) - len(label)
    if not gap:
        return None
    if not label:
        # Only blanks follow the marks; the label is the last blank, as the pattern backtracks.
        return (marks, body[-1]) if gap > 1 else None
    label = label.rstrip(" \t")
    unclosed = label.rstrip("#")
    if len(unclosed) < len(label) and unclosed[-1:] in (" ", "\t"):
        label = unclosed.rstrip(" \t")
    return marks, label


class _Next:
    """Index of the next substring at or after starts that never decrease (len(line) if none)."""

    __slots__ = ("line", "needle", "found")

    def __init__(self, line, needle):
        self.line, self.needle, self.found = line, needle, -1

    def __call__(self, start):
        if self.found < start:
            found = self.line.find(self.needle, start)
            self.found = len(self.line) if found < 0 else found
        return self.found


class _LastClose:
    """Index of the last ] before positions that never decrease (-1 if none)."""

    __slots__ = ("line", "position", "found")

    def __init__(self, line):
        self.line, self.position, self.found = line, None, -1

    def __call__(self, position):
        if position != self.position:
            self.position, self.found = position, self.line.rfind("]", 0, position)
        return self.found


def link_targets(line):
    """Yield wiki-link and inline-link targets in order, as LINK.finditer would match them.

    Each failed start computes the next start where a match is still possible, using
    forward searches whose start positions never decrease, so a line is scanned in
    linear time.
    """
    size = len(line)
    wiki_close, wiki_pipe, label_close, text_close, url_close, wiki_end, text_end = (
        _Next(line, needle) for needle in ("]", "|", "]", "]", ")", "]]", "](")
    )
    wiki_bound, text_bound = _LastClose(line), _LastClose(line)
    position = 0
    while (start := line.find("[", position)) >= 0:
        # [[target]] or [[target|label]]. A match ends at the first ]] after its [[, and
        # its target runs to the first ] or | after the [[.
        wiki_next = size
        ending = wiki_end(start + 2)
        if ending < size:
            stop = min(wiki_close(start + 2), wiki_pipe(start + 2))
            end = None
            if line[stop] == "|":
                close = label_close(stop + 1)
                if close + 1 < size and line[close + 1] == "]":
                    end = close + 2
            elif line[stop + 1] == "]":
                end = stop + 2
            if end is not None and stop > start + 2 and line.startswith("[[", start):
                yield line[start + 2:stop].strip()
                position = end
                continue
            if end is None:
                wiki_next = stop - 1
            else:
                found = line.find("[[", start + 1, stop - 1)
                wiki_next = stop - 1 if found < 0 else found
            # A later start needs no ] between its [[ and that first ]].
            wiki_next = max(wiki_next, wiki_bound(ending) - 1)

        # [text](target), unless the bracket follows "!". The text runs to the first ]
        # after the bracket, which must be followed by (.
        link_next = size
        middle = text_end(start + 2)
        if middle < size:
            close = text_close(start + 1)
            target_end = None
            if close + 1 < size and line[close + 1] == "(":
                target_end = url_close(close + 2)
                if target_end == size:
                    target_end = link_next = None  # no ) remains, so no later match either
                elif target_end == close + 2:
                    target_end = None
            if link_next is None:
                link_next = size
            elif (target_end is not None and close > start + 1
                    and (start == 0 or line[start - 1] != "!")):
                yield line[close + 2:target_end].strip()
                position = target_end + 1
                continue
            else:
                if target_end is None:
                    link_next = close
                else:
                    found = UNESCAPED_BRACKET.search(line, start + 1, close - 1)
                    link_next = close if found is None else found.start()
                # A later start needs no ] between its bracket and that first ](.
                link_next = max(link_next, text_bound(middle))

        if wiki_next >= size and link_next >= size:
            return
        position = max(start + 1, min(wiki_next, link_next))


def date_in(text):
    for match in ISO_DATE.finditer(text):
        try:
            return date.fromisoformat(match.group()).isoformat()
        except ValueError:
            continue
    return None


def frontmatter_date(lines, keys):
    """Return the first ISO date under the first listed key in a leading --- frontmatter block."""
    if not keys or not lines or lines[0].rstrip() != "---":
        return None
    for close, line in enumerate(lines[1:], 1):
        if line.rstrip() in ("---", "..."):
            break
    else:
        return None
    block = lines[1:close]
    for key in keys:
        for line in block:
            if line.startswith(key):
                rest = line[len(key):].lstrip(" \t")
                if rest.startswith(":"):
                    found = date_in(rest[1:])
                    if found:
                        return found
                    break
    return None


def passages(lines, file_date, parse=DEFAULT_PARSE):
    decision_pattern = parse.decision
    max_lines, max_chars = parse.max_lines, parse.max_chars
    headings = []
    block = []
    fence = None
    characters = 0

    decided = decision_pattern.match if decision_pattern is not None else lambda text: None

    def make_passage():
        heading = headings[-1][1] if headings else ""
        prose = [value for _, value, in_fence in block if not in_fence]
        text = "\n".join([value for _, value, _ in block])
        day = date_in(text if len(prose) == len(block) else "\n".join(prose)) if "-" in text else None
        if day is None:
            day = next((item[2] for item in reversed(headings) if item[2]), file_date)
        decision = any(item[3] for item in headings) or any(map(decided, prose))
        return Passage(block[0][0], block[-1][0], heading, day, decision, text)

    for number, line in enumerate(lines, 1):
        marker = FENCE.match(line) if "`" in line or "~" in line else None
        title = heading(line) if fence is None and "#" in line[:4] else None
        text = line.strip()
        if block and (title or (not text and fence is None)
                      or len(block) >= max_lines or characters + len(line) > max_chars):
            yield make_passage()
            block.clear()
            characters = 0
        if title:
            level, label = len(title[0]), title[1]
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, label, date_in(label), decided(label) is not None))
        if text or fence:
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
    if not any("[" in line for line in lines):
        return
    for number, line in enumerate(lines, 1):
        marker = FENCE.match(line) if "`" in line or "~" in line else None
        if marker:
            if fence is None:
                fence = marker[1]
                continue
            if marker[1].startswith(fence) and not marker[2].strip():
                fence = None
                continue
        if fence is None and "[" in line:
            for target in link_targets(line):
                yield number, target
