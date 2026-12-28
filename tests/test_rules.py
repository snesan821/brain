"""The rules file against the filter: that every rule is asked where it could find something. The texts are made from the rules themselves, see
rule_texts.py, so a new rule is tried without a word here."""

import random
import sqlite3
import time
from contextlib import closing
from itertools import islice

import made_up
import pytest
import rule_texts

from brain_cli import commands, redact, store
from brain_cli.settings import Settings

VALUE = redact.P["VALUE"].source


@pytest.mark.parametrize("number", range(len(redact.COMMANDS)), ids=lambda number: f"{number}-{redact.COMMANDS[number][3][0]}")
def test_no_rule_asks_for_too_few_words(number):
    """A rule is only tried on a text that holds one of its words. Each way through its pattern has to pass one of them."""
    _, _, _, words, pattern = redact.COMMANDS[number]
    assert rule_texts.without(pattern.source.replace(VALUE, "[a-z]+"), words) == []


@pytest.mark.parametrize("name, words", [
    ("LOGIN", redact.WORDS["LOGIN_NEAR"]), ("USER_LINE", redact.WORDS["USER_NEAR"]), ("CALL", redact.WORDS["CALL_NEAR"]), ("UNLOCKS", redact.WORDS["OPENERS"]), ("PRESS", redact.WORDS["PRESSERS"]),
    ("CODE_WORD", redact.NAMES), ("SET_OFF", redact.NAMES), ("ADDRESS", ["://"]), ("ADDRESS_TOKEN", ["://"]), ("SIGNED", ["="]), ("HOOK", ["hook", "/deploy/"]), ("BARE_ADDRESS", ["@"]), ("MAIL_PAIR", ["@"]),
    ("SLASH_PAIR", [" / "]), ("SHORT_NOUN", redact.WORDS["SHORT_STEMS"]), ("PGPASS", [":"]), ("USER_P", ["p:", "p="])])
def test_nor_does_any_other_step(name, words):
    assert rule_texts.without(redact.P[name].source, words) == []


def test_every_lock_is_looked_for():
    for form in rule_texts.without(redact.P["LOCK_NOUN"].source, redact.WORDS["NOUN_STEMS"]):
        assert redact.P["SHORT_NOUN"].search(form.replace("~", " ")), form


def test_every_token_holds_its_beginning():
    for beginning, _, pattern in redact.TOKENS:
        assert rule_texts.without(pattern.source, [beginning.lower()]) == [], beginning


def test_a_proof_that_cannot_fail_would_be_none():
    assert rule_texts.without("(?i:kiln|oven)[ ][0-9]+", ["kiln"]) == ["oven ~"] and rule_texts.without("(?:kiln)?[0-9]", ["kiln"]) == ["~"] and rule_texts.without("k[iu]ln", ["kiln"]) == ["kuln"]


def found_by(command, count, rng):
    """Texts in which a rule by itself finds a secret, with that secret; more of them until each of the rule's words was in one."""
    _, _, lines, words, pattern = command
    out, unseen = [], set(words)
    for text in islice(rule_texts.texts_of(pattern.source, rng, (VALUE, made_up.human)), 4000):
        text = redact.view_of(text)[0]  # a backslash before a sign is not read
        for found in pattern.finditer(text):
            span = redact.taken(command, found)
            value = text[span[0]:span[1]] if span else ""
            if not value or lines == "%" and not any(redact.mixed(word) and len(word) > 5 for word in text[text.rfind("\n", 0, span[0]) + 1:].split("\n")[0].split()):
                continue  # such a rule is only for lines with a word that mixes letters and digits
            here = {word for word in words if word in redact.lowered(text)}
            if len(out) < count or here & unseen:
                out.append((text, value))
                unseen -= here
        if len(out) >= count and not unseen:
            break
    return out, unseen


MADE = [found_by(command, 12, random.Random(number)) for number, command in enumerate(redact.COMMANDS)]


def test_every_rule_and_every_word_of_it_has_a_text():
    assert [redact.COMMANDS[number][4].source[:80] for number, (texts, _) in enumerate(MADE) if len(texts) < 12] == []
    assert {word for _, unseen in MADE for word in unseen} <= {"reddit"}  # the address of a person there has "u/" in it anyway


def test_what_a_rule_finds_is_hidden():
    left = []
    for texts, _ in MADE:
        for text, value in texts:
            clean, counts = redact.redact_lines(text.split("\n"))
            if sum(counts) == 0 or text.count(value) == 1 and value in "\n".join(clean):
                left.append((text, value))
    assert left == []


