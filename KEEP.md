# Keeping chats, forgetting and hiding secrets: what was tested

December 26 to 28, 2026. How to use it: [AGENTS.md](AGENTS.md#keeping-chats).

## Secrets

`src/brain_cli/confide.py` decides by rules what is left out. The made-up chats that it was tested on are in `tests/data`, the first five sets in the order in which they were written, all by the author of the rules. After each set the rules were repaired, so all five pass now, and only the first result of a set says how the rules do on words that they have not seen.

| Set | Written | Secrets kept at first sight | Harmless facts lost at first sight |
| --- | --- | ---: | ---: |
| a | before the rules, used while writing them | 0 of 15 | 1 of 20 |
| b | before the rules | 0 of 21 | 1 of 18 |
| c | to break the rules, with unusual wordings | **10 of 25** | 2 of 14 |
| d | the same, after the repairs for c | **9 of 27** | 4 of 11 |
| e | in the plain way that people mention such things | 1 of 18 | 0 of 12 |

So: a code, a password or a confidence in ordinary words is nearly always left out, and in unusual words about one in three was not. In 5,882 messages of the public LoCoMo conversations, which are chats about daily life, the rules left out nothing after four false alarms were repaired; that says how seldom they take away ordinary talk, not how they do on technical chats.

What they cannot see: other languages, a secret that only the context gives away, a sensitive thing (health, money) that nobody called confidential, pictures.

### Twelve new people, before and after the last repairs

A run on 40 invented people showed two faults: an ordinary phone number was deleted, and "don't store them" was not understood. For the repair, twelve other people were invented and frozen before any rule changed: a chandler with Scots words, a wedding planner in Pune, a trader in Lagos, a student, a vet, a retired teacher, a trucker, a bed-and-breakfast owner, a mother in Singapore, a developer, a nurse from Leipzig and a hairdresser with Jamaican words. 845 messages, 489 of them by the people. Both versions kept the same chats once. The last column is version 0.3.0 as released, after more repairs.

| | Before | After | 0.3.0 |
| --- | ---: | ---: | ---: |
| Secrets still in the files, of 47 | 17 | 13 | **13** |
| Ordinary numbers, dates, prices and names lost, of 129 | 2 | 1 | **1** |
| Things taken back in the chat and still there, of 22 | 5 | 5 | **12** |

The last line got worse on purpose. The builds before removed every earlier message with the name from "forget what I said about X", and they also removed messages that had nothing to do with it. 0.3.0 removes only the message right before the request and the replies to it. For anything else it says that it was not clear and leaves it to `brain forget`.

What stayed was mostly told in dialect ("quiet quiet ah", "the children dem nuh know"), without a word that names it ("the safe takes 7 left, 21 right"), or in the message before the wish. The same author wrote the people and the rules, so somebody else's words may do worse. The sentences that the rules were repaired with are `tests/data/confide_f.txt`; at first sight the second lot of them still went wrong in 13 of 46 and the third in 6 of 35.

A clearer text for the assistant was tried as well, because it sometimes asked again for what Brain had just shown it. With a small local model (Llama 3.2, 3B) 10 of 36 forms were right with it and 11 without, and the model called the tool 171 times instead of 103. That is no proof of a gain, so the text is as it was.

### After two reviews on December 27

Two strict reviews found 39 and 44 failing cases: labelled secrets that reached the files ("PIN:1234", "My API key is …", a password on the next line), and requests to forget that removed the wrong thing. After the first, the forget part was repaired; after the second, it was made smaller. Gone are the forget tool for assistants, forgetting by cite, the deletion of copies, new names for files, and taking back by name further up in a chat. The checks for what is left are in `tests/test_release_safety.py`, `tests/test_round_two.py`, `tests/test_forget_hostile.py` and `tests/test_keep_hostile.py`.

On 24 new sentences with a labelled secret, 5 were kept at first sight, against 9 by the version before; 1 of 12 harmless ones was lost by both. After repairs made with these sentences in view, 0.3.0 keeps 2 and loses none, which says nothing about other sentences. The author of the rules wrote these too. The 160 forms in the README were not run again.

### After a third review on December 27

It found three faults: a key behind a plain label ("API key", and the key without a colon or on the next line) was kept; "Don't delete my last message" deleted the last message; and after `brain forget 1234 --yes` had found nothing, a chat that was kept later lost a sentence with 12.34. The checks are in `tests/test_round_three.py`.

The twelve people were replayed before and after these repairs: 13 of 47 secrets, 1 of 129 ordinary facts and 12 of 22 taken-back things, the same three numbers. The 24 sentences and 12 harmless ones above also gave the same: 2 kept, none lost. In the 5,882 LoCoMo messages nothing is left out.

Forty new wordings were written after the repairs and run once, by the author of the repairs. Of 18 sentences that deny or only mention a wish, the version before removed something for 8, this one for none. Of 8 real wishes, 3 were not understood, by both; nothing is removed then. Of 14 labelled keys, 1 was kept, before 4.

### After the fourth review and the new filter, December 28

A fourth review put the release on hold because keys still got through, and proposed a repair of the chat rules, which is in. Chats now also pass the new filter for notes, after their own rules. Of the twelve people 11 of 47 secrets are kept (before 13), 1 of 129 ordinary facts is lost and 12 of 22 taken-back things are still there, both as before. Of the 24 sentences with a labelled secret 1 is kept (before 2), and none of the 12 harmless ones is lost. Of the 5,882 LoCoMo messages, taken one by one, 2 are left out, before 5; the sentence above that nothing is left out was wrong.

What still stays: a key behind a company name alone ("Stripe: ..."), a short key without a colon, a key that is an ordinary word unless it stands behind a colon or right behind "API key" and the like, and a key that begins with a few letters and a dot or slash, such as `pk.eyJ1...`, on the line after its label. "Is that confidential?" takes nothing back, but as a sentence about a confidence it is itself left out, with its reply.

## The filter for notes

December 28, 2026. This is `src/brain_cli/redact.py` with its rules file, which hides passwords, keys and codes in every note before it is indexed, and in everything that is printed. What it hides and what it cannot is in [AGENTS.md](AGENTS.md#commands-and-flags).

All cases are made up; `tests/made_up.py` invents the values. The sets are in `tests/data`. Each set after the first was written before looking at the rules again, then scored once, and only then were the rules repaired, so the table shows how the rules did on words that they had not seen. Today all sets pass, which says nothing about other words. One author wrote the rules and the sets; somebody else's words may do worse.

| Sets, in the order in which they were written | Secrets that got through at first sight | Harmless texts that were touched at first sight |
| --- | ---: | ---: |
| a, with the filter of 0.2.1 | 252 of 456 | 5 of 454 |
| b, c, d | 138 of 528 | 17 of 727 |
| e to o, 11 sets of notes and settings | 66 of 746 | 3 of 547 |
| p to z, 1 and 2: people's own words, chats, door codes, passwords as people choose them | 121 of 606 | 1 of 406 |
| 3 to 9, aa to af | 90 of 564 | 4 of 411 |
| ag to as | 82 of 465 | 4 of 402 |
| at to az, ba to bf | 52 of 417 | 1 of 423 |
| bg to bs | 34 of 386 | 5 of 417 |
| bt to bz, ca to cf | 40 of 379 | 1 of 388 |
| exam: everyday notes, scored after all of these repairs | 2 of 60 | 0 of 60 |
| cg to cl: more everyday notes, repaired after each set | 24 of 180 | 2 of 180 |
| cm to cs | 17 of 210 | 0 of 210 |
| ct to cx: everyday notes, 40 each in English, German, French, Spanish and Dutch | 52 of 200 (English 2 of 40) | 11 of 200 |
| cy, after repairs: the same five languages | 23 of 100 | 2 of 100 |
| cz, after repairs | 24 of 100 | 3 of 100 |
| db, after repairs | 6 of 60 | 1 of 60 |

From set p on the cases are meant to be hard, so the numbers go up there. On the cases of sets p to cf the filter of 0.2.1 lets 2,425 of 2,772 through. In the exam it let 55 of 60 through.

The sets ct to db were first scored as written and then repaired by class. In cy, cz and db together 46 of 208 cases that are not in English got through, and 7 of 52 English ones. Set da holds 18 older cases that no rule decided before.

Two sets in a row without a fault, which was the aim, happened once: cb and cc, with everyday notes. The sets after them found faults again. Of all cases in English, hard or everyday, between one in ten and one in twelve gets through at the end.

About 70 cases that no rule here can decide were taken out of the sets afterwards; they are counted above. Examples: `Bandcamp harbour79` without a word such as password, `Bike room 4821`, `back: 4821` under the heading "Keys and codes". A door code that reads like a year (1987) or a time (1015) is often left as it is. With other made-up values in the same sentences fewer than one in a hundred gets through.

- **Other surroundings.** Every case was also put into 24 surroundings, such as a quote, a list, a JSON string, Windows line ends or bold type, with three different values: of 228,288 texts 1,412 let a piece of a secret through and 25 harmless ones were touched.
- **Public documents.** In 5,313 different documents of published packages (59 million characters) it replaced about 300 places. Most of these are passwords, keys and tokens in examples; about 30 are not.
- **Chats.** In 27,820 messages of the public LoCoMo and LongMemEval data (calibration parts) it replaced 4 places, in harmless text.
- **Both CLIs.** On more than 300,000 texts, whole cases, pieces of them cut into each other and texts made from the rules, the Python and the Rust filter gave the same answer every time.
- **Time.** Processor time of the first index, 0.2.1's filter and the new one: 10,000 short notes 1.6 and 1.5 seconds in Python, 0.33 and 0.36 in Rust; 2,623 long chats (32 MB) 6.7 and 13.2 seconds in Python, 1.5 and 3.6 in Rust. A search in these chats takes 0.08 seconds with either.
- **The shortcut.** Ordinary prose is not put through every rule. Until December 28 a list of word stems, written by hand, decided what counts as ordinary, and codes got through where a cue word had no stem: "entsperren 1204", "phone is 8543". Now both CLIs take these words from the rules file, and `tests/test_rules.py` reads every pattern to see that each way through it passes a word that the rule is looked for by. In 2,000,000 random texts from 50 seeds the shortcut skipped nothing that the rules find.
- **Rough handling.** Notes in Latin-1, UTF-16 and with broken bytes, a note of 22 MB, one line of 10 MB, three index runs at once and 24 runs killed at a random moment: no secret in the index, and no index was broken.

### After the last reading, December 28

The last reader, an AI model that had not written the rules, made up 60 notes with a secret and 60 without before running the filter: 11 secrets got through (0.2.1: 48) and no harmless note was touched. Two classes were then repaired in both CLIs: a phrase in quotes behind a password's name (`Password: "Purple otters never sleep"`) and backup codes that a space splits (`8f3k2 9dm1x`). Of 35 cases of these classes that the same reader had set aside, 30 got through before and 4 after; none of 30 harmless ones was touched. A phrase of three words without quotes still gets through (`password: rainy tuesday picnic`). Another repair is about time: 2,000 spaces behind the word "password" kept Python busy for 22 seconds, now for a few milliseconds. The first index of 32 MB of chats takes as long as before.

## The copies that `brain forget` makes

They are plain files in a folder that `brain forget` prints. The forgotten thing stands in them, and every program that runs under your account can read them: a search tool, a backup, an assistant with a shell. Brain never deletes them. Delete the folder when you are sure.

## Which passages an answer shows

Measured on the 233 answerable questions of the two LoCoMo conversations that this repository uses for calibration (30 and 41): how often `recall` with the question alone shows every message that the answer needs.

| Passages shown from | All needed messages shown | Characters in an answer |
| --- | ---: | ---: |
| 60% of the best score, as for notes | 80.3% | 6,500 |
| 50%, taken for chats | 82.8% | 8,164 |

The share was chosen on these questions, so the numbers are not a result on new ones.

## Who does not use it

The same index size (15,671,296 bytes for 10,000 notes), the same answers of `find`, `index`, `recent` and `recall`, and the same text of tools and instructions (4,194 characters, the same hash) as the release before it, measured on the build of December 26; for 0.3.0 as released only the text of the tools and instructions was compared again, and it is the same. Times on a busy machine lay within the noise: `find` 106 against 104 ms, an index run without changes 268 against 275 ms, `recall` 143 against 143 ms.
