# Changelog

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