def names_and_values():
    """Each name of a secret with a value of its kind."""
    rng = random.Random(3)
    for name, kind in sorted(redact.NAMES.items()):
        if kind == "P" or name in ("wifi", "wi-fi", "wlan", "hotspot"):
            yield f"{name}: ", made_up.MAKE["simple"](rng)
        elif kind == "K":
            yield f"{name}: ", made_up.MAKE["k32"](rng)
        elif kind == "S":
            yield f"{name}: ", made_up.MAKE["seed"](rng)
        elif kind == "N":
            special = {"ssn": "ssn", "social security number": "ssn", "social security no": "ssn", "cvv": "cvv", "cvc": "cvv", "cv2": "cvv", "locker": "turns"}
            before = {"code": "door ", "tan": "", "otp": ""}.get(name, "")
            yield f"{before}{name.upper() if name == 'tan' else name}{' ' if name in ('locker', 'alarm on', 'alarm off') else ': '}", made_up.MAKE[special.get(name, "pin6")](rng)
        elif name not in ("get into", "logging into", "log into"):
            yield f"{name}: ", made_up.MAKE["simple"](rng)


def test_every_name_hides_what_stands_behind_it():
    assert [name + value for name, value in names_and_values() if value in redact.redact_text(name + value)[0]] == []


def test_none_of_it_reaches_the_index_or_an_answer(tmp_path):
    """The whole way: a note for each text, the index, and a search for every word of the notes."""
    notes = tmp_path / "notes"
    notes.mkdir()
    texts = [some for made, _ in MADE for some in made[:4]] + [(name + value, value) for name, value in names_and_values()]
    values = []
    everything = "\n".join(text for text, _ in texts).lower()
    for number, (text, value) in enumerate(texts):
        (notes / f"{number:04}.md").write_text(f"# Marker\n\n{text}\n", encoding="utf-8")
        word = max(redact.re.findall("[A-Za-z0-9]+", value), key=len, default="").lower()
        if len(word) > 5 and not word.isalpha() and everything.count(word) == 1:
            values.append((text, word))
    settings = Settings(notes, tmp_path / "index.sqlite3")
    store.index(settings)
    with closing(sqlite3.connect(settings.database)) as db:
        db.execute("CREATE VIRTUAL TABLE temp.words USING fts5vocab(main, 'search_text', 'row')")
        held = "\n".join([*(str(row) for row in db.execute("SELECT heading, text FROM chunks")), *(term for term, in db.execute("SELECT term FROM temp.words"))]).lower()
    shown = str([commands.find(settings, "marker", 5000), commands.find(settings, " ".join(word for _, word in values[:40]), 1000)["hits"]]).lower()
    assert len(values) > 300 and "marker" in held and shown.count("[redacted") > 300
    seen = set(redact.re.findall("[a-z0-9]+", redact.re.sub("[0-9]+[.][0-9]+", "", held + shown)))  # without the scores
    assert [text for text, word in values if word in seen] == []


def test_the_shortcuts_skip_nothing_that_the_rules_find():
    """Words of the rules file, numbers and ordinary signs, as one text or as the name of a note: the shortcut and all rules give the same."""
    words, rng, some = rule_texts.words_of_the_rules(), random.Random(6), [0, 0, 0]
    assert len(words) > 1500
    for number in range(40_000):
        name = number % 4 == 0
        text = rule_texts.text_of_words(rng, words, name)
        if name:
            if redact.plain(text + ".md"):
                some[0] += 1
                assert redact.found_in(text, 0) == [], text
        elif redact.prose(text):
            spans = redact.found_in(text, 0)
            some[1 + bool(spans)] += 1
            assert redact.secrets(text) == spans, text
    assert min(some) > 100, some


@pytest.mark.parametrize("text", ["kiln! entsperren 1204", "entsperren 1204", "The gate asks 4821", "keypad says 48213 and then", "padlock 18  42  09", "It wants 4821", "turned 30\nmenu then 4821"])
def test_plain_words_that_were_skipped(text):
    assert "[redacted]" in redact.redact_text(text)[0] and ("\n" in text or redact.redact_path(text + ".md") != text + ".md")


def test_a_token_over_three_lines_is_no_prose():
    text = "EAA\nAbcdefghijklmn\nBcdefghijklmno\nCdefghijklmnop\nDefghijklmnopq\nEfghijklmnopqr"
    assert redact.redact_text(text)[0] != text


def test_a_word_cut_by_the_window_is_no_lock():
    text = "a " * 74 + "headlocksmithdoor" + " b" * 78 + " opens 4821 today"
    assert redact.secrets(text) == redact.found_in(text, 0)


@pytest.mark.parametrize("text", ["CONTRASEÑA: harbour", "ПАРОЛЬ: harbour", "TÜR 4821", "Дверь 4821", "HASŁO: harbour", "PİN: 4821", "paſſword: harbour"])
def test_capitals_with_accents_count_as_their_small_letters(text):
    assert "[redacted]" in redact.redact_text(text)[0]


@pytest.mark.parametrize("text", ["Prices\ngate 1204\nlock 4410", "| lock | price |\n|--|--|\n| padlock | 1310 |", "Rad kostet 2300, Schloss 1100", "The seller wants 4500.", "Una puerta nueva cuesta 2450", "The code review took 1204"])
def test_prices_near_a_lock_stay(text):
    assert redact.redact_text(text) == (text, 0)


