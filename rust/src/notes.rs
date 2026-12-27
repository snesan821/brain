//! Walk and read Markdown without resolving note paths through the process namespace.

use std::{
    ffi::{OsStr, OsString},
    fs::File,
    io::{self, Read},
    os::{fd::OwnedFd, unix::ffi::OsStrExt},
    path::{Component, Path, PathBuf},
};

use crate::{printable, redact::redact_text};
use anyhow::{Result, bail};
use rustix::{
    fs::{AtFlags, Dir, FileType, Mode, OFlags, Stat, fstat, open, openat, statat},
    io::Errno,
};

const DIRECTORY: OFlags = OFlags::RDONLY
    .union(OFlags::DIRECTORY)
    .union(OFlags::NOFOLLOW)
    .union(OFlags::CLOEXEC);

pub fn open_root(path: &Path) -> Result<OwnedFd> {
    // Resolve each component relative to the previous handle. Settings has
    // already resolved explicit corpus aliases and normalized this path.
    let mut ancestors = path.components().peekable();
    if ancestors.next() != Some(Component::RootDir) {
        bail!("corpus path must be absolute");
    }
    let mut dir = open("/", DIRECTORY, Mode::empty()).map_err(io::Error::from)?;
    while let Some(component) = ancestors.next() {
        let Component::Normal(name) = component else {
            bail!("corpus path must be normalized");
        };
        #[cfg(target_os = "linux")]
        let flags = if ancestors.peek().is_some() {
            DIRECTORY | OFlags::PATH
        } else {
            DIRECTORY
        };
        // O_SEARCH on macOS, like O_PATH on Linux, needs no right to list the folders above the notes.
        #[cfg(target_os = "macos")]
        let flags = if ancestors.peek().is_some() {
            DIRECTORY | OFlags::from_bits_retain(0x4000_0000)
        } else {
            DIRECTORY
        };
        #[cfg(not(any(target_os = "linux", target_os = "macos")))]
        let flags = DIRECTORY;
        dir = match openat(&dir, name, flags, Mode::empty()) {
            Ok(handle) => handle,
            Err(Errno::NOENT | Errno::NOTDIR | Errno::LOOP) => {
                bail!("corpus directory does not exist or changed during indexing");
            }
            Err(error) => return Err(io::Error::from(error).into()),
        };
    }
    Ok(dir)
}

pub fn warn(message: impl std::fmt::Display) {
    eprintln!("brain: warning: {}", redact_text(&message.to_string()));
}

/// Quote a path for a warning with control characters escaped.
fn quoted(path: &Path) -> String {
    format!("'{}'", printable::line(&path.to_string_lossy()))
}

fn file_type(attrs: &Stat) -> FileType {
    FileType::from_raw_mode(attrs.st_mode)
}

fn same_file(expected: &Stat, actual: &Stat) -> bool {
    expected.st_dev == actual.st_dev
        && expected.st_ino == actual.st_ino
        && file_type(expected) == file_type(actual)
}

fn entry_status(parent: &OwnedFd, name: &OsStr) -> rustix::io::Result<Stat> {
    statat(parent, name, AtFlags::SYMLINK_NOFOLLOW)
}

fn entries(folder: &OwnedFd) -> rustix::io::Result<Vec<OsString>> {
    let mut names = Vec::new();
    for entry in Dir::read_from(folder)? {
        let entry = entry?;
        let bytes = entry.file_name().to_bytes();
        if !matches!(bytes, b"." | b"..") {
            names.push(OsStr::from_bytes(bytes).to_owned());
        }
    }
    names.sort_unstable();
    Ok(names)
}

/// Whether a name that was just not found is still missing rather than replaced.
fn gone(parent: &OwnedFd, name: &OsStr) -> bool {
    matches!(entry_status(parent, name), Err(Errno::NOENT))
}

