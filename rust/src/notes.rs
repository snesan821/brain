//! Walk and read Markdown without resolving note paths through the process namespace.

use std::{
    ffi::{OsStr, OsString},
    fs::File,
    io::{self, Read},
    os::{fd::OwnedFd, unix::ffi::OsStrExt},
    path::{Component, Path},
};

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
        #[cfg(not(target_os = "linux"))]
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
    eprintln!("brain: warning: {message}");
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

pub fn walk(
    folder: &OwnedFd,
    relative: &Path,
    visit: &mut impl FnMut(&OwnedFd, &str, &str, &Stat) -> Result<()>,
) -> Result<()> {
    let names = match entries(folder) {
        Ok(names) => names,
        Err(error) => {
            warn(format_args!(
                "skipping unreadable folder {relative:?}: {error}"
            ));
            return Ok(());
        }
    };
    let mut folders = Vec::new();
    for name in names {
        let attrs = match entry_status(folder, &name) {
            Ok(attrs) => attrs,
            Err(Errno::NOENT) => continue,
            Err(error) => {
                warn(format_args!("skipping unreadable entry {name:?}: {error}"));
                continue;
            }
        };
        match file_type(&attrs) {
            FileType::Directory if name != ".git" => {
                if name.to_str().is_some() {
                    folders.push((name, attrs));
                } else {
                    warn(format_args!(
                        "skipping folder with a non-UTF-8 name: {name:?}"
                    ));
                }
            }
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
                }
            }
            _ => {}
        }
    }
    for (name, attrs) in folders {
        let relative = relative.join(&name);
        let child = match openat(folder, &name, DIRECTORY, Mode::empty()) {
            Ok(child) => child,
            Err(Errno::NOENT | Errno::NOTDIR | Errno::LOOP) => {
                bail!(
                    "folder changed during indexing; retry: {}",
                    relative.display()
                );
            }
            Err(error) => {
                warn(format_args!(
                    "skipping unreadable folder {relative:?}: {error}"
                ));
                continue;
            }
        };
        if !same_file(&attrs, &fstat(&child).map_err(io::Error::from)?) {
            bail!(
                "folder changed during indexing; retry: {}",
                relative.display()
            );
        }
        walk(&child, &relative, visit)?;
    }
    Ok(())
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

fn open_note(parent: &OwnedFd, entry: &str, name: &str, initial: &Stat) -> Result<OwnedFd> {
    // NONBLOCK keeps a replaced FIFO from blocking before we can verify its type.
    let flags =
        OFlags::RDONLY | OFlags::NOFOLLOW | OFlags::NONBLOCK | OFlags::NOCTTY | OFlags::CLOEXEC;
    let file = match openat(parent, entry, flags, Mode::empty()) {
        Ok(file) => file,
        Err(Errno::LOOP) => bail!("note changed during indexing; retry: {name}"),
        Err(error) => return Err(io::Error::from(error).into()),
    };
    let opened = fstat(&file).map_err(io::Error::from)?;
    if file_type(&opened) != FileType::RegularFile
        || !same_file(initial, &opened)
        || Fingerprint::of(initial) != Fingerprint::of(&opened)
    {
        bail!("note changed during indexing; retry: {name}");
    }
    Ok(file)
}

pub fn read_note(parent: &OwnedFd, entry: &str, name: &str, initial: &Stat) -> Result<Vec<u8>> {
    let mut file = File::from(open_note(parent, entry, name, initial)?);
    let mut bytes = Vec::new();
    file.read_to_end(&mut bytes)?;
    let current = entry_status(parent, OsStr::new(entry)).map_err(io::Error::from)?;
    if !same_file(initial, &current) || Fingerprint::of(initial) != Fingerprint::of(&current) {
        bail!("note changed during indexing; retry: {name}");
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
        let error = open_note(&folder, "note.md", "note.md", &attrs).unwrap_err();
        assert!(error.to_string().contains("note changed"));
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
        let error = open_note(&folder, "note.md", "note.md", &attrs).unwrap_err();
        assert!(error.to_string().contains("note changed"));
        Ok(())
    }
}
