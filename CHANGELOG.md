# Changelog

## 0.3.0

Prepared December 28, 2026.

### Added

- `brain keep` puts chats into the notes folder by themselves, without the secrets that its rules recognize. Off until `brain keep --setup`. Python only.
- "Please don't store that" or "forget what I just said" in a chat leaves out the message right before it and the replies to that. Anything less clear removes nothing. `brain keep` prints when it saw a request that was not clear, but it does not notice every wording. Words that deny, quote or only mention such a wish remove nothing.
- `brain forget` is a command for a person. It lists every place that holds a name, a number or a phrase; `--yes` removes exactly that list or refuses. It first copies every file that changes to a folder outside the notes, and brain never deletes these copies. Numbers match only whole, and a search that found nothing leaves nothing behind that removes something later. Assistants get no tool for it. Python only.
- Where chats are kept, `recall` ranks a note a little above a chat and a later day a little above an earlier one, and says once which of two statements counts.

### The filter for secrets is new

- It was a list of cases and is now a set of rules by shape, by a name beside or above a value, by the command or address around it, and by what base64 or hex says. Both CLIs read the same rules file. Of 60 new everyday cases, written before looking at the rules, the filter of 0.2.1 missed 55 and the new one 2; in the last sets of new cases it missed 24 of 262 in English and 46 of 208 in German, French, Spanish and Dutch. [How this was tested](KEEP.md#the-filter-for-notes)
- PINs, door and alarm codes, card numbers and seed phrases are hidden in notes now, not only passwords and keys. `brain remember` writes `[redacted]` for them too.
- This has a price when many long chats are indexed for the first time: 32 MB of them took 13 to 15 seconds instead of 7 in Python and about 3.6 instead of 1.6 in Rust. Short notes and searches take about as long as before.
- Names of files that hold a secret stand masked in the index, wrongly typed arguments are not repeated, and an edit that takes a password out of a note takes it out of the index file as well.
- **The next `brain index` rebuilds the index once,** because it was written under weaker rules. Vectors from `brain embed` go with it. Going back to 0.2.1 rebuilds it again.

### Repaired, mostly on macOS

- The `._*` files that macOS writes beside notes on exFAT, FAT and some network drives are no notes, and the closed folders at the top of a drive are skipped.
- An accented name matches in both Unicode forms in cites and `[parse] exclude`, and on USB drives.
- An exclude pattern also matches a name in other capitals where the disk does not tell the two apart. Where the disk gives no answer, only a Mac ignores capitals.
- `remember` writes into an existing `Inbox` where the disk takes that for `inbox`.
- Notes below a folder that may be entered but not listed can be indexed on macOS too.

### Unchanged

- Whoever does not switch on `brain keep` gets the same tools, the same words to the agent and the same ranking as in 0.2.1.

## 0.2.1

Prepared December 27, 2026. Repairs for notes on a Mac, in the Python and the Rust version. No new commands, options or tools. The index does not have to be rebuilt; the next `brain index` puts it right.

- **USB drives.** On an exFAT or FAT drive macOS writes a hidden `._note.md` beside each `note.md`. Brain took these for notes, so each note counted twice and results could show unreadable text. Files whose names begin with `._` are now left out, on every system.
- **Notes at the top of a drive.** Brain warned that it could not read `.Trashes` and other folders that macOS keeps there, and could index what was in them. These five folders are now skipped at the top of the notes folder, on every system.
- **Accented names.** macOS can store "Zoë" in another spelling than a keyboard types, though both look the same. A cite such as `Zoë Müller.md:1` was then "not an indexed note", and on some USB drives such a note could not be opened at all. Both spellings now work.
- **Excluded folders with accents.** With `exclude = ["Privé/**"]` the folder "Privé" could be indexed all the same, because of the two spellings. It now stays out.
- **Excluded folders in other capitals.** `exclude = ["private/**"]` did not cover a folder "Private", although a Mac takes both for the same name. It now does wherever the disk makes no difference between them. On a disk that does, as is usual on Linux, nothing changes.
- **An existing `Inbox` folder.** `brain remember` stopped with "the note moved or is outside the notes folder" and left an empty file behind when the folder was called `Inbox` and the setting said `inbox`. The entry now goes into the folder that is there.
- **Folders above the notes that may be opened but not listed.** `brain index` stopped with "Permission denied" on a Mac. It now works, as it did on Linux.

Search, ranking and everything that agents are told are the same as in 0.2.0. Earlier versions have no entry here; see the git history.
