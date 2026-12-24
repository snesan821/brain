"""Replace keys and passwords with [redacted], keeping every line so file:line cites stay exact.

The Rust CLI (rust/src/redact.rs) applies the same rules, and both apply them to note text
before indexing, so the index never stores what they replace.
"""

import re

REDACTED = "[redacted]"
# A key with a common beginning must start at a word edge, so text such as "risk-1026-notes" is left alone.
# The others are hidden after any character, as in _ghp_..._ or after the \n of a JSON string.
TOKENS = re.compile(r"(?<![A-Za-z0-9_])(?:" + "|".join((
    r"sk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}",
    r"hf_[A-Za-z0-9]{30,}",
    r"xai-[A-Za-z0-9]{20,}",
    r"npm_[A-Za-z0-9]{30,}",
    r"[sr]k_(?:live|test)_[A-Za-z0-9]{16,}",
)) + ")|" + "|".join((
    r"AIza[0-9A-Za-z_-]{30,}",
    r"gh[pousr]_[A-Za-z0-9]{30,}",
    r"github_pat_[A-Za-z0-9_]{30,}",
    r"glpat-[A-Za-z0-9_-]{20,}",
    r"xox[abprs]-[A-Za-z0-9-]{10,}",
    r"(?:AKIA|ASIA)[0-9A-Z]{16}",
)))
# Built from parts so this file does not look like a key block itself. PGP armor adds " BLOCK",
# and PGP 2 wrote SECRET for PRIVATE: -----BEGIN PGP SECRET KEY BLOCK-----. SSH2 keys have four dashes and
# spaces, and an editor may have joined dashes into longer ones.
DASHES = "[-\u2013\u2014]{2}"
BLOCK_START = re.compile(DASHES + " ?BEGIN" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?" + DASHES)
BLOCK_END = re.compile(DASHES + " ?END" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?" + DASHES)
FENCE = re.compile(r" {0,3}(?:```|~~~)")
# An armor header line, such as "Version: GnuPG" in a PGP key or "Proc-Type: 4,ENCRYPTED" in PEM, and a line
# that holds one base64 word, both also when the key is indented, quoted or in a list or table.
ARMOR_HEADER = re.compile(r"[ \t>]*[A-Za-z][A-Za-z0-9-]*: ")
KEY_WORD = re.compile(r"[ \t>]*(?:[-*#|]+[ \t]*|[0-9]{1,4}[.)][ \t]+)?([A-Za-z0-9+/=]+)[ \t|]*")
# How the next line can start when it carries on a token that a line end broke, also quoted or indented.
REST = re.compile(r"[ \t>]*(-?[A-Za-z0-9_][A-Za-z0-9_-]*)")

# A secret that only its name gives away: "password: X", "the password for the gate is X", "API key = X".
# One line break may stand where a space can. redact.rs holds the same pattern, so it spells out its
# character classes and uses nothing that Rust's regex crate lacks, such as lookbehind.
GAP = r"(?:[ \t]+(?:\n[ \t>]*)?|\n[ \t>]*)"
SECRET = re.compile(
    r"(password|passwd|passphrase|passcode|pwd|pass|pw"
    r"|(?:api|access|secret|auth|private|client|signing|encryption|webhook|bearer|account)[ _-]?(?:key|token|secret)"
    r"|bearer|secret|token)s?[\"'`*_]{0,3}"
    rf"(?:{GAP}(?:for|of|on|at|to|in)(?:{GAP}[^ \t\n:=|]{{1,30}}){{1,5}}?)?"
    rf"([ \t]*(?:=>|->|:=|[:=|])[\"*_]{{0,3}}{GAP}?|[ \t]+--?>?[ \t]+"
    rf"|{GAP}(?:is|was|are|were|became|(?:(?:is|was|has been|got)[ \t]+)?(?:changed|set|reset|updated|rotated)?[ \t]*to)"
    rf"(?:{GAP}(?:now|still|currently|just|set to|changed to))?{GAP}|{GAP})"
    r"[*_=~]{0,3}(\"[^\"\n]{4,200}\"|'[^'\n]{4,200}'|`[^`\n]{4,200}`|[^ \t\n\r\"'`][^ \t\n\r\"`]{5,199})", re.ASCII | re.IGNORECASE)
PASSWORDS = ("password", "passwd", "passphrase", "passcode", "pwd", "pass", "pw")
SHORT_NAMES = ("pwd", "pass", "pw", "secret", "token", "bearer")  # also parts of other words, such as compass
REST_OF_VALUE = re.compile("[^ \t\n\r\"`]*")  # SECRET takes 200 characters, so that no text makes it scan in circles
LOGIN = re.compile(r"://[^ \t\n\r/:@\"'<>]*:([^ \t\n\r/@]+)@")  # scheme://user:password@host
# What a note writes after "password is" and the like that is no secret, though it has digits or symbols: a date,
# a version, "16-character", an e-mail address, a file name, a variable, a function call.
PLAIN = re.compile(r"[0-9]{4}-[0-9]{2}(?:-[0-9]{2}.*)?|v?[0-9]+(?:\.[0-9]+)+|[0-9]{1,3}-?[a-z]+(?:-[a-z]+)*"
                   r"|[A-Za-z0-9._+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+|[A-Za-z0-9_./-]+\.[a-z]{2,4}"
                   r"|\$[A-Z_][A-Z0-9_]*|[<\[{].*|\$[{(].*|.*://.*|[A-Za-z_][A-Za-z0-9_.]*\(.*")
SYMBOL_INSIDE = re.compile(r"[!@#$%^&*+=?~][A-Za-z0-9]")
LONG_RUN = re.compile(r"[A-Za-z0-9+/]{16,}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
TRAILING = ".,;:)]}>|*_=~"  # what can follow a value in a sentence, a list or a table
HINTS = ("pass", "pw", "secret", "token", "key", "bearer", "://")


def blank(line):
    return not line.strip(" \t")


def block_starts(lines, index):
    """Whether a key block starts on this line, also when its start line was wrapped onto the next one."""
    line = lines[index]
    if BLOCK_START.search(line):
        return True
    if "BEGIN" not in line or index + 1 == len(lines):
        return False
    return BLOCK_START.search(line.rstrip(" \t") + " " + lines[index + 1].lstrip(" \t>")) is not None


def block_ends(lines):
    """For each line, the index of the last line of a key block that starts there.

    A complete block runs through its end line, as long as no blank line ends it first, even past a
    stray code fence. A block with no end line stops before that blank line or the next code fence.
    A blank line ends a block unless the key goes on after it: with a line of 16 or more base64
    characters, with a shorter one that only others and the end line follow, with the end line, or
    with armor header lines before any of these. So a key keeps the blank line that PGP and
    encrypted PEM put after their headers, and the ones that pasting put between its lines, and
    prose after a start line stays.
    Built in one backward pass, so many block starts in one note never cost more than one scan.
    """
    size = len(lines)
    # For the lines after index: the next blank line that ends a block, the next end line and code
    # fence, and whether the next line with text carries on a key or is among the last of one.
    blank_at = end_at = fence_at = size
    goes_on = closes = False
    ends = [0] * size
    for index in range(size - 1, -1, -1):
        line = lines[index]
        is_end = BLOCK_END.search(line) is not None
        if is_end:
            ends[index] = index
        elif end_at < blank_at:
            ends[index] = end_at
        else:
            ends[index] = min(blank_at, fence_at) - 1
        if blank(line):
            if not goes_on:
                blank_at = index
            continue
        word = KEY_WORD.fullmatch(line)
        # Base64 mixes digits, signs and capitals into its words, unlike "internationalization".
        coded = word is not None and re.search("[0-9+/=]|[a-z][A-Z]", word[1]) is not None
        closes = is_end or coded and closes
        goes_on = closes or coded and len(word[1]) >= 16 or goes_on and ARMOR_HEADER.match(line) is not None
        if is_end:
            end_at = index
        if FENCE.match(line):
            fence_at = index
    return ends


def mixed(text):
    """Whether text has a digit and a letter, as nearly every key has and few words do."""
    return re.search("[0-9]", text) is not None and re.search("[A-Za-z]", text) is not None


def hide_broken_token(lines, counts, index):
    """Replace a token that starts on this line and goes on after its line end, and count each part.

    A backslash may stand before the line end. A token that is already complete on its first line takes in the
    start of the next one only if that has 8 characters with a digit and a letter, so that no word is hidden.
    """
    line = lines[index].rstrip(" \t\\")
    word = max(line.rfind(" "), line.rfind("\t")) + 1
    edge = len(line) - word
    rest = REST.match(lines[index + 1]) if edge and index + 1 < len(lines) else None
    if rest is None or edge + len(rest[1]) < 15 or BLOCK_START.search(lines[index + 1]):
        return
    joined = line[word:] + rest[1]
    token = next((found for found in TOKENS.finditer(joined) if found.end() > edge), None)
    if token is None or token.start() >= edge:
        return
    part = joined[edge:token.end()]
    if TOKENS.search(joined[:edge], token.start()):
        if len(part) < 8 or not mixed(part):
            return
    elif not re.search("[0-9]|[a-z][A-Z]", token[0]) and not token[0].isupper():
        return  # words with hyphens, such as "sk-learn" before a line that starts with a long word
    lines[index] = line[:word + token.start()] + REDACTED
    counts[index] += 1
    start, end = rest.start(1), rest.start(1) + len(part)
    while True:
        index += 1
        line = lines[index]
        lines[index] = line[:start] + REDACTED + line[end:]
        counts[index] += 1
        # A long token can fill more lines. An AWS key ID has a fixed length, so it cannot.
        if line[end:].strip(" \t\\") or index + 1 == len(lines) or token[0].startswith(("AKIA", "ASIA")):
            return
        rest = REST.match(lines[index + 1])
        if rest is None or len(rest[1]) < 8 or not mixed(rest[1]) or BLOCK_START.search(lines[index + 1]):
            return
        start, end = rest.span(1)


def secret_value(name, value):
    """Whether the text after a secret's name looks like the secret and not like a word about it."""
    if PLAIN.fullmatch(value):
        return False
    if name in PASSWORDS:
        return len(value) >= 6 and (mixed(value) or SYMBOL_INSIDE.search(value) is not None
                                    or re.fullmatch("[0-9]+", value) is not None)
    run = LONG_RUN.search(value)
    return run is not None and mixed(run[0]) and ("/" not in run[0] or re.search("[A-Z]", run[0]) is not None)


def named_secrets(text):
    """Where the text holds passwords and keys that only their name or place gives away, as (start, end) in order."""
    lower = text.lower()
    if not any(hint in lower for hint in HINTS):
        return []
    spans = [found.span(1) for found in LOGIN.finditer(text) if not found[1].startswith(REDACTED[:-1])]
    start = 0
    while found := SECRET.search(text, start):
        first, last = found.span(3)
        start = first
        name, joint = found[1].lower(), found[2].strip(" \t\n>")
        before = text[found.start() - 1:found.start()]
        if re.fullmatch("[A-Za-z0-9]" if name in SHORT_NAMES else "[0-9]", before):
            continue
        quoted = text[first] in "\"'`"
        if not joint and name != "bearer" and not (quoted and name in PASSWORDS):
            continue  # no "is" or ":" in between, as in "password reset2026"; a quoted value needs none
        if name in ("pass", "pw", "secret", "token") and not re.search("[:=|]", joint):
            continue
        if quoted:
            first, last = first + 1, last - 1
            found_one = any(secret_value(name, word.rstrip(TRAILING)) for word in re.split("[ \t]+", text[first:last]))
        else:
            found_one = secret_value(name, text[first:last].rstrip(TRAILING))
            if found_one:
                last = first + len(text[first:REST_OF_VALUE.match(text, last).end()].rstrip(TRAILING))
        if found_one:
            spans.append((first, last))
            start = last
    clear, end = [], 0
    for first, last in sorted(spans):
        if first >= end:
            clear.append((first, last))
            end = last
    return clear


def redact_lines(lines):
    """Return (lines, counts): each line with keys replaced, and how many replacements each line got.

    A private key block is replaced line by line from its first line through its end line. When
    the end line is missing, it stops at the next blank line or code fence, which stays as it is.
    A blank line with more of the key after it does not end a block; see block_ends().
    Each replaced block line counts as one replacement, and so does each part of a token broken over lines.
    """
    lines = list(lines)
    counts = [0] * len(lines)
    ends = None
    index = 0
    while index < len(lines):
        if block_starts(lines, index):
            if ends is None:
                ends = block_ends(lines)
            last = max(ends[index], index)
            for index in range(index, last + 1):
                lines[index], counts[index] = REDACTED, 1
        else:
            hide_broken_token(lines, counts, index)
            lines[index], count = TOKENS.subn(REDACTED, lines[index])
            counts[index] += count
        index += 1
    text = "\n".join(lines)
    spans = named_secrets(text)
    if spans:
        output, line, end = [], 0, 0
        for first, last in spans:
            line += text.count("\n", end, first)
            counts[line] += 1
            output += [text[end:first], REDACTED]
            end = last
        lines = "".join([*output, text[end:]]).split("\n")
    return lines, counts


def redact_text(text):
    """Return the text with keys replaced and the number of replacements.

    A final newline ends the last line, as it does for the indexer, instead of adding an empty one.
    """
    body = text.removesuffix("\n")
    lines, counts = redact_lines(body.split("\n"))
    return "\n".join(lines) + text[len(body):], sum(counts)


def redact_path(path):
    """The path as results show it. A key in it is replaced, with six digits of the path's hash, so that two such
    files keep different cites and store.stored_path() finds the file again."""
    masked, count = redact_text(path)
    if not count:
        return path
    from hashlib import sha256  # imported here so searches without such a path start faster

    return masked.replace(REDACTED, f"{REDACTED[:-1]}-{sha256(path.encode()).hexdigest()[:6]}]")


def redact_all(payload):
    """The payload with every text in it redacted: the last step before anything is printed."""
    if isinstance(payload, str):
        return redact_text(payload)[0]
    if isinstance(payload, dict):
        return {key: redact_all(value) for key, value in payload.items()}
    return [redact_all(value) for value in payload] if isinstance(payload, (list, tuple)) else payload


def key_shaped(text):
    """Whether text holds anything redact_text would replace."""
    return redact_text(text)[1] > 0
