//! Trace a real index run and check that note reads use verified, directory-relative handles.

use std::{env, path::Path, process::Command};

#[test]
fn note_opens_are_directory_relative_and_checked_before_read() {
    let required = env::var_os("BRAIN_REQUIRE_STRACE").is_some();
    let usable = cfg!(target_os = "linux")
        && Command::new("strace")
            .args(["-qq", "-o", "/dev/null", "true"])
            .status()
            .is_ok_and(|status| status.success());
    if !usable {
        assert!(
            !required,
            "BRAIN_REQUIRE_STRACE is set, but strace cannot trace on this host"
        );
        eprintln!("skipped: strace is unavailable or cannot trace on this host");
        return;
    }
    let output = Command::new("python3")
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/check_note_open.py"))
        .arg(env!("CARGO_BIN_EXE_brain"))
        .output()
        .expect("start Python 3.11+ for the strace check");
    assert!(
        output.status.success(),
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    print!("{}", String::from_utf8_lossy(&output.stdout));
}
