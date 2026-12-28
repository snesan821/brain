"""After the third review: a key behind a plain label, words about a wish that are none, a search that found nothing, and whole numbers."""

import json

import pytest

from brain_cli import confide, forget, keep
from brain_cli.settings import CHATS, BrainError, Settings


@pytest.fixture
def vault(tmp_path):
    (tmp_path / "notes").mkdir()
    return Settings(tmp_path / "notes", tmp_path / "i.db")


def page(vault):
    return "".join(path.read_text() for path in sorted((vault.corpus / CHATS).glob("*.md")))


HEX, JUMBLED = "9f86d081884c7d659a2feaa0c55ad015", "QzXvKjHwPmRtBn"


@pytest.mark.parametrize("text", [
    f"API key\n{HEX}", f"Stripe key\n\n{HEX}", f"- API key\n  {HEX}", "The token.\nabcd-1234-efgh-5678", "Which API key? sk-test-1234abcd", f"API key\n```\n{HEX}\n```",
    f"API key {JUMBLED}", f"API key – {JUMBLED}", f"{JUMBLED} is the API key", "Stripe key ABCDE-FGHIJ-KLMNO", "Token 8834719920456", "The key is 8834719920456.", "API key violetmeadowlane", "API key - violetmeadowlane",
    "API key\n8834719920456", f"API: {HEX}", f"The client secret {HEX}", f"licence number {HEX}", f"secret {HEX}"])
def test_a_key_behind_a_plain_label_reaches_neither_the_note_nor_the_index(vault, text):
    keep.keep(vault, json.dumps([["user", f"Tea is ready.\n{text}"], ["assistant", "Fine."]]), "a")
    data = page(vault) + vault.database.read_bytes().decode("utf-8", "replace")
    assert "Tea is ready." in data and not [key for key in (HEX, JUMBLED, "abcd-1234", "sk-test", "FGHIJ", "88347199", "violetmeadow") if key in data]


@pytest.mark.parametrize("line", ["API key management", "API key authentication\nIt is new.", "The key point:\nTea is ready.", "The run used 8834719920 tokens.", "API key\nRotate it in March.", "The token comes from getUserAccountName.",
                                  "The API key is in config2.yaml.", "Our API serves 12000000 people.", "The secret of the soup is thyme.", "API keys everywhere", "The license is Apache-2.0.", "Fixed in\n9f86d081884c7d659a2feaa0c55ad015"])
def test_talk_about_keys_and_a_plain_checksum_stay(line):
    assert confide.clean([("user", line)])[0] == [line]


FIRST = ["The robot is blue.", "> Nice robot."]


@pytest.mark.parametrize("words", [
    "Don't delete my last message", "Please do not delete my last message.", "I don't want you to delete my last message.", "Never erase what I just said.", "No need to forget what I said about the robot.", "Don't remove what I told you from your notes.",
    "Never mind, keep it.", "Don't store that. No, keep it.", "Forget what I just said. On second thought, keep it.", "Did you delete that?", "Did you delete what I just said?", "Why did you forget what I said about the robot?", "Will you delete what I said?",
    'What does "please don\'t store that" do?', "'Forget what I just said' is a song.", "“Delete my last message.”", "> Please don't store that.", "`forget what I just said`", "Ann said: forget what I just said.", "My boss wrote: please don't store that.",
    "She told me not to save it.", "If I say so, forget what I just said.", "You don't save it, do you?", "Why don't you save it?", "I never said don't store that.", "I didn't ask you not to save it.",
    "This is not confidential.", "It's no secret.", "That isn't a secret.", "You don't have to keep it between us.", "No need to keep that quiet.", "The robot must not store that.", "We should not save it.",
    "Delete the robot I told you about.", "Remove the robot I mentioned.", "Remove the robot from the notes."])
def test_words_that_deny_or_mention_a_wish_remove_nothing(vault, words):
    turns = [["assistant" if text.startswith("> Nice") else "user", text.removeprefix("> ") if text.startswith("> Nice") else text] for text in [*FIRST, words]] + [["assistant", "I see."], ["user", "Tea."]]
    done = keep.keep(vault, json.dumps(turns), "a", "2027-01-04")
    assert "The robot is blue." in page(vault) and "Nice robot." in page(vault) and "Tea." in page(vault) and "I see." in page(vault)
    assert done["kept"] == 5


@pytest.mark.parametrize("words", ["Set your secret in the shell first.", "The two tests won't share any state.", "I haven't saved that yet.", "I won't save that unless you say so.", 'You wrote "I won\'t save that".', "Shall I say I won't save that?"])
def test_an_assistant_that_only_speaks_of_it_takes_nothing_back(words):
    assert confide.clean([("user", "The robot is blue."), ("assistant", words)])[0] == ["The robot is blue.", words]