/// What a walk could not index, and folders whose existing index entries stay.
#[derive(Default)]
pub struct Skips {
    /// Notes with non-UTF-8 names and entries that could not be examined.
    pub notes: usize,
    /// Folders whose contents were not indexed.
    pub folders: usize,
    /// Corpus-relative folders that changed during the walk.
    kept: Vec<String>,
}

impl Skips {
    fn changed(&mut self, relative: &Path) {
        warn(format_args!(
            "skipping folder that changed during indexing: {}",
            quoted(relative)
        ));
        self.folders += 1;
        self.kept.extend(relative.to_str().map(str::to_owned));
    }

    fn unreadable(&mut self, relative: &Path, error: impl std::fmt::Display) {
        warn(format_args!(
            "skipping unreadable folder {}: {error}",
            quoted(relative)
        ));
        self.folders += 1;
    }

    /// Whether an indexed note lies under a folder that changed during the walk.
    pub fn keeps(&self, note: &str) -> bool {
        self.kept.iter().any(|folder| {
            note.strip_prefix(folder.as_str())
                .is_some_and(|rest| rest.starts_with('/'))
        })
    }
}

/// What macOS keeps at the top of a drive: the trash, the search index and the like, most of it
/// closed to the user.
const DRIVE_FOLDERS: [&str; 5] = [
    ".DocumentRevisions-V100",
    ".Spotlight-V100",
    ".TemporaryItems",
    ".Trashes",
    ".fseventsd",
];

type Visit<'a> = dyn FnMut(&OwnedFd, &str, &str, &Stat) -> Result<()> + 'a;

/// Visit the notes in one open folder and return its subfolders, both sorted by name.
fn list(
    folder: &OwnedFd,
    relative: &Path,
    skips: &mut Skips,
    visit: &mut Visit<'_>,
) -> Result<Vec<(OsString, Stat)>> {
    let names = match entries(folder) {
        Ok(names) => names,
        Err(error) => {
            skips.unreadable(relative, error);
            return Ok(Vec::new());
        }
    };
    let mut folders = Vec::new();
    for name in names {
        let attrs = match entry_status(folder, &name) {
            Ok(attrs) => attrs,
            Err(Errno::NOENT) => continue,
            Err(error) => {
                warn(format_args!(
                    "skipping unreadable entry {}: {error}",
                    quoted(&relative.join(&name))
                ));
                skips.notes += 1;
                continue;
            }
        };
        match file_type(&attrs) {
            FileType::Directory
                if name == ".git"
                    || relative.as_os_str().is_empty()
                        && DRIVE_FOLDERS.iter().any(|kept| name == *kept) => {}
            FileType::Directory => {
                if name.to_str().is_some() {
                    folders.push((name, attrs));
                } else {
                    warn(format_args!(
                        "skipping folder with a non-UTF-8 name: {name:?}"
                    ));
                    skips.folders += 1;
                }
            }
            // On a drive without extended attributes (exFAT, FAT, many network folders) macOS writes
            // those of note.md into ._note.md.
            FileType::RegularFile if name.as_bytes().starts_with(b"._") => {}
            FileType::RegularFile
                if Path::new(&name).extension().is_some_and(|ext| {
                    ext.eq_ignore_ascii_case("md") || ext.eq_ignore_ascii_case("markdown")
                }) =>
            {
                if let Some(name) = name.to_str() {
                    let path = relative.join(name);
                    visit(
                        folder,
                        name,
                        path.to_str().expect("UTF-8 note path"),
                        &attrs,
                    )?;
                } else {
                    warn(format_args!(
                        "skipping note with a non-UTF-8 name: {name:?}"
                    ));
                    skips.notes += 1;
                }
            }
            _ => {}
        }
    }
    Ok(folders)
}