@pytest.mark.parametrize("name", ["db harbour-79", "typed harbour-79 and left", "KILNA-12345-FGHIJ-67890", "xo" "xb-kiln-notes-are-here", "root harbour-lantern-79", "vpn harbour-79", "entsperren 1204", "2026/keypad says 4821"])
def test_the_name_of_a_note_is_no_way_around_the_rules(name):
    assert redact.found_in(name, 0) and redact.redact_path(name + ".md") != name + ".md"


def test_names_made_from_the_rules():
    """What a rule finds in a text it also finds in the name of a note, with other signs between the words too."""
    rng = random.Random(8)
    for texts, _ in MADE:
        for text, _ in texts:
            for sign in (" ", "-", rng.choice("_/.")):
                name = sign.join(redact.re.findall("[A-Za-z]+|[0-9]+", text))
                assert not redact.plain(name + ".md") or redact.found_in(name, 0) == [], name


@pytest.mark.parametrize("sign", [" ", "\t", "\u00a0"])
@pytest.mark.parametrize("name", ["password", "api_key", "secret", "key", "name: password"])
def test_a_long_run_of_spaces_costs_little(name, sign):
    """2000 spaces behind "password" took 22 seconds, 4000 would have taken three minutes."""
    start = time.process_time()
    redact.found_in(f"{name}{sign * 4000}x", 0)
    assert time.process_time() - start < 3


PHRASES = [
    'Master password: "Purple otters never sleep"', "password: 'kelp Forest 19'", 'The master password for the vault is "My Aunt Eats Plums"', "keepass master password “green ladder in the rain”",
    'password = "blue moon over kentucky"', '  password: "I like 3 eggs"', 'RESTIC_PASSWORD="Copper kettle sings loud"', "1Password master password: `Tiny Green Submarine Parade`", 'disk password: "old dog, new tricks"',
    '"password": "Lemon Tree Very Pretty"', 'master pw "Four red boats sank"', 'pwd = "silver Fork under bridge"', 'contraseña: "el perro come pan"', "luks password is \"paper Boats don't sink\"", 'password: "two boats"']


@pytest.mark.parametrize("text", PHRASES)
def test_a_phrase_in_quotes_is_a_password(text):
    value = max(redact.re.findall("[\"'`“]([^\"`“”]+)[\"'`”]", text), key=len)
    assert " " in value and redact.redact_text(text) == (text.replace(value, redact.REDACTED), 1)


@pytest.mark.parametrize("text", [
    '"password": "Enter your password"', 'password: "must be at least 8 characters"', 'password: "not set"', 'password: "Forgot your password?"', 'password: "ask Dana for it"', 'password: "same as on the laptop"',
    'password: "changed last week"', '"password": "Passwort vergessen?"', 'password: "This field is required"', '"password": "Passwords do not match"', 'password: "expires in 30 days"', 'password: "will be sent by mail"',
    'The heading "Password reset by mail" is too long', 'The password "field label" is cut off', 'pass: "All tests green today"', 'password: "{{ user.name }} and more"'])
def test_a_remark_in_quotes_is_none(text):
    assert redact.redact_text(text) == (text, 0)


@pytest.mark.parametrize("text, codes", [
    ("GitHub backup codes: 8f3k2 9dm1x, q7w2e 4rt8y", ["8f3k2 9dm1x", "q7w2e 4rt8y"]), ("Recovery codes: ab12 cd34 / ef56 gh78", ["ab12 cd34", "ef56 gh78"]), ("two backup codes left: 6630 1187, 2259 4406", ["6630 1187", "2259 4406"]),
    ("- backup codes: `48219 93011`, `77120 04533`", ["48219 93011", "77120 04533"]), ("Recovery codes\n\nk3j4h 8s7d6\nm9n8b 2v3c4\n", ["k3j4h 8s7d6", "m9n8b 2v3c4"]), ("Steam backup code: R7K2 9QX", ["R7K2 9QX"]),
    ("Backup codes (Google): 3391 2208 / 7745 6012", ["3391 2208", "7745 6012"]), ("authenticator recovery codes: 2b9f 44c1 e07a", ["2b9f 44c1 e07a"])])
def test_backup_codes_that_a_space_splits(text, codes):
    clean = redact.redact_text(text)[0]
    assert not any(part in clean for code in codes for part in code.split())


@pytest.mark.parametrize("text", [
    "backup codes: 10 left of 16", "recovery codes: 16 characters, 4 groups of 4", "backup codes expire after 90 days or 10 uses", "one-time codes: valid 30 seconds, 6 digits", "backup codes: generated 2026-04-12, 8 of 10 left",
    "The recovery codes table has 1204 rows and 12 columns", "Backup codes were renewed in May 2024 and June 2026"])
def test_numbers_beside_backup_codes_stay(text):
    assert redact.redact_text(text) == (text, 0)