@pytest.mark.parametrize("words", ["Can you delete my last message?", "Could you please not store that?", "Don't store that, okay?", "No, sorry, forget what I just said.", "I want you to forget what I said about the robot.", 'Forget what I said about the "robot".', "Your secret is safe with me."])
def test_a_plain_wish_still_counts(words):
    who = "assistant" if words.startswith("Your") else "user"
    assert confide.clean([("user", "The robot is blue."), ("assistant", "Nice."), (who, words), ("user", "Tea.")])[0][:2] == [None, None]


def test_a_wish_that_the_next_message_calls_off_takes_nothing_back():
    turns = [("user", "The robot is blue."), ("assistant", "Nice."), ("user", "Don't store that."), ("assistant", "Okay."), ("user", "Never mind, keep it.")]
    assert confide.clean(turns)[0][0] == "The robot is blue."


@pytest.mark.parametrize("yes", [False, True])
@pytest.mark.parametrize("phrase", ["1234", "Beatrix", "0815 77", "12.34"])
def test_a_search_that_found_nothing_removes_nothing_later(vault, phrase, yes):
    keep.keep(vault, "user: Hi", "a")
    before = (vault.corpus / CHATS / keep.STATE).read_bytes()
    assert forget.forget(vault, [phrase], apply=yes)["places"] == 0
    assert (vault.corpus / CHATS / keep.STATE).read_bytes() == before
    keep.keep(vault, "user: It cost 12.34 euros. Beatrix has 1234 hens. Call 0815 77.", "b")
    assert "It cost 12.34 euros. Beatrix has 1234 hens. Call 0815 77." in page(vault)


def test_a_preview_that_found_nothing_can_only_refuse(vault):
    keep.keep(vault, "user: Hi", "a")
    forget.forget(vault, ["Beatrix"])
    keep.keep(vault, "user: Beatrix has hens.", "b")
    with pytest.raises(BrainError, match="look again"):
        forget.forget(vault, ["Beatrix"], apply=True)
    assert "Beatrix has hens." in page(vault)


def test_only_the_words_that_were_found_are_remembered(vault):
    keep.keep(vault, "user: Beatrix has hens.\nuser: Hi", "a")
    forget.forget(vault, ["Beatrix", "Marlow"], apply=True)
    keep.keep(vault, "user: Marlow came. Beatrix left.", "b")
    assert "Marlow came." in page(vault) and "Beatrix" not in page(vault)


OTHER_NUMBERS = {"1234": ["12.34 euros", "1234.50 euros", "99.1234", "at 12:34", "1,234 people", "555-1234", "12/34", "call 12 34 56 78", "1234/5"],
                 "1224": ["on 12-24"], "2027": ["on 2027-01-04", "on 04.01.2027", "on 2027/01/04", "20.27"], "0104": ["on 2027-01-04"], "234": ["1,234 people"], "123456": ["1234.56 euros", "1,234.56 euros", "123456.78", "1.234,56 euros"],
                 "141592": ["3.141592"], "12.34": ["1234", "12 34", "12:34", "112.34", "12.345"], "1234.56": ["123456"], "12:34": ["1234", "12.34", "12 34"], "Room 12": ["Room 12.5"]}
SAME_NUMBER = {"1234": ["is 1234.", "(1234)", "12-34", "12 34", "1234, 5678", "4711,1234,4712", "4711, 1234"], "08157712": ["0815.77.12", "+49-0815-7712", "0815/7712"], "123456": ["123,456"], "1234567": ["1,234,567", "1 234 567"], "12.34": ["12.34"], "12:34": ["at 12:34."]}


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("cases, goes", [(OTHER_NUMBERS, False), (SAME_NUMBER, True)])
def test_numbers_match_whole_now_and_in_a_later_chat(tmp_path, cases, goes, later):
    wrong = []
    for number, (phrase, text) in enumerate((phrase, text) for phrase, texts in cases.items() for text in texts):
        (tmp_path / str(number) / "n").mkdir(parents=True)
        vault = Settings(tmp_path / str(number) / "n", tmp_path / str(number) / "i.db")
        keep.keep(vault, json.dumps([["user", phrase if later else f"Tea {text} yes."], ["user", "Hi"]]), "a")
        forget.forget(vault, [phrase], apply=True)
        if later:
            keep.keep(vault, json.dumps([["user", f"Tea {text} yes."]]), "b")
        if (f"{text} yes" in page(vault)) is goes:
            wrong.append((phrase, text))
    assert wrong == []