/// Open a listed subfolder, or warn and return None if it vanished, changed, or is unreadable.
fn open_folder(
    parent: &OwnedFd,
    name: &OsStr,
    relative: &Path,
    attrs: &Stat,
    skips: &mut Skips,
) -> Option<OwnedFd> {
    let child = match openat(parent, name, DIRECTORY, Mode::empty()) {
        Ok(child) => child,
        Err(Errno::NOENT) if gone(parent, name) => {
            warn(format_args!(
                "folder vanished during indexing: {}",
                quoted(relative)
            ));
            return None;
        }
        Err(Errno::NOENT | Errno::NOTDIR | Errno::LOOP) => {
            skips.changed(relative);
            return None;
        }
        Err(error) => {
            skips.unreadable(relative, error);
            return None;
        }
    };
    match fstat(&child) {
        Ok(opened) if same_file(attrs, &opened) => Some(child),
        Ok(_) => {
            skips.changed(relative);
            None
        }
        Err(error) => {
            skips.unreadable(relative, error);
            None
        }
    }
}

/// Visit every note depth first in sorted order and return what the walk skipped.
///
/// The walk keeps its own stack instead of recursing, so deep trees cannot overflow the
/// thread stack. Each frame keeps its folder open for directory-relative opens.
pub fn walk(root: &OwnedFd, visit: &mut Visit<'_>) -> Result<Skips> {
    let mut skips = Skips::default();
    let folders = list(root, Path::new(""), &mut skips, visit)?;
    let mut stack = vec![(None, PathBuf::new(), folders.into_iter())];
    while let Some((handle, relative, remaining)) = stack.last_mut() {
        let Some((name, attrs)) = remaining.next() else {
            stack.pop();
            continue;
        };
        let relative = relative.join(&name);
        let parent: &OwnedFd = handle.as_ref().unwrap_or(root);
        let Some(child) = open_folder(parent, &name, &relative, &attrs, &mut skips) else {
            continue;
        };
        let folders = list(&child, &relative, &mut skips, visit)?;
        stack.push((Some(child), relative, folders.into_iter()));
    }
    Ok(skips)
}

#[derive(PartialEq, Eq)]
pub struct Fingerprint {
    pub mtime: i64,
    pub ctime: i64,
    pub size: i64,
}

impl Fingerprint {
    pub fn of(attrs: &Stat) -> Self {
        fn nanos(seconds: i128, fraction: i128) -> i64 {
            (seconds * 1_000_000_000 + fraction) as i64
        }
        Self {
            mtime: nanos(attrs.st_mtime.into(), attrs.st_mtime_nsec.into()),
            ctime: nanos(attrs.st_ctime.into(), attrs.st_ctime_nsec.into()),
            size: attrs.st_size,
        }
    }
}

/// Why a listed note was not indexed in this run.
#[derive(Debug)]
pub enum Skip {
    /// The note no longer exists.
    Vanished,
    /// The entry was replaced or modified after it was listed, including a note deleted and
    /// saved again; nothing from it is used.
    Changed,
    /// The note could not be opened or read.
    Unreadable(io::Error),
    /// The note has more than one hard link, so another name may point at it from outside.
    HardLinked,
}

impl Skip {
    /// The warning for a skipped note at this corpus-relative path.
    pub fn warning(&self, name: &str) -> String {
        let name = quoted(Path::new(name));
        match self {
            Self::Vanished => format!("note vanished during indexing: {name}"),
            Self::Changed => {
                format!("skipping note that changed during indexing; run brain index again: {name}")
            }
            Self::Unreadable(error) => format!("skipping unreadable note {name}: {error}"),
            Self::HardLinked => format!("skipping note with more than one hard link: {name}"),
        }
    }
}

impl From<Errno> for Skip {
    fn from(error: Errno) -> Self {
        Self::Unreadable(error.into())
    }
}

/// Classify a note that was not found: vanished if still missing, else changed.
fn missing(parent: &OwnedFd, entry: &str) -> Skip {
    if gone(parent, OsStr::new(entry)) {
        Skip::Vanished
    } else {
        Skip::Changed
    }
}

