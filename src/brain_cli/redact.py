"""Replace passwords, keys and codes with [redacted], keeping every line so file:line cites stay exact.

The Rust CLI (rust/src/redact.rs) applies the same rules, function by function, and both apply them to note text
before indexing, so the index never stores what they replace. A secret is found in one of these ways:

- by its shape: a key block, or a token with a known beginning such as ghp_ (blocks, tokens)
- by a name that stands with it: "password: X", "the password for the gate is X", "X is the password" (named)
- by its place: under a heading, in the column of a table or of comma-separated lines that such a name stands over (placed)
- by the command or address around it: curl -u user:X, https://user:X@host (commands)
- by what it says once base64 or hex is decoded, or because it is a long random word that no such place explains (coded)

What was found once in a text is hidden wherever else that text repeats it. The words and patterns are in
redact_rules.txt, which both CLIs read.
"""

import re
from binascii import Error as NotBase64
from binascii import a2b_base64
from bisect import bisect_right
from pathlib import Path

REDACTED = "[redacted]"


class Lazy:
    """A pattern that is compiled when it is first used, since most text needs few of them."""

    def __init__(self, source):
        self.source = source

    def __getattr__(self, name):
        # Where capitals do not count, that goes for all letters, as in Rust; but the edges of words are those of A to Z
        compiled = re.compile(self.source.replace(r"\b", r"(?a:\b)").replace("(?i:", "(?iu:") if "(?i:" in self.source else self.source, re.ASCII)
        self.search, self.match, self.fullmatch, self.finditer = compiled.search, compiled.match, compiled.fullmatch, compiled.finditer
        self.findall = compiled.findall
        return getattr(compiled, name)


def load():
    """The rules file as {name: words}, {name: pattern}, {name: kind}, [(beginning, needs an edge, pattern)] and [(doubtful: 1, wary: 2, needs no dash, kind of line, words, pattern)]."""
    words, sources, names, tokens, commands = {}, {}, {}, [], []
    section, key = "", ""
    for line in Path(__file__).with_name("redact_rules.txt").read_text(encoding="utf-8").split("\n"):
        if not line or line.startswith("# "):
            continue
        if line[0] == "[" and line[-1] == "]" and line[1:].split(" ")[0].rstrip("]") in ("words", "pattern", "names", "tokens", "commands"):
            section, _, key = line[1:-1].partition(" ")
            key = key.removesuffix(" low")
            continue
        if section == "words":
            words.setdefault(key, []).extend(line.split())
        elif section == "names":
            names.update((name.replace("_", " "), key) for name in line.split())
        elif section == "pattern":
            sources[key] = sources.get(key, "") + line
        elif section == "tokens":
            beginning, edge, source = line.split(" ", 2)
            tokens.append((beginning, edge == "e", Lazy(source)))
        else:
            commands.append(line.partition(" ")[::2])

    def whole(source):
        while place := re.search(r"\{\{([A-Z_0-9]+)\}\}", source):
            source = source.replace(place[0], sources[place[1]])
        return source

    sources = {key: whole(source) for key, source in sources.items()}
    for number, (needles, source) in enumerate(commands):
        marks, asked = re.fullmatch("([?~!#%]*)(.*)", needles).groups()
        commands[number] = ("?" in marks) + 2 * ("!" in marks), "~" in marks, marks[-1:] if marks[-1:] in ("#", "%") else "", tuple(asked.replace("{{SPACE}}", " ").split(",")), Lazy(whole(source))
    return {key: frozenset(some) for key, some in words.items()}, {key: Lazy(source) for key, source in sources.items()}, names, tokens, commands


class Seek:
    """Finds which of some words a text holds. Looking for each of them in every text would take longer than all the rest, so a text is
    taken apart, and what a part holds is looked up once and kept."""

    known = {}  # a part of a text -> those of `needles` in it
    bare = set()  # the parts that hold none
    needles = set()

    def __init__(self, words):
        self.plain, self.composed, self.signs = frozenset(word for word in words if word.isalnum() and len(word) > 1), [], []
        for word in set(words) - self.plain:
            parts = [part for part in re.split(r"[\W_]+", word) if part]
            if parts and len(max(parts, key=len)) > 2:  # nearly every word holds a shorter one
                self.composed.append((max(parts, key=len), word))  # "client secret" is only looked for where "secret" is
            else:
                self.signs.append(word)
        self.parts = self.plain | {part for part, _ in self.composed}
        Seek.needles |= self.parts

    def held(lower):
        """Those of `needles` that are in a text."""
        out = set()
        for part in set(lower.translate(SIGNS).split()) - Seek.bare:
            found = Seek.known.get(part)
            if found is None:
                if part.isdigit():
                    continue  # no word is only a number
                found = [word for word in Seek.needles if word in part]
                if len(Seek.known) + len(Seek.bare) < 200_000:
                    if found:
                        Seek.known[part] = found
                    else:
                        Seek.bare.add(part)
            out.update(found)
        return out

    def any(self, lower, held):
        return not held.isdisjoint(self.parts) and (not held.isdisjoint(self.plain) or any([part in held and word in lower for part, word in self.composed])) or any([word in lower for word in self.signs])

    def __call__(self, lower, held):
        out = held & self.plain
        out.update([word for part, word in self.composed if part in held and word in lower])
        out.update([word for word in self.signs if word in lower])
        return out


SIGNS = str.maketrans({sign: " " for sign in map(chr, range(128)) if not sign.isalnum()})


WORDS, P, NAMES, TOKENS, COMMANDS = load()
# So that a text without the sign that many of them share is not searched for each of them
BY_SIGN = [(sign, [token for token in TOKENS if next((mark for mark in "_-.$" if mark in token[0]), "") == sign]) for sign in ("_", "-", ".", "$", "")]
FLAG_WORDS = Seek({word for _, alone, _, words, _ in COMMANDS if not alone for word in words})
COMMAND_WORDS, CODE_WORDS, SAID_WORDS = (Seek({word for _, alone, lines, words, _ in COMMANDS if alone and lines == some for word in words}) for some in ("", "#", "%"))
BY_WORD = {}
for number, (_, _, _, words, _) in enumerate(COMMANDS):
    for word in words:
        BY_WORD.setdefault(word, []).append(number)
HALVES = {}  # the first part of a token's beginning, with what must follow
for start in {start for start, *_ in TOKENS}:
    for size in range(2, len(start)):
        HALVES.setdefault(start[:size], []).append(start[size:])
