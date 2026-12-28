"""Texts that a rule of redact_rules.txt must find something in, made from the rule itself: every branch of its pattern gets its turn. So a test
needs no list of its own, and a new rule is tried as soon as it is written."""

import re
from re import _constants as code
from re import _parser as parser

from brain_cli import redact

LETTERS = "etaoinshrdlucmfwypvbgkjqxzETAOINSHRDLUCMFWYPVBGKJQXZ2345678901" + "-_ .,:;!?/()*#+=@'\"|<>[]{}$%&~`^\\\t\n–é"
CLASSES = {code.CATEGORY_DIGIT: str.isdigit, code.CATEGORY_SPACE: str.isspace, code.CATEGORY_WORD: lambda letter: letter.isalnum() or letter == "_"}


def fits(letter, items):
    out, wanted = False, True
    for kind, value in items:
        if kind is code.NEGATE:
            wanted = False
        elif kind is code.LITERAL:
            out = out or ord(letter) == value
        elif kind is code.RANGE:
            out = out or value[0] <= ord(letter) <= value[1]
        elif kind is code.CATEGORY:
            out = out or CLASSES[value](letter)
        else:
            raise NotImplementedError(kind)
    return out is wanted


def letter_of(rng, items):
    """One letter of a class: a named one, or one of LETTERS."""
    some = [letter for letter in LETTERS if fits(letter, items)]
    named = [chr(value) for kind, value in items if kind is code.LITERAL and items[0][0] is not code.NEGATE]
    return rng.choice(named if named and (not some or rng.random() < 0.3) else some)


def write(tree, rng, longer):
    """A text that the pattern probably matches. Word edges are not looked at, so whoever asks has to try it."""
    out = []
    for kind, value in tree:
        if kind is code.LITERAL:
            out.append(chr(value))
        elif kind is code.NOT_LITERAL:
            out.append(rng.choice([letter for letter in LETTERS if ord(letter) != value]))
        elif kind is code.ANY:
            out.append(rng.choice("ae1 "))
        elif kind is code.IN:
            out.append(letter_of(rng, value))
        elif kind is code.BRANCH:
            out.append(write(rng.choice(value[1]), rng, longer))
        elif kind is code.SUBPATTERN:
            out.append(write(value[3], rng, longer))
        elif kind in (code.MAX_REPEAT, code.MIN_REPEAT):
            least, most, inner = value
            out += [write(inner, rng, longer) for _ in range(rng.randint(least, min(most, least + longer)))]
        elif kind is not code.AT:
            raise NotImplementedError(kind)
    return "".join(out)


def texts_of(source, rng, values=None):
    """Endless texts for a pattern. values: a part of the pattern, and what to put there instead, such as a made-up password for VALUE."""
    kept, trees = {}, {}
    while True:
        written = source
        if values:
            kept = {f"{number}": values[1](rng) for number in range(written.count(values[0]))}
            for mark in kept:
                written = written.replace(values[0], mark, 1)
        tree = trees[written] = trees.get(written) or parser.parse(written)
        text = write(tree, rng, rng.choice((0, 1, 1, 3)))
        for mark, value in kept.items():
            text = text.replace(mark, value)
        yield text

DONE, GAP = "", ""  # a text that holds one of the words, and a part that can be anything


def small(letter):
    """A letter as lowered() writes it."""
    return redact.lowered(chr(letter))


def forms(tree, words):
    """What the texts of a pattern look like: each way through it, with a gap for what is not a certain letter. A way that has come past one of
    the words is not followed any further."""
    out = {""}
    for kind, value in tree:
        if kind is code.LITERAL:
            more = {small(value)}
        elif kind is code.IN and value[0][0] is not code.NEGATE and all(any(word in small(letter) for word in words) for some, letters in value
                                                                         for letter in ([letters] if some is code.LITERAL else range(letters[0], letters[1] + 1) if some is code.RANGE else [0])):
            more = {DONE}
        elif kind is code.IN and fits(" ", value) and len(value) > 1:
            more = {GAP}
        elif kind is code.IN and value[0][0] is not code.NEGATE and all(some is code.LITERAL for some, _ in value) and len(value) < 5:
            more = {small(letter) for _, letter in value}
        elif kind is code.BRANCH:
            more = set().union(*(forms(branch, words) for branch in value[1]))
        elif kind is code.SUBPATTERN:
            more = forms(value[3], words)
        elif kind in (code.MAX_REPEAT, code.MIN_REPEAT):
            least, most, inner = value
            once = forms(inner, words)
            more = {GAP + form + GAP for form in once} if least else {"", *once} if most == 1 else {GAP}
        elif kind is code.AT:
            continue
        else:
            more = {GAP}
        out = {DONE if DONE in one + other or any(word in one + other for word in words) else one + other for one in out for other in more}
        out = {re.sub(f"{GAP}+", GAP, form) for form in out}
        if len(out) > 20_000:
            raise ValueError("too many ways")
    return out


def without(source, words):
    """The ways through a pattern on which none of the words stands: a rule that asks for these words first would miss them."""
    return sorted(form.replace(GAP, "~") for form in forms(parser.parse(source), words) if form != DONE)


def cues(tree):
    """Every word that a pattern names, in small letters."""
    out, word = set(), ""
    for kind, value in [*tree, (code.AT, None)]:
        if kind is code.LITERAL and (chr(value).isalpha()):
            word += small(value)
            continue
        out, word = out | {word}, ""
        if kind is code.BRANCH:
            out = out.union(*(cues(branch) for branch in value[1]))
        elif kind is code.SUBPATTERN:
            out |= cues(value[3])
        elif kind in (code.MAX_REPEAT, code.MIN_REPEAT):
            out |= cues(value[2])
    return out - {""}


def words_of_the_rules():
    """Every word that stands in the rules file, whether in a list, a name or a pattern."""
    out = {part for words in redact.WORDS.values() for word in words for part in re.findall("[^\\W\\d_]+", word)} | {part for name in redact.NAMES for part in re.findall("[^\\W\\d_]+", name)}
    for pattern in [*redact.P.values(), *(pattern for *_, pattern in redact.COMMANDS)]:
        out |= cues(parser.parse(pattern.source))
    return sorted(out)


ENDS = [" ", " ", " ", " ", ", ", ". ", ": ", "\n", "! ", "? ", "  ", " * ", "\n# ", "\n\n"]
SIGNS = ["-", "_", " ", " ", "/", ".", " - ", ", "]


def number(rng):
    return rng.choice([str(rng.randrange(1000, 9999)), str(rng.randrange(100000, 999999)), str(rng.randrange(10, 99)), str(rng.randrange(100, 999)), str(rng.randrange(1990, 2030)), str(rng.randrange(1, 9))])


def text_of_words(rng, words, name=False):
    """A line or two of words of the rules and small numbers, or the name of a note, of the kind that the shortcuts look at."""
    parts = [number(rng) if rng.random() < 0.3 else rng.choice([str, str, str.title, str.upper])(rng.choice(words)) for _ in range(rng.randint(1, 9))]
    out = "".join(part + rng.choice(SIGNS if name else ENDS) for part in parts)
    return out.rstrip("-_ /.,") if name else out if rng.random() < 0.5 else out.rstrip()