fn open_note(parent: &OwnedFd, entry: &str, initial: &Stat) -> Result<OwnedFd, Skip> {
    // NONBLOCK keeps a replaced FIFO from blocking before we can verify its type.
    let flags =
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::NOCTTY | OFlags::CLOEXEC;
    let file = match openat(parent, entry, flags, Mode::empty()) {
        Ok(file) => file,
        Err(Errno::NOENT) => return Err(missing(parent, entry)),
        Err(Errno::LOOP) => return Err(Skip::Changed),
        Err(error) => return Err(error.into()),
    };
    let opened = fstat(&file)?;
    if file_type(&opened) != FileType::RegularFile
        || !same_file(initial, &opened)
        || Fingerprint::of(initial) != Fingerprint::of(&opened)
    {
        return Err(Skip::Changed);
    }
    if opened.st_nlink != 1 {
        return Err(Skip::HardLinked);
    }
    Ok(file)
}

pub fn read_note(parent: &OwnedFd, entry: &str, initial: &Stat) -> Result<Vec<u8>, Skip> {
    let mut file = File::from(open_note(parent, entry, initial)?);
    let mut bytes = Vec::new();
    file.read_to_end(&mut bytes).map_err(Skip::Unreadable)?;
    let current = match entry_status(parent, OsStr::new(entry)) {
        Ok(current) => current,
        Err(Errno::NOENT) => return Err(missing(parent, entry)),
        Err(error) => return Err(error.into()),
    };
    if !same_file(initial, &current) || Fingerprint::of(initial) != Fingerprint::of(&current) {
        return Err(Skip::Changed);
    }
    Ok(bytes)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, os::unix::fs::symlink};

    #[test]
    fn rejects_symlink_before_returning_a_note_handle() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let root = temp.path().canonicalize()?;
        let folder = open_root(&root)?;
        fs::write(root.join("note.md"), "synthetic note")?;
        fs::write(root.join("other.md"), "synthetic target")?;
        let attrs = entry_status(&folder, OsStr::new("note.md"))?;
        fs::remove_file(root.join("note.md"))?;
        symlink("other.md", root.join("note.md"))?;
        let error = open_note(&folder, "note.md", &attrs).unwrap_err();
        assert!(matches!(error, Skip::Changed), "{error:?}");
        Ok(())
    }

    #[test]
    fn rejects_a_different_regular_file_before_returning_a_note_handle() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let root = temp.path().canonicalize()?;
        let folder = open_root(&root)?;
        fs::write(root.join("note.md"), "synthetic note")?;
        let attrs = entry_status(&folder, OsStr::new("note.md"))?;
        fs::rename(root.join("note.md"), root.join("original.txt"))?;
        fs::write(root.join("note.md"), "different note")?;
        let error = open_note(&folder, "note.md", &attrs).unwrap_err();
        assert!(matches!(error, Skip::Changed), "{error:?}");
        Ok(())
    }

    #[test]
    fn reports_a_note_that_vanished_after_listing() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let root = temp.path().canonicalize()?;
        let folder = open_root(&root)?;
        fs::write(root.join("note.md"), "synthetic note")?;
        let attrs = entry_status(&folder, OsStr::new("note.md"))?;
        fs::remove_file(root.join("note.md"))?;
        let error = read_note(&folder, "note.md", &attrs).unwrap_err();
        assert!(matches!(error, Skip::Vanished), "{error:?}");
        assert_eq!(
            error.warning("sub/\u{1b}[31mnote.md"),
            "note vanished during indexing: 'sub/\\x1b[31mnote.md'"
        );
        Ok(())
    }

    #[test]
    fn tells_a_vanished_name_from_a_replaced_one() -> Result<()> {
        let temp = tempfile::tempdir()?;
        let root = temp.path().canonicalize()?;
        let folder = open_root(&root)?;
        assert!(gone(&folder, OsStr::new("note.md")));
        fs::write(root.join("note.md"), "saved again")?;
        assert!(!gone(&folder, OsStr::new("note.md")));
        assert!(matches!(missing(&folder, "note.md"), Skip::Changed));
        Ok(())
    }
}