HALF_ENDS = frozenset(half[-2:] for half in HALVES)
SEEK_NAMES, SEEK_NOUNS = Seek(NAMES), Seek(WORDS["NOUN_STEMS"])
LOGIN_NEAR, USER_NEAR, CALL_NEAR, WALLET_NEAR, PLACES = (Seek(WORDS[name]) for name in ("LOGIN_NEAR", "USER_NEAR", "CALL_NEAR", "WALLET_NEAR", "PLACES"))
# Built from parts so this file does not look like a key block itself. PGP armor adds " BLOCK", and PGP 2 wrote SECRET for PRIVATE. SSH2
# keys have four dashes and spaces, and an editor may have joined dashes into longer ones.
DASHES = "[-\u2013\u2014]{2}"
BLOCK_START = Lazy(DASHES + " ?BEGIN" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?" + DASHES)
BLOCK_END = Lazy(DASHES + " ?END" + r" [A-Z0-9 ]*(?:PRIVATE|SECRET) KEY(?: BLOCK)? ?" + DASHES)
OPEN_BLOCK = Lazy(DASHES + " ?(BEGIN|END)" + r" [A-Z0-9 ]*(?:CERTIFICATE|PUBLIC KEY|MESSAGE|SIGNATURE|REQUEST|CRL|PARAMETERS)[A-Z0-9 ]* ?" + DASHES)  # nothing secret in these
PUTTY = Lazy(r"[ \t>]*Private-Lines: ?([0-9]{1,4})[ \t]*")
FENCE = Lazy(r" {0,3}(?:```|~~~)")
ANY_FENCE = Lazy(r"[ \t>]*(?:```|~~~)")  # also of a block in a list
COMMENT = Lazy(r"[ \t>]*<!--.*-->[ \t]*")
# An armor header line, such as "Version: GnuPG" in a PGP key or "Proc-Type: 4,ENCRYPTED" in PEM, and a line
# that holds one base64 word, both also when the key is indented, quoted or in a list or table.
ARMOR_HEADER = Lazy(r"[ \t>]*[A-Za-z][A-Za-z0-9-]*: ")
KEY_WORD = Lazy(r"[ \t>]*(?:[-*#|]+[ \t]*|[0-9]{1,4}[.)][ \t]+)?([A-Za-z0-9+/=]+)[ \t|]*")
CODED = Lazy("[0-9+/=]|[a-z][A-Z]")  # base64 mixes digits, signs and capitals into its words, unlike "internationalization"

# What joins the two halves of a token that a line end broke, also in quotes: "abc" +
QUOTE_END = Lazy(r"[\"'`][ \t]*[+.&]?\Z")
LINE_BEGIN = Lazy(r"[ \t>]*(?:[+.&][ \t]*)?[\"'`]?")
INVISIBLE = "\0\u00ad\u180e\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064\u2066\u2067\u2068\u2069\ufeff"
SPACES = "\r\u00a0\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u202f\u3000"
PICTURES = "\U0001f000-\U0001f50f\U0001f512-\U0001f5dc\U0001f5de-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f"  # but not the keys, which can stand for the word
ODD = Lazy("[" + INVISIBLE + SPACES + PICTURES + "\u017f\u212a\u0130\u0131\\\\]")
PICTURE = Lazy("[" + PICTURES + "]")
FOLDED = {"\u017f": "s", "\u212a": "k", "\u0130": "I", "\u0131": "i"}  # letters that Python and Rust pair with others where capitals do not count
ESCAPED = frozenset("\\`*_{}[]()#+-.!|&$~<>\"'/:=@%?;,^")  # what a backslash can stand before without being meant

TRAILING = ".,;:)]}>|*_=~\\\u2026\u3002\uff0c\uff1b"  # what can follow a value in a sentence, a list or a table
CLOSING = {'"': '"', "'": "'", "`": "`", "\u201c": "\u201d", "\u201e": "\u201d", "\u2018": "\u2019", "\u00ab": "\u00bb"}


# The capitals of European alphabets beside A to Z whose small letter takes as many bytes, since places in the Rust CLI are bytes
CAPITALS = {letter: small for letter in [*range(0xC0, 0x250), *range(0x370, 0x530)] if (small := chr(letter).lower()) != chr(letter) and len(small) == 1 and ord(small) in range(0x80, 0x800)}
CAPITAL = Lazy("[" + "".join(map(chr, CAPITALS)) + "]")


def lowered(text):
    """The text in small letters, each at the same place."""
    if text.isascii():
        return text.lower()
    small = text.encode("utf-8", "surrogatepass").lower().decode("utf-8", "surrogatepass")
    return small.translate(CAPITALS) if CAPITAL.search(small) else small


def word_character(letter):
    return letter.isascii() and (letter.isalnum() or letter == "_")


def mixed(text):
    """Whether text has a digit and a letter, as nearly every key has and few words do."""
    return any(map(str.isdigit, text)) and re.search("[0-9]", text) is not None and re.search("[A-Za-z]", text) is not None


def blank(line):
    return not line.strip(" \t")


# Key blocks

def block_starts(lines, index):
    """Whether a key block starts on this line, also when its start line was wrapped onto the next one."""
    line = lines[index]
    if "BEGIN" not in line:
        return False
    if BLOCK_START.search(line):
        return True
    if index + 1 == len(lines):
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
        is_end = "END" in line and BLOCK_END.search(line) is not None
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
        coded = word is not None and CODED.search(word[1]) is not None
        closes = is_end or coded and closes
        goes_on = closes or coded and len(word[1]) >= 16 or goes_on and ARMOR_HEADER.match(line) is not None
        if is_end:
            end_at = index
        if FENCE.match(line):
            fence_at = index
    return ends


def blocks(lines):
    """The lines of private key blocks, each as (first, last)."""
    out, ends, index = [], None, 0
    while index < len(lines):
        last = None
        if block_starts(lines, index):
            if ends is None:
                ends = block_ends(lines)
            last = max(ends[index], index)
        elif "Private-Lines" in lines[index] and (found := PUTTY.fullmatch(lines[index])):
            last = min(index + int(found[1]), len(lines) - 1)
            last += last + 1 < len(lines) and "Private-MAC:" in lines[last + 1]
        if last is None:
            index += 1
        else:
            out.append((index, last))
            index = last + 1
    return out


# Tokens with a known shape

def token_in(text, start, beginning, edged, pattern):
    """The next token of one shape at or after a place, as a match. Where the shape asks for it, it starts at a word edge."""
    if not edged:
        return pattern.search(text, start)
    while (start := text.find(beginning, start)) >= 0:
        if not (start and word_character(text[start - 1])) and (found := pattern.match(text, start)):
            return found
        start += 1
    return None


def tokens(text, spans):
    """Tokens of a known shape, each part of one that line ends broke by itself."""
    joined, cut = None, half_beginnings(text) if "\n" in text else ()
    for beginning, edged, pattern in [token for sign, some in BY_SIGN if sign in text for token in some if token[0] in text] if not cut else [token for token in TOKENS if token[0] in text or token[0] in cut]:
        start = 0
        while found := token_in(text, start, beginning, edged, pattern):
            first, start = found.span()
            if edged and not CODED.search(found[0]) and found[0] != found[0].upper():
                continue  # words with hyphens
            if "hooks" in beginning:
                first += found[0].rindex("/") + 1  # of such an address only the end is secret
            spans.append((first, start))
        if beginning in cut or at_line_end(text, beginning, edged):
            joined = joined or join_lines(text)
            broken(text, joined, beginning, edged, pattern, spans)


def half_beginnings(text):
    """The beginnings of tokens that a line end cuts, such as gh at the end of one line and p_ at the start of the next."""
    out, before = set(), ""
    for line in text.split("\n"):
        if before in HALVES:
            line = line.lstrip(" \t>\"'`+.&")
            out.update(half + rest for half, rest in ((before, rest) for rest in HALVES[before]) if line.startswith(rest))
        before = line.rstrip(" \t\\\"'`+.&")
        before = CUT_WORD.search(before[-16:])[0] if before[-2:] in HALF_ENDS else ""
    return out


CUT_WORD = Lazy(r"[A-Za-z0-9_$.-]*\Z")


def at_line_end(text, beginning, edged):
    """Whether the word of a token's beginning runs to the end of its line."""
    at = text.find(beginning)
    while at >= 0:
        if not edged or not at or not word_character(text[at - 1]):
            stop = text.find("\n", at)
            if stop < 0:
                return False
            if REST_OF_LINE.fullmatch(text, at, stop) and (len(beginning) > 3 or beginning[-1] in "-_." or not text[at + len(beginning):stop].strip(" \t\\") or CODED.search(text, at + len(beginning), stop)):
                return True
        at = text.find(beginning, at + 1)
    return False


REST_OF_LINE = Lazy(r"[A-Za-z0-9_./+=:$-]+[ \t\\\"'`+.&]*")


def join_lines(text):
    """The text without its line ends, and for each of its parts where that begins, there and in the text."""
    pieces, starts, size, at = [], [], 0, 0
    place = text.find("\n")
    while place >= 0:
        line = text[at:place].rstrip(" \t")
        if line.endswith("\\"):
            line = line[:-1].rstrip(" \t")
        if quote := QUOTE_END.search(line, max(0, len(line) - 12)):
            line = line[:quote.start()].rstrip(" \t")
        pieces.append(line)
        starts.append((size, at))
        size += len(line)
        at = LINE_BEGIN.match(text, place + 1).end()
        place = text.find("\n", at)
    return "".join([*pieces, text[at:]]), [*starts, (size, at)]


def broken(text, lines, beginning, edged, pattern, spans):
    """Tokens of one shape that go on after a line end."""
    joined, starts = lines
    place = 0
    while found := token_in(joined, place, beginning, False, pattern):
        start, end = found.span()
        part = bisect_right(starts, (start, len(text))) - 1
        edge = starts[part + 1][0] if part + 1 < len(starts) else len(joined)
        place = start + 1
        if end <= edge or edged and start > starts[part][0] and word_character(joined[start - 1]):
            continue
        stop = starts[part + 2][0] if part + 2 < len(starts) else len(joined)
        rest = joined[edge:min(end, stop)]
        if pattern.match(joined, start, edge):  # it takes in the start of the next line only if that looks like more of it and not like a word
            if len(rest) < 8 or not (mixed(rest) or random_word(rest, 3.0)):
                continue
        elif not CODED.search(found[0]) and found[0] != found[0].upper():
            place = end
            continue  # words with hyphens, such as "sk-learn" before a line that starts with a long word
        shift = starts[part][1] - starts[part][0]
        spans.append((start + shift, edge + shift))
        line = part + 1
        while True:
            begin, at = starts[line]
            stop = starts[line + 1][0] if line + 1 < len(starts) else len(joined)
            upto = min(end, stop)
            spans.append((at, at + upto - begin))
            # A long token can fill more lines. An AWS key ID has a fixed length, so it cannot.
            if upto < stop or line + 1 == len(starts) or found[0][:4] in ("AKIA", "ASIA", "ABIA", "ACCA"):
                break
            line += 1
            word = REST.match(joined, starts[line][0], starts[line + 1][0] if line + 1 < len(starts) else len(joined))
            if word is None or len(word[0]) < 8 or not (mixed(word[0]) or random_word(word[0], 3.0)):
                break
            end = max(end, word.end())
        place = max(place, min(end, len(joined)))


REST = Lazy("-?[A-Za-z0-9_][A-Za-z0-9_-]*")


# Whether a value is a secret

def words_of(text):
    return [word for word in re.split("[ \t\n]+", text) if word]


def random_word(text, most):
    """Whether letters and digits change so often that no name reads like that. most: how long the runs may be on average."""
    chunks = P["CHUNK"].findall(text)
    return bool(chunks) and sum(map(len, chunks)) < most * len(chunks)


def reference(value, joint="sign"):
    """Whether a value names, describes or stands for something instead of being it: a date, a file, a variable, a call, "required".

    Behind "is" a word such as $ecretKiln is no variable."""
    bare = value.strip("\"'`*_.,;:!?()<>{}|\\ ")
    small, whole = bare.lower(), value.lower()
    if (front := P["FRONT"].match(value)) and P["CODEY"].fullmatch(value[front.end() - 1:]):
        return True
    return (not small or small in WORDS["STATES"] or "[redacted" in small or value[:4] == "AAAA" and len(value) > 40 or value[0] == "<" and value[-1] == ">" and not mixed(value) or same(small) or small[-1] == "s" and small[:-1] in WORDS["STATES"]
            or any(P["PLAIN"].fullmatch(way) for way in {whole, small}) or P["FILE"].fullmatch(whole) is not None or P["DOTTED_NAME"].fullmatch(value) is not None or P["DOTTED_CODE"].fullmatch(value) is not None
            or P["VARIABLE"].fullmatch(value) is not None and (joint != "is" or value == value.upper()) or P["LISTED"].fullmatch(small) is not None or P["NAMED_VALUE"].fullmatch(small) is not None)


def same(text):
    """Whether it is one character again and again."""
    return text == text[:1] * len(text)


def wordy(value):
    """Whether a value is words and small numbers joined with hyphens and the like, such as kiln-2026-notes."""
    parts = re.split("[-_./:]", value)
    return len(parts) > 1 and all(P["WORDY"].fullmatch(part) for part in parts) and not grouped(value)


def grouped(value):
    """ABCDE-12345-FGHIJ: three groups or more of one length, with digits."""
    return "-" in value and P["GROUPS"].fullmatch(value) is not None and len({len(part) for part in value.split("-")}) == 1 and mixed(value)


def signed(value):
    """Whether a sign stands inside a value, or before it."""
    return P["SIGN_INSIDE"].search(value) is not None or P["SIGN_FIRST"].match(value) is not None


def striking(value):
    """Whether a value looks like a password by itself: letters and digits that change more than once, capitals or signs among them."""
    if len(value) < 6 or wordy(value) or P["CODE_NAME"].fullmatch(value) or P["CODEY"].fullmatch(value) or P["SHORT_HEX"].fullmatch(value) or P["ASSIGNED"].match(value):
        return False
    if not mixed(value):
        return signed(value) and "=" not in value and re.search("[0-9A-Z]", value) is not None
    letters = re.sub("[^A-Za-z]", "", value)
    if unspeakable(value):
        return True
    return signed(value) or letters != letters.lower() and letters != letters.upper() or len(P["CHUNK"].findall(value)) > 2


def human(value):
    """Whether a value is a word or two with a number behind, as people choose where they must: harbour79, BlueKiln42!"""
    return P["HUMAN"].fullmatch(value) is not None and P["ISSUE"].fullmatch(value) is None and re.match("[0-9]?([A-Za-z]*)", value)[1].lower() not in WORDS["NUMBERED_NAMES"] and P["YEAR_NAME"].fullmatch(value) is None and P["CODE_NAME"].fullmatch(value) is None


def chosen(value):
    return striking(value) or human(value)


def shaped(value):
    """Whether a word looks like a password even in a line that does not say which word is one: Tulip7781."""
    letters = re.sub("[^A-Za-z]", "", value)
    return (len(value) > 6 and digits_in(value) > 2 and letters != letters.lower() and letters != letters.upper() and P["YEAR_NAME"].fullmatch(value) is None and not re.search(r"[/\\:=@.]", value)
            and striking(value) and not reference(value))


def unspeakable(value):
    """Whether a run of small letters has too few vowels for a word."""
    return any(6 * sum(letter in "aeiouy" for letter in run) <= len(run) for run in P["SMALL_RUN"].findall(value))


def passes(value, joint, name):
    """Whether what stands behind a password's name is one. joint: "sign", "cell" for the next cell of a page, "is", or "" when nothing stands between."""
    if reference(value, joint):
        return False
    if not joint:
        return chosen(value)
    if value.isascii() and value.isdigit():
        return len(value) >= (6 if name == "pass" else 4)
    if mixed(value):
        return len(value) >= 4 and (name != "pass" or len(value) >= 6 or joint == "sign" and not re.search("[/%]", value))
    return len(value) >= 4 and signed(value) or len(value) >= 6 and value[-1] in "!@#$%^&*+?~" and joint == "sign"


def opens(value, joint, sure):
    """Whether what stands behind a key's name is one. sure: the name can mean nothing else, as "API key" and "client secret"."""
    if len(value) < 8 or reference(value) or P["CODE_NAME"].fullmatch(value) or P["PRINT"].fullmatch(value) or not P["KEY_LETTERS"].fullmatch(value):
        return False
    if value.isascii() and value.isdigit():
        return sure and joint == "sign" and len(value) >= 10
    if grouped(value) or P["UUID"].fullmatch(value.lower()):
        return sure or joint == "sign"
    if not mixed(value):
        return len(value) >= 14 and random_word(value, 3.0) and value != value.lower() and value != value.upper()
    if wordy(value):
        return False
    if joint == "sign":
        return sure or len(value) >= 12 or striking(value)
    if len(value) >= 32 and P["HEX"].fullmatch(value) or sure and P["BASE32"].fullmatch(value):
        return True
    return len(value) >= (12 if sure else 16) and (random_word(value, 4.0) or len(value) >= (16 if sure else 24) and random_word(value, 5.0))


def words_only(text):
    """Whether text is a phrase of plain small words, as people use for passphrases, and no sentence."""
    words = words_of(text)
    return len(words) >= 3 and all(re.fullmatch("[a-z]{3,}", word) and word not in WORDS["SPOKEN"] and word not in WORDS["STATES"] for word in words)


def chosen_phrase(raw, lower, least):
    """Whether what stands in quotes behind a password's name is a phrase as people choose them, "Purple otters never sleep", and no remark and no
    text of a form, such as "must have 8 characters". lower: the same in small letters. least: how many words it has to have."""
    words = [word.strip("\"'`*_.,;:!?()-") for word in words_of(lower)]
    return (least <= len(words) <= 8 and len(raw) <= 80 and sum(len(word) > 2 for word in words) > 1
            and all(re.fullmatch("[0-9]{1,4}|(?:[a-z'-]|[^\0-\x7f])+", word) and word not in WORDS["REMARKS"] for word in words)
            and (len(words) > 2 or not any(word in WORDS["STATES"] or word in WORDS["SPOKEN"] for word in words)))


# Reading a value

LONGEST = 400  # characters of a value that are looked at, so that no text makes the rules scan in circles


def value_at(note, start, ends=""):
    """The value that starts at a place, as (start, end, quoted). ends: characters that end it, such as & in an address."""
    text, size = note.text, len(note.text)
    if text.startswith("[redacted", start):
        return start, start, False
    if (marks := P["MARKS"].match(note.lower, start)) and marks.end() < size and text[marks.end()] not in " \t\n":
        start = marks.end()
    if start >= size or text[start] == "\n":
        return start, start, False
    if text[start] in CLOSING:
        while text.startswith("``", start):
            start += 1
        stop = text.find(CLOSING[text[start]], start + 1, min(line_end(text, start), start + LONGEST))
        if stop > start:
            return start + 1, stop, True
        start += 1
    stop, limit = start, min(size, start + LONGEST)
    for sign in ends:
        place = text.find(sign, start, limit)
        limit = place if place >= 0 else limit
    while found := P["STOPS"].search(text, stop, limit):
        stop, letter = found.start(), found[0]
        if letter in " \t\n\"`":
            break
        if letter == "<" and stop > start and stop + 1 < size and (text[stop + 1] in "/!" or text[stop + 1].isascii() and text[stop + 1].isalpha()):
            break
        if letter in ",;&" and P["ASSIGNED"].match(text, stop + 1) or letter == "]" and stop > start and text[stop + 1:stop + 2] in ("[", "("):
            break
        if letter == "'" and (stop + 1 == size or text[stop + 1] in " \t\n,;)}]"):
            break
        stop += 1
    else:
        stop = limit
    return start, stop, False


def whole_value(text, start, stop, ends=""):
    """The end of a value that value_at() cut at its limit, without the signs that can follow it in a sentence."""
    size = len(text)
    if stop - start >= LONGEST:
        while stop < size and text[stop] not in " \t\n\"`" and text[stop] not in ends:
            stop += 1
    while stop > start + 1 and text[stop - 1] in TRAILING:
        stop -= 1
    return stop


def lower_plural(note, label):
    """Whether a name is written as more than one: "Passwords are buffers"."""
    return note.lower[label.stop - 1] == "s" and label.name[-1] != "s"


def line_start(text, place):
    return text.rfind("\n", 0, place) + 1


def line_end(text, place):
    stop = text.find("\n", place)
    return len(text) if stop < 0 else stop


def line_after(text, place):
    """The line behind the one that a place is in."""
    stop = line_end(text, place)
    return text[stop + 1:line_end(text, stop + 1)] if stop < len(text) else ""


def judge(note, label, start, joint, ends=""):
    """The part of the text that is the secret of a label, as (start, end), if a value starts at this place and is one."""
    text = note.text
    first, last, quoted = value_at(note, start, ends)
    if last <= first:
        return None
    if joint and (front := P["FRONT"].match(text, first, last)):
        first = front.end() - 1
    raw = text[first:last]
    value = raw.rstrip(TRAILING) or raw
    padded = raw[-1] == "=" and len(raw) % 4 == 0 and len(raw) > 11  # base64
    if raw[-1] in ":=" and not quoted and not padded and not mixed(raw.rstrip("=")) or raw[-1] == "(":
        return None  # another name
    kind, name = label.kind, label.name
    if quoted and " " in raw:
        words = [word.rstrip(TRAILING).split("=")[-1] if kind == "K" else word.rstrip(TRAILING) for word in words_of(raw)]
        if kind == "P" and (any(passes(word, joint, name) and not word.isdigit() for word in words) or words_only(raw)
                              or (label.full or name == "pwd" and joint == "sign") and chosen_phrase(raw, note.lower[first:last], {"sign": 2, "": 4}.get(joint, 3))) or kind == "K" and any(opens(word, "is", label.sure) for word in words):
            return first, last
        return None
    if kind == "K" and joint == "sign" and (label.env or quoted and name == "secret") and not (value.isdigit() and len(value) < 10):
        kind = "P"  # JWT_SECRET=X, API_TOKEN=X: what stands there is a value, whatever it looks like
    behind = last + 1 if quoted else first + len(value)
    if kind == "W":
        found = not reference(value) and P["BAND"].search(value) is None and (joint in ("sign", "is") and chosen(value) or joint == "sign" and mixed(value) and len(value) >= 8 or joint == "" and (shaped(value) or len(value) > 7 and human(value)))
    elif kind == "P":
        found = passes(value, joint, name)
        if not found and joint and joint != "cell" and label.full and not reference(value):
            rest = note.lower[behind:min(behind + 60, line_end(text, behind))]
            if re.fullmatch("[A-Za-z]{4,}[!?]?", value) or not value.isascii() and len(value) >= 4 and value.isalpha():
                if joint == "sign":
                    before = note.lower[max(line_start(text, label.start), label.start - 300):label.start]
                    code = P["CODE_LINE"].match(before) or P["IN_CALL"].search(before) or text[behind:behind + 1] in ("(", "[", ";") or text[behind:behind + 1] == "." and letter_at(text, behind + 1)
                    found = quoted or not code and P["ALONE"].match(rest)
                else:
                    found = quoted or label.plain and not lower_plural(note, label) and words_of(text[max(0, first - 8):first])[-1:] in (["word"], ["phrase"]) or label.plain and not lower_plural(note, label) and P["CLOSED"].match(rest) and not P["STATELY"].search(value)
            if not found and not quoted and (phrase := P["PHRASE"].match(note.lower, first)):
                stop, count = first, 0
                for word in P["PHRASE_WORD"].finditer(text, first, phrase.end()):  # up to a word that belongs to a sentence
                    if len(word[0]) < 3 or word[0] != word[0].lower() or word[0] in WORDS["SPOKEN"] or word[0] in WORDS["STATES"]:
                        break
                    stop, count = word.end(), count + 1
                if count > (2 if name in ("passphrase", "pass phrase", "pass-phrase") else 3) and not letter_at(text, stop):
                    return first, stop
    else:
        found = opens(value, joint, label.sure) or name in ("token", "secret") and P["UUID"].fullmatch(value.lower()) is not None or label.sure and joint == "sign" and re.fullmatch("[a-z]{12,}", value) and P["ALONE"].match(note.lower[behind:min(behind + 60, line_end(text, behind))]) and not reference(value)
    if not found:
        return None
    if joint and joint != "cell" and value.isdigit() and (unit := P["UNIT"].match(note.lower, first + len(value))) and unit[1] in WORDS["UNITS"]:
        return None
    return (first, last) if quoted else (first, whole_value(text, first, last, ends))


# Names in a text

class Note:
    """A text, the same in small letters, and the names of secrets in it."""

    def __init__(self, text, names=None):
        self.text, self.lower = text, lowered(text)
        self.numbered, self.mingled = lines_with(text) if names is None else ((), ())
        self.held = Seek.held(self.lower) if names is None else ()
        self.names = list(SEEK_NAMES(self.lower, self.held) if names is None else {name for name in names if name in self.lower})
        self.labels = list(labels(self)) if self.names else []
        self.read = 0  # how far in_line() has looked


class Label:
    """The name of a secret in a text."""

    __slots__ = ("before", "env", "full", "kind", "name", "plain", "start", "stop", "sure", "talk")

    def __init__(self, kind, name, start, stop):
        self.kind, self.name, self.start, self.stop = kind, name, start, stop
        self.full = True  # for a password: no short word that means other things too
        self.sure = False  # for a key: said to be a secret one
        self.env = False  # written as a variable: JWT_SECRET
        self.plain = True  # behind "is" an ordinary word counts too
        self.talk = False  # in a line that speaks of it, such as "How to change the password"


def parts_of(text):
    """The words of a name such as dbPassword_new, in small letters."""
    out, word, before = [], "", ""
    for place, letter in enumerate(text):
        if not (letter.isascii() and letter.isalnum()):
            if word:
                out.append(word)
            word = before = ""
            continue
        after = text[place + 1:place + 2]
        if word and (letter.isdigit() != before.isdigit() or letter.isupper() and (before.islower() or before.isupper() and after.isascii() and after.islower())):
            out.append(word)
            word = ""
        word += letter.lower()
        before = letter
    return [*out, word] if word else out


def labels(note):
    """The names of secrets in the text, in order. Of two at one place the longer one counts."""
    places = []
    for name in note.names:
        at = note.lower.find(name)
        while at >= 0:
            places.append((at, -len(name), name))
            at = note.lower.find(name, at + len(name))
    end = 0
    for at, size, name in sorted(places):
        if at >= end and (label := label_at(note, name, at)):
            end = at - size
            yield label


def letter_at(text, place):
    return 0 <= place < len(text) and text[place].isascii() and text[place].isalpha()


def label_at(note, name, at):
    """The name of a secret at this place, or None if the word is a part of another one or names something else."""
    text, lower, size = note.text, note.lower, len(note.text)
    kind, start, stop = NAMES[name], at, at + len(name)
    while start and at - start < 60 and (word_character(text[start - 1]) or start > 1 and text[start - 1] in ".$-" and word_character(text[start - 2])):
        start -= 1
    before = text[start:at]
    loose = name in WORDS["UNCASED"]  # a script without spaces
    if start and text[start - 1] in "+/" or stop < size and (text[stop] in "+/" or word_character(text[stop])) or len(before) > 20:  # in the middle of base64
        around = P["AROUND"].search(text, max(0, at - 100), at)[0] + P["AFTERWARDS"].match(text, at, at + 100)[0]
        if len(around) >= 32 and random_word(around, 3.3):
            return None
    if before and before[-1] not in "_.$-":
        last = (parts_of(before) or [""])[-1]
        if name in WORDS["GLUED"]:
            if not name.isascii() and not loose and letter_at(text, at - 1):
                return None
        elif not (text[at].isupper() and not before[-1].isupper()) and last not in WORDS["BEFORE_SHORT"] and not last.isdigit():
            return None
    elif not before and start and not text[start - 1].isascii() and text[start - 1].isalpha() and not loose:
        return None
    if kind != "S" and lower.startswith("s", stop) and (stop + 1 == size or not word_character(text[stop + 1]) or text[stop].islower() and text[stop + 1].isupper()):
        stop += 1  # the plural
    if stop < size and text[stop].isupper() and text[stop - 1].isupper():
        return None  # PWWq
    if stop < size and (word_character(text[stop]) or text[stop] in "-." and stop + 1 < size and word_character(text[stop + 1])):
        if text[stop].islower() or text[stop] == ".":
            return None  # another word, such as "passwordless", or a part of one: password.length
        after = P["SUFFIX_OF"].match(text, stop)
        after = after[0][:60] if after else text[stop]
        words = parts_of(after)
        if (text[stop] == "-" and letter_at(text, stop + 1) and text[stop + 1].islower() or any(word in WORDS["OTHER_THING"] for word in words)) and not (words and words[-1] in WORDS["SUFFIX"]):
            return None
        if "." in after:
            return None  # a file: secret_keys.c
        stop += len(after)
    elif stop < size and not text[stop].isascii() and text[stop].isalpha() and not loose:
        return None
    label = Label(kind, name, start, stop)
    written = text[start:stop]
    if name in WORDS["FOREIGN"] or name in ("mot de passe", "community string"):
        label.plain = name == "community string"
    label.env = written == written.upper() and written != written.lower() and ("_" in written or before != "")
    earlier = parts_of(before)
    previous = "" if earlier else (P["SPACED_WORD"].search(lower[max(0, at - 24):at]) or ("", ""))[1]
    word = earlier[-1] if earlier else previous
    if kind == "P":
        label.full = name not in ("pass", "pwd", "psk", "clave") or label.env or before != ""
        if name == "pass" and previous in WORDS["NO_PASS"]:
            return None
    elif name == "key":
        if word in WORDS["NO_KEY"] or any(part in ("public", "publishable", "pub", "primary", "foreign") for part in earlier):
            return None
        if word in WORDS["WIFI_KEYS"]:
            label.kind = "P"
        else:
            label.sure = word in WORDS["KEY_OF"]
            label.env = label.env and label.sure
    elif name in ("totp", "2fa seed", "totp seed", "otp seed") or kind == "K" and name.endswith(" code"):
        label.sure = True
    elif name in ("secret", "token"):
        label.sure = word in WORDS["KEY_OF"] or name == "token" and word in WORDS["TOKEN_OF"]
    elif kind == "K":
        label.env = label.env and name in ("credential", "creds", "auth")
    return label


def named(note, spans):
    """Secrets that stand beside their name."""
    for label in note.labels:
        if label.kind == "N":
            code(note, label, spans)
        elif label.kind == "L":
            in_line(note, label, spans)
        elif label.kind == "S":
            if (found := P["SEED_WORDS"].match(note.text, label.stop)) and sum(word in WORDS["SPOKEN"] for word in words_of(found[1])) < 3:
                spans.append(found.span(1))
        else:
            beside(note, label, spans)
            if label.kind == "P" and label.full or label.kind == "W" or label.name in ("credential", "creds") or label.name == "key" and P["NETWORK"].search(note.lower, max(line_start(note.text, label.start), label.start - 80), label.start):
                in_line(note, label, spans)


def in_line(note, label, spans):
    """Whatever looks like a password by itself in a line that speaks of one: "The password Tom gave me: X", "X, Y (nas logins)"."""
    text = note.text
    first, last = max(line_start(text, label.start), label.start - 200), min(line_end(text, label.stop), label.stop + 200)
    first = max(first, note.read)  # an earlier name in the line has seen to what is before that
    if label.kind != "W":  # behind "wifi" fewer words count than behind "password"
        note.read = max(last, first)
    for found in P["LINE_WORD"].finditer(text, first, last):
        word = found[0].rstrip(TRAILING + "!?")
        if shaped(word) and (label.kind != "W" or human(word)) or (len(word) > 11 and word != word.lower() or label.kind in "PL" and P["COUNTED"].search(word) is None and P["PLACED"].search(note.lower, max(first, found.start() - 16), found.start()) is None) and human(word) and not reference(word) or label.name in ("login", "log in") and len(word) > 23 and P["UUID"].fullmatch(word.lower()) is None and opens(word, "is", True):
            spans.append((found.start(), found.start() + len(word)))
    if could := P["COULD_BE"].match(note.lower, label.stop):
        value = text[could.start(1):could.end(1)].rstrip(TRAILING)
        if striking(value) and not reference(value):
            spans.append((could.start(1), could.start(1) + len(value)))


def beside(note, label, spans):
    """The secret of a password or a key: behind a sign, behind "is", right behind the name, or before it."""
    text, lower, after = note.text, note.lower, label.stop
    ends, found = "", None
    if label.start and text[label.start - 1] in "?&":  # ?token=X&page=2
        ends = "&#\"')>"
    elif lower.startswith(("%3d", "%3a"), after):
        ends = "&%"
    elif P["IN_ADDRESS"].search(text[max(text.rfind(space, max(0, label.start - 300), label.start) for space in " \t\n") + 1:label.start]):
        ends = "@/&#"
    joint = P["SIGN"].match(lower, after)
    sign = joint[1] or "" if joint else ""
    if joint and (sign == "|" and P["DELIMITER"].fullmatch(line_after(text, after)) or sign[-1:] == ">" and sign[0] not in "=-<" and "<" not in text[max(line_start(text, label.start), label.start - 300):label.start]
                  or sign == "/" and label.kind != "P" or sign == "|" and label.start and text[label.start - 1] in "${" or sign[:1] == "?" and label.start and text[label.start - 1] in "?&/"):
        joint = None  # the head of a table, a quote, the query of an address
    if joint:
        if sign == "|" and text[joint.end():joint.end() + 1] in ("'", '"'):
            how = "cell"  # 'secret' | 'select'
        else:
            how = "sign" if sign and sign[0] not in "?/<.\u2026" and sign != "::" or joint[2] and label.kind == "P" and label.full else "is" if joint[2] else "cell" if sign[:1] == "<" else ""
        found = judge(note, label, joint.end(), how, ends)
        if not found and sign == "|":
            found = next_cells(note, label, joint.end())
        if not found and label.kind == "K":
            found = headed(note, label, joint.end(), spans)
    if not found and text.startswith(",", after) and (joint := P["BESIDE"].match(lower, after)):  # "Her password, X, still works"
        found = judge(note, label, joint.end(), "")
        if not found and label.kind == "P" and label.full and (word := P["BETWEEN"].match(text, after)) and mixed(word[1]) and not reference(word[1]) and not wordy(word[1]):
            found = word.span(1)
    used = label.start > 0 and text[label.start - 1] in "${"  # $API_KEY
    if not found and not used and (joint := P["COPULA"].match(lower, after)) and "[redacted" not in joint[0]:
        found = judge(note, label, joint.end(), "" if P["FROM"].search(joint[0]) or P["BARE_TO"].search(joint[0]) and not P["CHANGED"].search(lower, max(line_start(text, label.start), label.start - 60), joint.end()) else "is")
        if found and label.kind == "P" and (old := P["FROM_TO"].search(joint[0])):  # "from X to Y"
            first = joint.start() + old.start(1)
            if striking(text[first:first + len(old[1])]) and not reference(text[first:first + len(old[1])]):
                spans.append((first, first + len(old[1])))
    if not found and not used and not text.startswith("](", after) and (joint := P["BESIDE"].match(lower, after)):
        flag = label.start > 1 and text[label.start - 1] == "-" and text[:label.start].rstrip("-")[-1:] in ("", " ", "\t", "\n", "'", '"', "(", "[") and "\n" not in joint[0] and not text.startswith("-", joint.end())
        if label.kind != "K" or label.name in ("key", "token", "secret", "bearer", "credential", "creds", "jwt") or label.name.endswith(" code"):
            found = judge(note, label, joint.end(), "sign" if flag or label.name in ("passcode", "pass code") and text[joint.end():joint.end() + 1].isdigit() else "")
        if not found and label.kind == "P" and label.full and (number := P["PLAIN_NUMBER"].match(text, after)):
            found = number.span(1)  # voicemail password 482133
        if found and "\n" in joint[0] and re.search("[,;\t|]", text[found[0]:found[1]]):
            found = None  # the next row of a table without lines
        if not found and label.kind == "P" and (label.name == "requirepass"
                                                or text.startswith(("'", '"'), joint.end()) and label.name in ("password", "identified by") and P["SQL"].search(lower, max(line_start(text, label.start), label.stop - 200), label.stop)
                                                or label.name == "password" and P["NETRC"].search(lower, max(0, label.start - 120), label.start)):
            found = judge(note, label, joint.end(), "sign")  # IDENTIFIED BY 'X', and "login ann password X" of a .netrc file
    if not found and label.name in ("passphrase", "pass phrase", "pass-phrase", "unlock phrase") and (phrase := P["PHRASE_LINE"].match(text, after)):
        words = words_of(phrase[1])
        if len(words) > 3 and words_only(phrase[1]) and words[0] not in WORDS["OTHER_THING"] and words[0] not in WORDS["VERBS"]:
            found = phrase.span(1)
    if not found and label.name == "secret" and label.sure and (joint := P["BESIDE"].match(lower, after)):
        first, last, _ = value_at(note, joint.end())
        if shaped(text[first:last].rstrip(TRAILING)):
            found = first, whole_value(text, first, last)
    if found:
        spans.append(found)
        chain(note, label, found[1], spans)
    elif label.start and label.full and text[after:after + 1] not in (":", "=") and "[redacted" not in text[after:min(after + 80, line_end(text, after))]:
        reverse(note, label, spans)


def next_cells(note, label, start):
    """| password | prod | X |: the first of the next cells that is a secret."""
    stop = min(line_end(note.text, start), start + LONGEST)
    for _ in range(8):
        bar = note.text.find("|", start, stop)
        if bar < 0:
            break
        start = bar + 1
        while start < stop and note.text[start] in " \t":
            start += 1
        if found := judge(note, label, start, ""):
            return found
    return None


def headed(note, label, start, spans):
    """Authorization: Basic X, and the values of a Cookie line."""
    text = note.text
    if scheme := P["SCHEME"].match(note.lower, start):
        first, last, _ = value_at(note, scheme.end())
        value = text[first:last].rstrip(TRAILING)
        if len(value) >= 8 and not reference(value) and (mixed(value) or random_word(value, 3.5)) and not wordy(value):
            return first, whole_value(text, first, last)
    if label.name == "cookie":
        for found in P["COOKIES"].finditer(text, start, line_end(text, start)):
            if mixed(found[2]) and not reference(found[2]) and not wordy(found[2]) and random_word(found[2], 4.0):
                spans.append(found.span(2))
    return None


def chain(note, label, place, spans):
    """More secrets right behind one: "X and Y", "from X to Y", "X (old: Y)", and the rest of one that a line end broke."""
    text = note.text
    for _ in range(50):
        joint = P["CHAIN"].match(note.lower, place)
        if joint is None:
            return
        first, last, quoted = value_at(note, joint.end())
        value = text[first:last].rstrip(TRAILING)
        if not value or text[last - 1] == ":" or reference(value) or wordy(value) or P["ASSIGNED"].match(value):
            return
        if "\n" in joint[0]:
            alone = blank(text[last + quoted:line_end(text, last)].strip("\"'`*_)|,;"))
            if not alone or len(value) < 8 or not mixed(value) or not random_word(value, 4.0) or label.kind == "P" and not striking(value):
                return
        elif label.kind == "K":
            if not opens(value, "is", False):
                return
        elif len(value) < 6 or not (mixed(value) or value.isdigit() or striking(value)):
            return
        place = last if quoted else whole_value(text, first, last)
        spans.append((first, place))


def reverse(note, label, spans):
    """"X is the wifi password", "use X as the token"."""
    text = note.text
    begin = max(line_start(text, label.start), label.start - 140)
    if not re.search("[ \t<\u2190\u21d0(]", text[begin:label.start]):
        return
    found = P["REVERSE"].search(text, begin, label.start)
    if not found:
        return
    first = last = found.start()
    while first > begin and text[first - 1] not in " \t\n\"'`(":
        first -= 1
    if last - first < 5:
        return
    following = P["FOLLOWED"].match(note.lower, label.stop)
    if following and following[1] in WORDS["OTHER_THING"] and following[1] not in WORDS["GOES_ON"]:
        return
    while last > first and text[last - 1] in TRAILING:
        last -= 1
    while first < last and text[first] in "(<[*_":
        first += 1
    value = text[first:last]
    if value and not reference(value) and (striking(value) or label.kind == "P" and mixed(value) and not wordy(value) and P["SAID_IS"].match(text, last) if label.kind in "PW" else opens(value, "is", False) and random_word(value, 3.6)):
        spans.append((first, last))


def digits_in(text):
    return sum(letter.isascii() and letter.isdigit() for letter in text)


def code(note, label, spans):
    """PIN: 4821, the code for the safe is 4821, CVV 731, 4821 is the code of the gate."""
    text, lower, name = note.text, note.lower, "pin" if label.name in ("pincode", "pin code", "duress") else label.name
    earlier = [word.rstrip(":,") for word in re.split("[ \t_]+", P["CODE_WORDS"].search(lower, max(0, label.start - 40), label.start)[1]) if word]
    last_word, written = earlier[-1] if earlier else "", text[label.start:label.stop]
    parts = P["LETTER_RUN"].findall(written)
    if name == "code" and len(parts) > 1:  # door_code, doorCode
        last_word, earlier = parts[-2].lower(), []
    if last_word not in WORDS["LOCKS"] and last_word not in WORDS["LETTERED"]:
        last_word = last_word.split("-")[-1]
        if last_word not in WORDS["NO_CODES"]:  # "Locker 118, code 4821"
            last_word = next((word for word in earlier if word in WORDS["LOCKS"]), last_word)
    if name == "code" and (last_word in WORDS["NO_CODES"] or len(parts) < 2 and written.lower() not in ("code", "codes")):
        return
    if last_word in WORDS["LETTERED"] and name in ("code", "key", "otp") and lettered(note, label, spans):
        return
    if (written[-1] in "sS" or lower.startswith(" list", label.stop)) and name in ("pin", "code") and (sign := P["CODES_BEGIN"].match(lower, label.stop)) and P["SAID"].search(sign[0]) and (name == "pin" or last_word in WORDS["LOCKS"]):
        for found in P["DIGIT_RUN"].finditer(text, sign.end(), line_end(text, sign.end())):  # "PINs: visa 4821, debit 7730"
            first, last = found.span()
            year = found[0][:2] in ("19", "20") and digits_in(found[0]) == 4 and P["SAID"].search(sign[0])[0] not in (":", "=", "|")
            if 4 <= digits_in(found[0]) <= 10 and not year and not (word_character(text[first - 1]) or text[first - 1] in ".-") and text[last:last + 1] in ("", " ", ",", ";", ".", ")", "*", "\n"):
                spans.append((first, last))
        return
    if written[-1] in "sS" and name == "code" and P["CODES_FOR"].match(lower, label.stop) and not any(last_word in WORDS[some] for some in ("NO_CODES", "VERBS", "OTHER_THING")):
        for found in P["DIGIT_RUN"].finditer(text, label.stop, line_end(text, label.stop)):  # "codes for Ann 4821 and Tom 7730"
            if digits_in(found[0]) in (4, 6) and P["YEAR"].fullmatch(found[0]) is None and not touched(text, *found.span()) and P["CODE_ENDS"].match(lower, found.end()):
                spans.append(found.span())
        return
    if name in ("code", "pin", "combination") and (last_word in WORDS["LOCKS"] or name == "pin") and (change := P["CODE_CHANGE"].match(lower, label.stop)) and min(digits_in(change[1]), digits_in(change[2])) > 3:
        spans += [change.span(1), change.span(2)]  # "changed from 4821 to 7730"
        return
    begin = max(line_start(text, label.start) - 1, label.start - 80, 0)
    if name in ("code", "pin", "combination", "combo", "unlock") and (found := P["CODE_REVERSE"].search(lower, begin, label.start)) and (
            name != "code" or not WORDS["LOCKS"].isdisjoint(re.findall("[a-z0-9]+", lower[begin:label.start] + lower[label.stop:label.stop + 40].split("\n")[0]))):
        spans.append(found.span(1))
        return
    found = P["CODE_AFTER"].match(lower, label.stop)
    if found is None or not is_code(note, label, found, last_word, written):
        return
    first, last = found.span(1)
    spans.append((first, last))
    while name in ("pin", "code", "combination") and (more := P["MORE_CODES"].match(lower, last)):
        first, last = more.span(2)
        if more[1] and (more[1] in WORDS["NUMBERED"] or P["CODE_ENDS"].match(lower, last) is None):  # "visa 4821, phone 7730", "4821, unit 12"
            return
        if not 4 <= digits_in(more[2]) <= 8 or text[last:last + 1] in (":", "%") or last < len(text) and word_character(text[last]):
            return
        spans.append((first, last))


def clock_like(digits):
    """Whether four digits can be a time: 0645."""
    return len(digits) == 4 and digits < "2400" and digits[2] < "6"


def under_prices(note, place):
    """Whether the next line above without a number says that what stands below are prices, sizes or numbers of parts."""
    start = line_start(note.text, place)
    for _ in range(12):
        if start == 0:
            return False
        stop, start = start - 1, line_start(note.text, start - 1)
        line = note.lower[start:stop]
        if line.strip(" \t>|:`-") and P["DIGIT"].search(line) is None:
            return P["PRICES"].search(line) is not None and P["CODE_NAMED"].search(line) is None
    return False


def is_code(note, label, found, last_word, written):
    text, lower, name = note.text, note.lower, "pin" if label.name in ("pincode", "pin code", "duress") else label.name
    first, last = found.span(1)
    following, middle = text[last:last + 1], lower[label.stop:first]
    unit = P["UNIT"].match(lower, last)
    if following and (word_character(following) or following in "%:/" or following in ".," and text[last + 1:last + 2].isdigit() or following == "-" and letter_at(text, last + 1)) or unit and (unit[1] in WORDS["UNITS"] or unit[1] in "\u20ac$") or P["DAY"].fullmatch(found[1]):
        return False
    said, size = P["SAID"].search(middle) is not None, digits_in(found[1])
    if name in ("code", "pin") and size in (4, 6) and "-" not in found[1] and P["YEAR"].fullmatch(found[1]) is None and P["LINE_ENDS"].match(text, last) and P["LIST_MARK"].fullmatch(text, line_start(text, label.start), label.start):
        return True  # "- code 4821" and nothing else in the line
    if name == "code" and P["FAULT"].search(middle):
        return False  # "the code review took 1200"
    if name in ("lock", "door", "gate", "garage", "safe", "alarm", "alarm off", "alarm on") and (P["MONEY"].search(lower, max(line_start(text, first), first - 60), first) or under_prices(note, first)):
        return False  # "the new door is 1890"
    if name in ("cvv", "cvc", "cv2"):
        return size in (3, 4)
    if name in ("ssn", "social security number", "social security no"):
        return size == 9
    if name == "puk":
        return size >= 6
    if name in ("pin", "tan", "otp"):
        capital = written.removesuffix("s") == written.removesuffix("s").upper()
        return size >= 4 and "gpio" not in middle and (capital if name == "tan" else capital or said or name == "otp" and size == 6 or name == "pin" and (last_word != "" or label.name != name or text[max(0, label.start - 2):label.start] in (", ", "; ", ". ") or text[max(0, label.start - 1):label.start] == "/") and not any(last_word in WORDS[some] for some in ("NO_PASS", "SPOKEN", "VERBS")) and last_word not in ("please", "then", "user", "zip", "postal", "area", "post", "part") and P["YEAR"].fullmatch(found[1]) is None or last_word in WORDS["LOCKS"] or last_word in WORDS["OWNERS"])
    if name == "geheimzahl":
        return size >= 4
    if name in ("combination", "combo", "keypad"):
        return size >= 4 and P["RATIO"].fullmatch(found[1]) is None and (said or name == "keypad" or last_word in WORDS["LOCKS"])
    if name in ("key box", "keybox", "lockbox", "lock box", "key safe"):
        return 4 <= size <= 8
    if name in ("alarm", "safe", "door", "gate", "garage", "alarm off", "alarm on") and re.fullmatch("[ \t]+", middle) and following in ("", " ", ",", ";", ".", ")", "\n"):  # "alarm 9328, safe 335387"
        line = lower[max(line_start(text, first), first - 200):min(line_end(text, first), first + 200)]
        return 4 <= size <= 8 and (name in ("alarm", "safe", "alarm off", "alarm on") and not clock_like(found[1]) or any(word in line for word in ("alarm", "keypad", "code", "pin")) and P["SAID"].search(line) is not None)
    if name == "locker":
        return P["TURNS"].fullmatch(found[1]) is not None
    if name in ("lock", "door"):
        clock = size == 4 and found[1] < "2400" and found[1][2] < "6"
        return 4 <= size <= 8 and "|" not in middle and "#" not in middle and not any(word in WORDS["NUMBERED"] for word in re.findall("[a-z]+", middle)) and (name == "lock" or said and not clock)
    if name in ("unlock", "alarm", "gate", "garage", "safe"):  # "alarm: 9328", but not "alarm: 0645" unless the line speaks of a code
        clock = size == 4 and found[1] < "2400" and found[1][2] < "6"
        return 4 <= size <= 8 and middle.rpartition(")")[2].strip(" \t\n>*_") in (":", "=", "\u2013", "\u2014") and (not clock or "code" in lower[max(line_start(text, first), first - 200):min(line_end(text, first), first + 200)])
    place = P["PLACE"].search(middle)
    about = set(re.findall("[a-z0-9]+", place[1])) if place else set()
    if remark := P["REMARK"].match(lower, last):  # "Code: 4821 (gate)"
        about |= set(re.findall("[a-z0-9]+", remark[1]))
    if last_word == "your":
        return 5 <= size <= 8 and said
    if name == "code" and size in (4, 6) and P["YEAR"].fullmatch(found[1]) is None and (last_word in WORDS["HAVING"] or last_word in WORDS["SPOKEN"] or not any(last_word in WORDS[some] for some in ("NO_CODES", "VERBS", "OTHER_THING"))):
        plain = last_word == "" or last_word in WORDS["SPOKEN"] and last_word not in WORDS["HAVING"] or not (last_word.isascii() and last_word.isalpha())  # "the code", not "till code"
        ends = P["CODE_ENDS"].match(lower, last) is not None
        if not plain and (said or ends or size == 6) or ends and size == 6 and "-" not in found[1] or ends and '"' not in middle and (said or middle.strip(" \t") in ("(", ",")):
            return True
    return last_word in WORDS["LOCKS"] and size >= (3 if last_word in ("security", "lock", "suitcase", "luggage") else 4) or not about.isdisjoint(WORDS["LOCKS"]) and size >= 4 and about.isdisjoint(WORDS["NO_CODES"])


def lettered(note, label, spans):
    """Recovery codes: a7ba-d0b6, 431c-dbc3, and 8f3k2 9dm1x, q7w2e 4rt8y"""
    text = note.text
    stop = line_end(text, label.stop)
    sign = P["CODES_BEGIN"].match(note.lower, label.stop, stop)
    if sign is None:
        return False
    some = False
    for found in P["SPLIT_CODE"].finditer(text, sign.end(), stop):
        if split_code(text, *found.span()):
            spans.append(found.span())
            some = True
    for found in P["CODES_LINE"].finditer(text, sign.end(), stop):
        if len(found[0]) >= 6 and digits_in(found[0]) and P["PLAIN"].fullmatch(found[0].lower()) is None and not (wordy(found[0]) and "-" not in found[0]) and (mixed(found[0]) or found[0].replace("-", "").isdigit()):
            spans.append(found.span())
            some = True
    return some


def split_code(text, first, last):
    """Whether words between these places are the parts of one code, 8f3k2 9dm1x, and no sizes, years or a part of something longer."""
    parts = text[first:last].split(" ")
    return not touched(text, first, last) and text[last:last + 1] not in (":", "%") and not any(P["PLAIN"].fullmatch(part.lower()) for part in parts) and not all(P["YEAR"].fullmatch(part) for part in parts)


# Secrets that a heading, a table or a first line names

def label_of(text, names=None):
    """The name of a secret that a heading, the head of a column or a line by itself ends with, or None."""
    text = text.strip(" \t#>*_`\"':|?：")
    if not text or len(text) > 70 or "=" in text or "[redacted" in text:
        return None
    note = Note(text, names)
    if not note.labels:
        return None
    label = max(note.labels, key=lambda label: label.stop)
    if label.kind == "S" and label.name in ("seed", "wallet"):
        label.talk = True
    rest, before = note.lower[label.stop:].strip(" \t*_`\"':"), words_of(note.lower[:label.start])
    if rest and rest not in ("is", "are", "was", "ist") and P["BEHIND_NAME"].fullmatch(rest) is None or len(before) > 6:
        return None
    if label.name == "code" and (before[-1] not in WORDS["LOCKS"] if before else (rest or text.lower() != "codes") and not text.lower().startswith("codes for ")) or label.name in ("alarm", "gate", "garage", "safe", "unlock", "lock", "door", "locker", "alarm off", "alarm on") or label.kind == "K" and not label.sure and label.name not in ("key", "token", "secret", "credential", "creds"):
        return None
    label.before = note.lower[:label.stop]
    label.talk = label.talk or any(word in WORDS["VERBS"] for word in re.findall("[a-z]+", note.lower))
    return label


def bare_part(text, first, last):
    """A part of the text without the spaces, quotes and marks around it, as (start, end)."""
    while first < last and text[first] in " \t":
        first += 1
    while last > first and text[last - 1] in " \t":
        last -= 1
    while last - first > 1 and text[first] in "*_`\"'(<|" or first < last and text[first] in " \t":
        first += 1
    while last > first and text[last - 1] in "*_`\"')>,;|.} \t":
        last -= 1
    return first, last


def cell(text, first, last, label, column=False):
    """The secret in a cell, a list item or a line that a name stands over, as (start, end)."""
    if P["TAG"].match(text[first:last]):
        return None
    first, last = bare_part(text, first, last)
    value = text[first:last]
    if label.kind == "N" and P["LETTERED_NAME"].search(label.before) and (
            P["CODES_LINE"].fullmatch(value) and mixed(value) and len(value) > 5 or P["SPLIT_CODE"].fullmatch(value) and split_code(text, first, last)):
        return first, last
    if not value or len(value) > LONGEST or reference(value):
        return None
    if label.kind == "S":
        good = P["SEEDS"].fullmatch(value) is not None and (not label.talk or len(words_of(value)) > 11)
    elif label.kind == "N":
        size = digits_in(value)
        good = size >= (3 if label.name in ("cvv", "cvc", "cv2") else 4) and P["CODE_CELL"].fullmatch(value) is not None and (len(value) < 12 or " " not in value)
    elif " " in value or "\t" in value:
        if label.kind == "P" and words_only(value) and (column or not label.talk):
            return first, last
        if label.kind != "K" and (some := next((word for word in P["LINE_WORD"].finditer(text, first, last) if shaped(word[0].rstrip(TRAILING))), None)):  # ann / X
            return some.start(), some.start() + len(some[0].rstrip(TRAILING))
        value = words_of(value)[0].rstrip(TRAILING + "`\"'")
        last = first + len(value)
        good = bool(value) and not reference(value) and (chosen(value) if label.kind != "K" else opens(value, "is", label.sure))
    elif label.kind in "LW" or label.name in ("credential", "creds", "secret") and not opens(value, "sign", label.sure):
        good = chosen(value)
    elif label.kind == "P":
        good = (passes(value, "sign", label.name) if label.full or column else chosen(value)) and not (label.name == "pass" and value.isdigit())
        if not good and label.full and not label.talk and re.fullmatch("[A-Za-z]{5,}[!?.]?", value):
            good, last = True, last - value.endswith(".")
    else:
        good = opens(value, "sign", label.sure)
    return (first, last) if good else None


def cells(text, first, last):
    """The cells of a table row between these places, as (start, end)."""
    out, start = [], first
    for place in range(first, last):
        if text[place] == "|" and (place == first or text[place - 1] != "\\"):
            out.append((start, place))
            start = place + 1
    out.append((start, last))
    if not text[out[0][0]:out[0][1]].strip(" \t>"):
        out = out[1:]
    return out[:-1] if out and not text[out[-1][0]:out[-1][1]].strip(" \t\"'}])") else out


def fields(text, first, last, sign):
    """The fields of a line of comma-separated values, as (start, end)."""
    out, start, quoted = [], first, False
    for place in range(first, last):
        if text[place] == '"':
            quoted = not quoted
        elif text[place] == sign and not quoted:
            out.append((start, place))
            start = place + 1
    return [*out, (start, last)]


class Lines:
    """The lines of a text, as (start, end)."""

    def __init__(self, text):
        self.text, self.starts = text, [0]
        at = text.find("\n")
        while at >= 0:
            self.starts.append(at + 1)
            at = text.find("\n", at + 1)

    def __len__(self):
        return len(self.starts)

    def span(self, index):
        return self.starts[index], self.starts[index + 1] - 1 if index + 1 < len(self.starts) else len(self.text)

    def __getitem__(self, index):
        first, last = self.span(index)
        return self.text[first:last]


def placed(note, spans):
    """Secrets whose name stands over them: a heading, a line that ends with it, the head of a column."""
    lines, done = Lines(note.text), -1
    for index in sorted({bisect_right(lines.starts, label.start) - 1 for label in note.labels}):
        if index <= done:
            continue
        line = lines[index]
        if P["LIST_MARK"].match(line).end() == len(line) or ANY_FENCE.match(line):
            continue
        heading = P["HEADING"].match(line)
        if heading is None and index + 1 < len(lines) and re.fullmatch("={3,}|-{3,}", lines[index + 1].strip(" \t>")) and (label := label_of(line, note.names)):
            under_heading(note, lines, index + 1, 1 if "=" in lines[index + 1] else 2, label, spans)
            continue
        if heading is None and (row := columns(note, lines, index, spans)):
            done = row
            continue
        if heading:
            if label := label_of(heading[2], note.names):
                under_heading(note, lines, index, len(heading[1]), label, spans)
        elif label := label_of(line[P["LIST_MARK"].match(line).end():], note.names):
            under_line(note, lines, index, label, spans)


def head_of(text, line, names):
    """The name of a secret at the head of a column. "Code" is one beside "door", and "pin" is none beside "signal"."""
    label, lower = label_of(text, names), line.lower()
    if label is None and text.strip(" \t*_").lower() in ("code", "codes") and P["LOCK_NOUN"].search(lower):
        return label_of("door code", names)
    return None if label and label.name == "pin" and P["WIRING"].search(lower) else label


def columns(note, lines, index, spans):
    """Take the secrets of a table or of comma-separated values whose first line is this one. The last line of it, or 0 if it is none."""
    text, size = note.text, len(lines)
    if index + 1 == size:
        return 0
    first, last = lines.span(index)
    first += len(text[first:last]) - len(text[first:last].lstrip(" \t>"))
    line, following = text[first:last], lines[index + 1]
    if "|" in line and "-" in following and P["DELIMITER"].fullmatch(following):
        heads, row, sign = [head_of(text[a:b], line, note.names) for a, b in cells(text, first, last)], index + 2, "|"
    else:
        sign = next((sign for sign in "\t;," if sign in line and sign in following), None)
        if sign is None:
            return 0
        parts = fields(text, first, last, sign)
        a, b = parts[0]
        parts[0] = max(a, *(text.rfind(mark, a, b - 1) + 1 for mark in "\":.")), b  # other words can stand before the first name
        if not all(P["HEAD_FIELD"].fullmatch(text[a:b]) for a, b in parts):
            return 0
        heads, row = [head_of(text[a:b].replace("_", " "), line, note.names) for a, b in parts], index + 1
    if not any(heads):
        return 0
    begin = row
    while row < size and sign in lines[row]:
        parts = cells(text, *lines.span(row)) if sign == "|" else fields(text, *lines.span(row), sign)
        if sign != "|" and len(parts) < len(heads) - 1:
            break
        for head, part in zip(heads[max(0, len(heads) - len(parts)):] if sign == "|" else heads, parts):  # words can stand before the first line
            if head and (found := cell(text, *part, head, column=True)) and (head.full or head.kind != "P" or chosen(text[found[0]:found[1]])):
                spans.append(found)
        row += 1
    return row - 1 if row > begin else 0


def under_heading(note, lines, index, depth, label, spans):
    """Take the secrets from the section of a heading that names them, up to the next heading that is no lower or names some itself."""
    waiting = True
    for row in range(index + 1, len(lines)):
        first, last = lines.span(row)
        line = note.text[first:last]
        if not line.strip(" \t>") or ANY_FENCE.match(line) or COMMENT.fullmatch(line):
            continue
        if heading := P["HEADING"].match(line):
            if len(heading[1]) <= depth or label_of(heading[2], note.names):
                return
            waiting = False
            continue
        first += P["LIST_MARK"].match(line).end()
        took = entry(note, first, last, label, spans, alone=waiting, section=not waiting)
        waiting = waiting and bool(took) and label.kind in "NS"


def under_line(note, lines, index, label, spans):
    """Take the secrets from the lines below one that only names them: the next one with text, and a list or a block of such lines."""
    text = note.text
    line = lines[index]
    indent, marked = len(line) - len(line.lstrip(" \t>")), P["LIST_MARK"].match(line)[0].strip(" \t>") != ""
    blanks, took = 0, False
    for row in range(index + 1, len(lines)):
        first, last = lines.span(row)
        line = text[first:last]
        if not line.strip(" \t>"):
            blanks += 1
            if blanks > (0 if took and not marked and row + 1 < len(lines) and P["LIST_MARK"].match(lines[row + 1])[0].strip(" \t>") == "" else 2):
                return
            continue
        if ANY_FENCE.match(line) or COMMENT.fullmatch(line):
            if took:
                return
            continue
        mark = P["LIST_MARK"].match(line)
        item, deep = mark[0].strip(" \t>") != "", len(line) - len(line.lstrip(" \t>"))
        if P["HEADING"].match(line) or marked and item and deep <= indent and not took and len(words_of(line[mark.end():])) > 1:
            return
        if marked and item and deep <= indent and took:
            return
        if label_of(line[mark.end():], note.names) or not entry(note, first + mark.end(), last, label, spans, alone=not took or item or label.kind in "NS"):
            return
        took = True


def entry(note, first, last, label, spans, alone, section=False):
    """Take the secret from a line under a name: the line itself, or what stands in it behind the name of a service. alone: it is the first one, so a plain word counts too."""
    text = note.text
    line = text[first:last]
    if alone or not re.search("[ \t:=|]", line.strip(" \t")):
        found = cell(text, first, last, label)
        if found and not (section and label.name == "code"):
            spans.append(found)
            return True
    if label.kind == "N" and (listed := P["LISTED_CODE"].fullmatch(line)) and P["YEAR"].fullmatch(listed[1]) is None:
        spans.append((first + listed.start(1), first + listed.end(1)))
        return True
    if label.kind in "SN" or label.kind == "P" and not label.full:
        return False
    loose = label.kind != "K" or label.name in ("credential", "creds", "secret")
    for _ in range(8):
        found = P["ENTRY"].match(line)
        if found is None:
            return False
        name, start = found[1].strip(" \t*_`\"'|").lower(), first + found.start(2)
        a, b, quoted = value_at(note, start)
        value = text[a:min(b, last)].rstrip(TRAILING)
        if value and not reference(value) and (not wordy(value) or label.kind == "P" and human(value)) and name not in WORDS["PLAIN_FIELDS"]:
            rest = text[a + len(value):last].strip("\"'`*_|)")
            if label.kind == "K" and opens(value, "is", True) or loose and (chosen(value) or label.kind == "P" and mixed(value) and len(value) >= 6 and blank(rest) and ":" in line[found.end(1):found.start(2)]):
                spans.append((a, a + len(value)) if not quoted else (a, b))
                return True
        first, line = start, text[start:last]
    return False


def pairs(note, spans):
    """name: DB_PASSWORD, value: X, as in Kubernetes files, XML and JSON."""
    for label in note.labels:
        if label.kind in "PK" and (after := P["PAIR_AFTER"].match(note.lower, label.stop)) and P["PAIR_BEFORE"].search(note.lower, max(0, label.start - 20), label.start):
            if found := judge(note, label, after.end(), "sign"):
                spans.append(found)


# Commands and addresses

def placeholder(value):
    """Whether what stands at the place of a password only shows that one goes there."""
    small = value.lower().strip("[]<>")
    return not small or small in WORDS["PLACEHOLDERS"] or value[0] in "<{[*" or P["VARIABLE"].fullmatch(value) is not None or value.startswith(("${", "$(")) or small.startswith("%7b") or small.endswith(("password", "_pass")) or same(value) or "[redacted" in small


def lines_with(text):
    """The lines with a number of three digits or three small ones, and those with letters and digits in one word, as two lists of (start, end)
    with the line end before them. Lines that follow each other are one. In no others can there be a code, or a password as people choose them."""
    numbered, mingled, place, begin, end = [], [], 0, 0, -1
    small, number, both = 0, False, False

    def close():
        for wanted, out in ((number or small > 2 and P["TRIPLE"].search(text[begin:end].lower()), numbered), (both, mingled)):
            if wanted:
                first = max(begin - 1, 0)
                if out and out[-1][1] == first:
                    first = out.pop()[0]
                out.append((first, end))

    while found := P["DIGIT"].search(text, place):
        at = found.start()
        if at > end:
            close()
            begin, end, small, number, both = line_start(text, at), line_end(text, at), 0, False, False
        first = max(text.rfind(" ", begin, at), text.rfind("\t", begin, at), begin - 1) + 1
        place = P["WORD_END"].search(text, at).start()
        word = text[first:place]
        small += (len(word) + 1) // 2  # as many small numbers can be in it
        number = number or len(word) > 2 and P["THREE"].search(word) is not None
        both = both or len(word) > 5 and P["LETTER"].search(word) is not None
    close()
    return numbered, mingled


def places_in(lower, lines, word):
    """Where a word stands in these lines."""
    for first, last in lines:
        while (at := lower.find(word, first, last)) >= 0:
            yield at
            first = at + 1


def elsewhere(text, first, last):
    """Whether the line of a number speaks of something else than a lock: of a postal code, or of a price or a measure and no code."""
    if text[last:last + 1] in (".", ",") and text[last + 1:last + 2].isdigit():
        return True  # 1204.40
    begin = line_start(text, first)
    line = lowered(text[begin:line_end(text, last)])
    before = P["WORD_BEFORE"].search(line, 0, first - begin)
    if before and before[1] in WORDS["PAGES"]:
        return True
    return P["FAULT"].search(line) is not None or P["OTHER_CODE"].search(line) is not None or P["TRADE"].search(line) is not None and P["CODE_NAMED"].search(line) is None


def taken(command, found):
    """The part of a command's match that is the secret, as (start, end), or None."""
    doubtful, _, lines, words, _ = command
    group = next((number for number in range(1, len(found.groups()) + 1) if found[number]), 0)
    (first, last), value = found.span(group), found[group] or ""
    if words[0] == "echo" and "chpasswd" in found[0] and ":" in value:
        first += value.index(":") + 1
        value = found.string[first:last]
    if lines and value[-1:] in TRAILING:
        value = value.rstrip(TRAILING)
        last = first + len(value)
    if not group or not value or placeholder(value) or doubtful & 2 and elsewhere(found.string, first, last) or doubtful & 1 and ("/" in value or lines and (P["YEAR_NAME"].fullmatch(value) or len(value) > 31 and P["HEX"].fullmatch(value)) or not chosen(value.rstrip("=")) or reference(value, "")) or words[0] == "login" and re.fullmatch("[0-9:]+", value) or words[0] == "zip" and P["FILE"].fullmatch(value.lower()):
        return None
    return first, last


def commands(note, spans):
    text, lower = note.text, note.lower
    if "://" in text:
        spans += [found.span(2) for found in P["ADDRESS"].finditer(text) if (len(found[2]) > 3 or mixed(found[2])) and not placeholder(found[2]) and not re.match("[0-9]{1,5}/", found[2])]
        spans += [found.span(1) for found in P["ADDRESS_TOKEN"].finditer(text) if mixed(found[1]) and not wordy(found[1])]
        for found in P["SIGNED"].finditer(lower) if "=" in text else ():
            value = text[found.start(1):found.end(1)]
            if mixed(value) and not wordy(value) and random_word(value, 4.0):
                spans.append(found.span(1))
        for found in P["HOOK"].finditer(lower) if "hook" in lower or "/deploy/" in lower else ():  # whoever knows the address of a webhook can call it
            for part in P["LONG_PART"].finditer(text, found.start(), found.end()) if not P["CODE_HOST"].search(found[0]) else ():
                if mixed(part[0]) and not wordy(part[0]) and random_word(part[0], 5.0):
                    spans.append(part.span())
    there = COMMAND_WORDS(lower, note.held)
    if note.numbered:
        there |= CODE_WORDS(lower, note.held)
    if note.mingled:
        there |= SAID_WORDS(lower, note.held)
    if "-" in lower:
        there |= FLAG_WORDS(lower, note.held)
    for number in sorted({number for word in there for number in BY_WORD[word]}):
        _, _, lines, _, pattern = COMMANDS[number]
        for found in (found for first, last in (note.numbered if lines == "#" else note.mingled) for found in pattern.finditer(text, first, last)) if lines else pattern.finditer(text):
            if span := taken(COMMANDS[number], found):
                spans.append(span)
    for name, sign in (("BARE_ADDRESS", "@"), ("MAIL_PAIR", "@"), ("SLASH_PAIR", " / ")):
        at = text.find(sign)
        while at >= 0:
            begin, stop = max(line_start(text, at) - 1, at - 104, 0), min(line_end(text, at), at + 260)
            found = P[name].search(text, begin, stop) if name != "BARE_ADDRESS" or ":" in text[begin:at] else None
            if found and found.start() <= at < found.end():
                value = found[1].rstrip(TRAILING)
                if chosen(value) and not reference(value) and (
                        not text.startswith("sha", found.end(1) + 1) and "mailto:" not in found[0] if name == "BARE_ADDRESS"
                        else "/" not in value and "?" not in value and value.count("@") + value.count(".") < 2 and (len(value) >= 8 or signed(value)) and (name != "SLASH_PAIR" or digits_in(value) > 2 or signed(value) or human(value) and len(value) > 11)):
                    spans.append((found.start(1), found.start(1) + len(value)))
            at = text.find(sign, at + 1)
    for account in WORDS["ACCOUNTS"] if note.mingled else ():
        for at in places_in(lower, note.mingled, account):
            if not at or not (word_character(text[at - 1]) or text[at - 1] in "./@-"):
                if found := P["ADMIN_PAIR"].match(lower, at + len(account)):
                    value = text[found.start(1):found.end(1)].rstrip(TRAILING)
                    if shaped(value) or human(value) and P["COUNTED"].search(value) is None and not reference(value) and value[0] not in "0123456789":
                        spans.append((found.start(1), found.start(1) + len(value)))
    if note.numbered and PLACES.any(lower, note.held):
        for name, words in (("UNLOCKS", WORDS["OPENERS"]), ("PRESS", WORDS["PRESSERS"])):
            for word in words:
                for at in places_in(lower, note.numbered, word):
                    found = P[name].match(lower, at) if not at or not word_character(text[at - 1]) else None
                    if found and digits_in(found[1]) >= 4 and not touched(text, *found.span(1)) and text[found.start(1) - 1] != "#":
                        unit = P["UNIT"].match(lower, found.end(1))
                        line = lower[line_start(text, at):line_end(text, found.end())]
                        if not (unit and unit[1] in WORDS["UNITS"]) and not WORDS["PLACES"].isdisjoint(re.findall("[a-z0-9]+", line)):
                            spans.append(found.span(1))
    if "(" in text and CALL_NEAR.any(lower, note.held):
        for found in P["CALL"].finditer(lower):
            for string in P["STRING"].finditer(text, found.start(), found.end()):
                value = string[1] or string[2]
                if chosen(value) and not reference(value) and "/" not in value and "." not in value:
                    spans.append(string.span(1) if string[1] else string.span(2))
    if "\n" in text and USER_NEAR.any(lower, note.held):
        for found in P["USER_LINE"].finditer(lower):
            value = text[found.start(1):found.end(1)]
            if chosen(value) and not reference(value) and "=" not in value and ";" not in value and "," not in value:
                spans.append(found.span(1))
    if ("p:" in lower or "p=" in lower) and ("u:" in lower or "u=" in lower or "user" in lower or "u/n" in lower):
        for found in P["USER_P"].finditer(lower):
            value = text[found.start(1):found.end(1)].rstrip(TRAILING)
            if value and mixed(value) and not reference(value):
                spans.append((found.start(1), found.start(1) + len(value)))
    if WALLET_NEAR.any(lower, note.held):
        for found in P["SEED_LINE"].finditer(text):
            words = words_of(found[1])
            if len(words) in (12, 15, 18, 21, 24) and not any(word in WORDS["SPOKEN"] for word in words):
                spans.append(found.span(1))
    if text.count(":") > 3 and P["PGPASS_END"].search(text):
        for found in P["PGPASS"].finditer(text):
            if "//" not in found[0] and not reference(found[1]) and (mixed(found[1]) or found[1].isalpha()):
                spans.append(found.span(1))


def noun_in(lower, held):
    """Whether a text can name a lock. openings() takes no number for a code without one, or without the word for a code, which is a name too."""
    return SEEK_NOUNS.any(lower, held) or any([stem in lower for stem in WORDS["SHORT_STEMS"]]) and P["SHORT_NOUN"].search(lower) is not None


def openings(note, spans):
    """A number in a line that speaks of a lock and of opening it: "The padlock on the shed opens at 4821"."""
    text, lower = note.text, note.lower
    if not note.numbered or not (noun_in(lower, note.held) or P["CODE_WORD"].search(lower)):
        return
    doubts = []
    for found in P["LONE_NUMBER"].finditer(text):
        first, last = found.span(1)
        if touched(text, first, last) and not (text[max(0, first - 1):first] == "=" and not touched(text[first:], 0, last - first)) or first and text[first - 1] in "#$\u20ac\u00a3:~+" or text[last:last + 1] and text[last] in ":%" or text[last:last + 1] == "," and text[last + 1:last + 2].isdigit():
            continue
        begin = line_start(text, first)
        if P["AREA_CODE"].search(text, max(begin, first - 5), first):
            continue  # the end of a telephone number
        if P["NUMBER_GOES_ON"].match(text, last):
            continue  # its beginning
        if begin > 1 and text[begin - 2] == "?":  # the answer to a question
            begin = line_start(text, begin - 1)
        ahead, behind = max(begin, first - 160), min(line_end(text, last), last + 80)
        while begin < ahead < first and text[ahead - 1] not in " \t\n":  # not from the middle of a word: a headlock is no lock
            ahead += 1
        while last < behind < len(text) and text[behind] not in " \t\n":
            behind -= 1
        line = lower[ahead:behind]
        if P["OTHER_CODE"].search(line) or P["PROGRAM"].search(line) and P["WALL"].search(line) is None:
            continue
        if P["LOCK_NOUN"].search(line) is None and not (  # without a lock the number has to stand by itself
                digits_in(found[1]) in (4, 6) and P["MACHINE_CODE"].search(line) is None and P["SET_OFF"].search(lower, max(begin, first - 100), first) and P["CODE_DONE"].match(text, last)):
            continue
        before = P["WORD_BEFORE"].search(lower, max(line_start(text, first), first - 30), first)
        word = before[1] if before else ""
        if P["ABBREVIATION"].search(text, max(begin, first - 6), first) and word not in WORDS["CODE_SAYING"] and P["LOCK_NOUN"].fullmatch(word) is None:
            continue  # licence plate KLM 4471
        if text[max(0, first - 1):first] == "=" and P["LOCK_NOUN"].fullmatch(word) is None:
            continue  # maxAge=3600
        if (digits_in(found[1]) == 7 or before and '"' in before[0]) and word not in WORDS["CODE_SAYING"]:
            continue  # a telephone number, or data
        if word in WORDS["NUMBERED"] and "," not in before[0] or word in WORDS["NAMED_DOORS"] and digits_in(found[1]) != 6 and re.fullmatch("[a-z]+[ \t]+", before[0]) and P["STAY"].search(line) is None or word not in WORDS["CODE_SAYING"] and (P["YEAR"].fullmatch(found[1].rstrip("*")) or clock_like(found[1].rstrip("*")) and (word in WORDS["TIMES"] or P["TIME_RANGE"].search(lower, max(begin, first - 14), first))):
            continue
        timed = word not in WORDS["CODE_SAYING"] and clock_like(found[1].rstrip("*")) and ((word not in ("alarm", "gate") or found[1] < "1000") and word not in WORDS["UNTIMED"] and word != "door" and text[first - 1:first] != "(" and P["CODE_SAID"].search(line) is None)
        if P["MONEY"].search(lower, max(begin, first - 60), first) or text[max(0, first - 1):first] == "(" and letter_at(text, first - 2):
            continue
        if under_prices(note, first) or P["OPENING"].search(line) is None and P["PRICED"].search(line):
            continue
        if P["OPENING"].search(line) is None and before and ("|" in before[0] or ";" in before[0]):
            continue  # a table of other things
        if P["OPENING"].search(line) is None and (digits_in(found[1]) not in (4, 6) or P["CODE_ENDS"].match(lower, last) is None or first and text[first - 1] in "`|"):
            continue  # nothing says that it is a code, so it has to look like one
        if (other := P["FOR"].match(lower, last)) and P["LOCK_NOUN"].search(lower, other.end(), min(other.end() + 16, line_end(text, last))) is None and P["OPENING"].search(line) is None:
            continue
        unit = P["UNIT"].match(lower, last)
        if unit and (unit[1] in WORDS["UNITS"] or unit[1] in "\u20ac$" or unit[1][-1] == "s" and unit[1] not in ("is", "was", "as", "opens", "works", "unlocks", "disarms", "this", "gets", "unless")):
            continue
        (doubts if timed else spans).append((first, last))
    if doubts:  # 1132 can be a time, but not in "gate 8821, alarm 1132"
        coded = {line_start(text, a) for a, b in spans if text[a:b].rstrip("#*").isdigit()}
        spans += [(first, last) for first, last in doubts if line_start(text, first) in coded]


def lone(note, spans):
    """Kiln4821: one word with a number behind it and nothing around that names it."""
    text = note.text
    for name in ("LONE_PASSWORD", "LONE_SAID"):
        for found in (found for first, last in note.mingled for found in P[name].finditer(text, first, last)):
            first = found.start(1)
            value = found[1].rstrip(TRAILING + "!?")
            if (found[2] or "").lower() not in WORDS["NUMBERED_NAMES"] and P["YEAR_NAME"].fullmatch(value) is None and P["SIZED"].fullmatch(value.lower()) is None:
                spans.append((first, first + len(value)))


def logins(note, spans):
    """User and password beside each other: "Login: kiln / X", "creds: kiln X", "log in with kiln:X"."""
    text, place = note.text, 0
    if not LOGIN_NEAR.any(note.lower, note.held):
        return
    while found := P["LOGIN"].search(note.lower, place):
        place = found.start(1)
        first = found.start(3)
        value = text[first:found.end(3)].rstrip(TRAILING)
        if value and "//" not in value and not reference(value) and not reference(found[1]) and not wordy(value) and (chosen(value) or found[2] in ("/", ":") and mixed(value) and len(value) >= 6):
            place = found.end(3)
            spans.append((first, first + len(value)))


def cards(note, spans):
    """Card numbers, by their check digit, and the numbers of the American social security."""
    text = note.text
    for number in P["LONG_NUMBER"].finditer(text):
        begin, stop = number.span()
        if stop - begin > 40 and P["DRIVE_KEY"].fullmatch(number[0]) is None:
            continue  # a row of numbers
        if P["DRIVE_KEY"].fullmatch(number[0]):  # what unlocks a disk that Windows encrypted
            spans.append((begin, stop))
        if P["SSN"].fullmatch(number[0]) and not touched(text, begin, stop) and number[0][0] != "9" and number[0][:3] not in ("000", "666"):
            spans.append((begin, stop))
        for found in P["CARD"].finditer(text, begin, stop):
            first, last = found.span()
            digits = [int(digit) for digit in found[0] if digit.isdigit()]
            doubled = [digit * (2 if place % 2 else 1) for place, digit in enumerate(reversed(digits))]
            if sum(value - 9 if value > 9 else value for value in doubled) % 10 == 0 and len(set(digits)) > 1 and not touched(text, first, last) and (
                    len(digits) < last - first or P["CARD_WORD"].search(note.lower, max(0, first - 60), last + 40)):
                spans.append((first, last))
                if more := P["AFTER_CARD"].match(note.lower, last):  # 09/29 and the number on the back
                    spans.append(more.span(1 if more[1] else 2))


def touched(text, first, last):
    """Whether a number is a part of something longer."""
    return first > 0 and (word_character(text[first - 1]) or text[first - 1] in ".-/=+") or last < len(text) and (word_character(text[last]) or text[last] in "-/" or text[last] == "." and text[last + 1:last + 2].isdigit())


# Base64, hex and long random words

def readable(data):
    """Bytes as text if they are text: nearly all of them printable. UTF-16 loses its zeros first."""
    if b"\0" in data:
        data = data.replace(b"\0", b"")
    if len(data) < 6:
        return None
    good = sum(byte in (9, 10, 13) or 31 < byte < 127 for byte in data)
    return data.decode("ascii", "replace") if good * 20 >= len(data) * 19 else None


def decoded(word):
    """What a word says in base64 or hex, if that is text."""
    word = word.rstrip("=")
    if len(word) % 2 == 0 and P["HEX"].fullmatch(word) and (text := readable(bytes.fromhex(word))):
        return text
    if len(word) % 4 == 1:
        return None
    try:
        return readable(a2b_base64(word.replace("-", "+").replace("_", "/") + "=" * (-len(word) % 4)))
    except (NotBase64, ValueError):
        return None


def coded(note, spans, depth):
    """Words of base64 or hex that say a secret, and long words of random letters and digits that no name or address explains."""
    text = note.text
    known, at = sorted(spans), 0
    public = [found.start() for found in OPEN_BLOCK.finditer(text) if found[1] == "BEGIN"] if "-BEGIN" in text else []
    closed = [found.end() for found in OPEN_BLOCK.finditer(text) if found[1] == "END"] if public else []
    before = -1  # where the last one ended
    for found in P["RUN"].finditer(text):
        first, last = found.span()
        word = found[0]
        while at < len(known) and known[at][1] <= first:
            at += 1
        if at < len(known) and known[at][0] <= first and known[at][1] >= last:
            continue
        if public and (opened := bisect_right(public, first)) and not any(public[opened - 1] < end <= first for end in closed[max(0, opened - 2):opened + 1]):
            continue
        plain = word == word.lower()
        said = None if (plain or word == word.upper()) and not P["HEX"].fullmatch(word) else decoded(word)
        if said is not None:
            said = said.strip(" \t\n\r")
            hide = follows(text, before, first, last) or secrets(said, depth + 1) or P["PAIR_ONLY"].fullmatch(said) and striking(said.split(":")[1])
        else:
            hide = random_alone(text, first, last, word) or follows(text, before, first, last) and mixed(word)
        if hide:
            spans.append((first, last))
            before = last
            if last - first >= 60 and (tail := P["SHORT_END"].match(text, last)):  # the last line of a long base64 text is shorter than the others
                spans.append(tail.span(1))


def follows(text, before, first, last):
    """Whether a word stands alone on the line below the last one that was hidden."""
    return before >= 0 and text[before:first].strip(" \t>") == "\n" and blank(text[last:line_end(text, last)])


def random_alone(text, first, last, word):
    """Whether a long word is random and neither a part of an address or a path nor introduced as a hash or the id of something."""
    word = word.rstrip("=")
    if len(word) < 24 or word.startswith(("AAAA", "sha1-", "sha256-", "sha384-", "sha512-")) or P["OBJECT_ID"].fullmatch(word) or P["PATH_START"].match(word) or not (re.search("[a-z]", word) and re.search("[A-Z]", word) and re.search("[0-9]", word)) or not random_word(word, 2.9) or wordy(word):
        return False
    pieces = re.split("[/_-]", word)
    while len(pieces) > 1 and P["WORDY"].fullmatch(pieces[0]):
        pieces = pieces[1:]
    rest = "".join(pieces)
    if not (re.search("[a-z]", rest) and re.search("[A-Z]", rest)):
        return False  # KILN_FUSE_9f86d081884c7d65
    if max(map(len, pieces)) < 8 or any(re.fullmatch("[A-Z]?[a-z]{5,}", piece) for piece in pieces):
        return False
    ahead = text[max(max(text.rfind(space, max(0, first - 2000), first) for space in " \t\n\"'`(<>|") + 1, first - 2000, 0):first]
    behind = text[last:last + 2]
    if "://" in ahead or "www." in ahead or "@" in ahead or "data:" in ahead or ahead.endswith((".", "/", "\\")) or behind[:1] == "@" or behind[:1] in (".", "/", "\\") and behind[1:].isalpha():
        return False
    before = text[max(0, first - 40):first]
    return P["EXPLAINED"].search(lowered(before)) is None and P["NAMED_ID"].search(before) is None


# All of it together

def view_of(text):
    """The text as a reader sees it, and where its parts stood, as (place in it, place in the text, characters): without characters that nobody
    sees, and without the backslash that Markdown and JSON put before a sign."""
    out, parts, size, at = [], [], 0, 0

    def add(piece, place, takes):
        nonlocal size
        if piece:
            out.append(piece)
            parts.append((size, place, takes))
            size += len(piece)

    for found in ODD.finditer(text):
        place, letter = found.start(), found[0]
        if place < at:
            continue
        add(text[at:place], place - (place - at), 1)
        following = text[place + 1:place + 2]
        at = place + 1
        if letter in INVISIBLE:
            continue
        if letter in FOLDED:
            add(FOLDED[letter], place, 1)
        elif letter in SPACES or PICTURE.match(letter):
            add(" ", place, 1)
        elif following == "\\":
            add("\\\\", place, 1)
            at = place + 2
        elif following and following in "nrt" and (text[place + 2:place + 3].isalpha() or text[place + 2:place + 3] and text[place + 2] in "\"'*#>-\\ |`:[(+=~_"):
            add("\n " if following == "n" else "  ", place, 1)  # a line end, so that a table in a JSON string is still one
            at = place + 2
        elif following and following in ESCAPED:
            continue
        else:
            add("\\", place, 1)
    add(text[at:], at, 1)
    return "".join(out), parts


# The shortcut. Most text is ordinary prose, and most names of notes are words and numbers with signs between them. No key, no address and no
# command with options can be in either, and no letter stands beside a digit. So only the rules that go by words are left, and each of those
# looks at a text only where it holds a word that the rule asks for. opened() asks for all these words at once. They come from the very lists
# that the rules use, so that a new word in redact_rules.txt opens the door by itself.
PROSE = Lazy(r"[#* \n]*+(?>(?:[A-Z]?[a-z]{1,14}|[A-Z]{1,5}|[0-9]{1,5}(?![,.;:!?]? +[0-9]))[,.;:!?]?(?:[ \n][#* \n]*+|\Z))*+")
LONE_LINE = Lazy(r"\n *[A-Za-z0-9.,;:!?]+ *\n")  # over such a line a token could go on that line ends broke more than once
PLAIN_PATH = Lazy("(?:[A-Z]?[a-z]+|[A-Z]{1,15}|[0-9]{1,8})(?:[-_/. ]+(?:[A-Z]?[a-z]+|[A-Z]{1,15}|[0-9]{1,8})){0,40}")
OPTION = Lazy(" -[A-Za-z-]")
LONG_RUN = Lazy("[A-Za-z0-9+/_-]{16}")
CITE_END = Lazy(":[0-9]{1,6}(?:-[0-9]{1,6})?\\Z")
ANY_TOKEN = Lazy("|".join(re.escape(token[0]) for token in TOKENS))


def door(*lists, lines=()):
    """What asks for the words of some lists and of the commands that are looked for in these kinds of lines. Of a command that asks for a single
    sign, letter or digit, the secret has a letter beside a digit, or is long and has capitals; and "-p" is an option."""
    words = {word for name in lists for word in (NAMES if name == "NAMES" else WORDS[name])} | {word for _, _, some, words, _ in COMMANDS if some in lines for word in words if len(word) > 1 and word != "-p "}
    out = Seek(words)
    out.signs = [sign for sign in out.signs if re.fullmatch("[a-z0-9 #*,.;:!?_/-]+", sign)]  # no other can be in such a text
    return out


DOORS = door("NAMES", "LOGIN_NEAR", "USER_NEAR", "CALL_NEAR", "WALLET_NEAR", lines=("",))
NUMBER_DOORS = door("PLACES", lines=("#",))
MINGLED_DOORS = door(lines=("%",))
ACCOUNT = Lazy(r"(?:\A|[^a-z0-9_./@-])(?:" + "|".join(sorted(WORDS["ACCOUNTS"])) + r")[ \t/:,|]")


def opened(lower, held):
    """Whether a text of plain words holds one that some rule asks for, and a number where the rule needs one."""
    if DOORS.any(lower, held) or "p:" in lower and "u:" in lower:
        return True
    if P["THREE"].search(lower) is None and (P["DIGIT"].search(lower) is None or P["TRIPLE"].search(lower) is None):
        return False
    return NUMBER_DOORS.any(lower, held) or P["LONE_NUMBER"].search(lower) is not None and noun_in(lower, held) and P["LOCK_NOUN"].search(lower) is not None


def prose(text):
    return PROSE.fullmatch(text) is not None and ("\n" not in text or LONE_LINE.search(text) is None)


def plain(path):
    """Whether a path or a cite is words and numbers in which no rule can find anything, as nearly every one is."""
    trimmed = CITE_END.sub("", path) if ":" in path else path
    if PLAIN_PATH.fullmatch(trimmed) is None or " / " in path or " -" in path and OPTION.search(path) or P["SSN"].search(path) or P["MANY_DIGITS"].search(path):
        return False
    lower = path.lower()
    held = Seek.held(lower)
    if opened(lower, held) or lower != path and LONG_RUN.search(path) or ANY_TOKEN.search(path) and shapes_in(path, 0):
        return False
    return P["DIGIT"].search(trimmed) is None or not MINGLED_DOORS.any(lower, held) and ACCOUNT.search(lower) is None


def secrets(text, depth=0, look=None):
    """Where the text holds secrets, as (start, end) in order. No two of them overlap. look: found_in(), or a part of it."""
    if prose(text):
        lower = text.lower()
        return found_in(text, depth, True) if look is None and opened(lower, Seek.held(lower)) else []
    if ".md" in text and len(text) < 200 and plain(text):
        return []
    look = look or found_in
    if ODD.search(text) is None:
        return look(text, depth)
    view, parts = view_of(text)

    def place(at):
        begin, where, _ = parts[bisect_right(parts, (at, len(text), 0)) - 1]
        return where + at - begin

    out = []
    for first, last in look(view, depth):
        first, last = place(first), place(last - 1) + 1 if last > first else place(first)
        if out:
            first = max(first, out[-1][1])
        if first <= last:
            out.append((first, last))
    return out


def found_in(text, depth, prose=False):
    """prose: the text is of the kind in which only the rules that go by words can find something."""
    spans = []
    if prose:
        pass
    elif "PRIVATE" in text or "SECRET" in text or "Private-Lines" in text:
        lines = Lines(text)
        for first, last in blocks(text.split("\n")):
            spans += [lines.span(index) for index in range(first, last + 1)]
        if spans:  # nothing else is looked for in a key block
            pieces, at = [], 0
            for first, last in spans:
                pieces += [text[at:first], "\x01" * (last - first)]
                at = last
            text = "".join([*pieces, text[at:]])
    whole = len(spans)
    if not prose:
        tokens(text, spans)
    note = Note(text)
    if note.labels:
        named(note, spans)
        placed(note, spans)
        pairs(note, spans)
    commands(note, spans)
    openings(note, spans)
    logins(note, spans)
    if not prose:
        lone(note, spans)
        if depth < 3:
            coded(note, spans, depth)
        cards(note, spans)
    if spans[whole:]:
        repeated(text, spans, whole)
    return merged(text, spans) if spans else spans


def repeated(text, spans, skip):
    """Every other place where the text repeats one of these secrets."""
    for value in {text[first:last] for first, last in spans[skip:] if last - first >= 7}:
        if (mixed(value) or signed(value)) and text.count(value) > 1:
            at = text.find(value)
            while at >= 0:
                spans.append((at, at + len(value)))
                at = text.find(value, at + len(value))


def merged(text, spans):
    """The spans in order, those that overlap as one, and each within one line."""
    out = []
    for first, last in sorted(set(spans)):
        if first == last and not (out and first < out[-1][1]):  # a blank line in a key block
            out.append([first, last])
        while first < last:
            stop = text.find("\n", first, last)
            stop = last if stop < 0 else stop
            if stop > first:
                if out and first < out[-1][1]:
                    out[-1][1] = max(out[-1][1], stop)
                else:
                    out.append([first, stop])
            first = stop + 1
            while first < last and text[first] in " \t>":
                first += 1
    return [tuple(span) for span in out]


def hidden(text):
    """The text with its secrets replaced, and how many replacements each line got."""
    return replaced(text, secrets(text))


def replaced(text, spans):
    if not spans:
        return text, None
    counts = [0] * (text.count("\n") + 1)
    output, line, end = [], 0, 0
    for first, last in spans:
        line += text.count("\n", end, first)
        counts[line] += 1
        output += [text[end:first], REDACTED]
        end = last
    return "".join([*output, text[end:]]), counts


def redact_lines(lines):
    """Return (lines, counts): each line with secrets replaced, and how many replacements each line got.

    Each line of a private key block counts as one replacement, and so does each part of a token broken over lines.
    """
    lines = list(lines)
    clean, counts = hidden("\n".join(lines))
    return (lines, [0] * len(lines)) if counts is None else (clean.split("\n"), counts)


UNCHANGED = set()  # texts in which nothing was found lately: an answer passes here when it is read and again when it is printed


def remember(text):
    if len(UNCHANGED) > 500:
        UNCHANGED.clear()
    UNCHANGED.add(text)


def indexed(text):
    """A passage or a heading from the index. It went through all rules when the note was indexed, and an index with other rules is not read,
    so only keys of a known shape are looked for again, here and when the answer is printed."""
    text = redact_shapes(text)
    remember(text)
    return text


def redact_text(text):
    """Return the text with secrets replaced and the number of replacements.

    A final newline ends the last line, as it does for the indexer, instead of adding an empty one.
    """
    if text in UNCHANGED:
        return text, 0
    body = text.removesuffix("\n")
    clean, counts = hidden(body)
    if counts is None:
        remember(text)
        return text, 0
    return clean + text[len(body):], sum(counts)


def redact_shapes(text):
    """The text with only its key blocks and tokens replaced, so that the sentences around everything else can still be judged; see confide.py."""
    return replaced(text, secrets(text, look=shapes_in))[0]


def shapes_in(text, depth):
    lines, spans = Lines(text), []
    if "PRIVATE" in text or "SECRET" in text or "Private-Lines" in text:
        spans = [lines.span(index) for first, last in blocks(text.split("\n")) for index in range(first, last + 1)]
    tokens(text, spans)
    return merged(text, spans)


def redact_path(path):
    """The path as results show it. A key in it is replaced, with six digits of the path's hash, so that two such
    files keep different cites and store.stored_path() finds the file again."""
    if plain(path):
        return path  # indexing asks for each of them
    size = len(path) - next((len(end) for end in (".md", ".markdown") if path.lower().endswith(end)), 0)
    masked, count = redact_text(path[:size])  # with its ending a password would pass for the name of a file
    if not count:
        return path
    from hashlib import sha256  # imported here so searches without such a path start faster

    return masked.replace(REDACTED, f"{REDACTED[:-1]}-{sha256(path.encode()).hexdigest()[:6]}]") + path[size:]


def redact_all(payload):
    """The payload with every text in it redacted: the last step before anything is printed."""
    if isinstance(payload, str):
        return redact_text(payload)[0]
    if isinstance(payload, dict):
        return {key: redact_all(value) for key, value in payload.items()}
    return [redact_all(value) for value in payload] if isinstance(payload, (list, tuple)) else payload


def key_shaped(text, depth=0):
    """Whether text holds anything redact_text would replace."""
    return bool(secrets(text, depth))
