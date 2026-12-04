use std::{path::Path, process::Command};

#[test]
fn python_cli_parity() {
    let output = Command::new("python3")
        .arg(Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/parity.py"))
        .arg(env!("CARGO_BIN_EXE_brain"))
        .output()
        .expect("start Python 3.11+ for CLI parity tests");
    assert!(
        output.status.success(),
        "{}\n{}",
        String::from_utf8_lossy(&output.stdout),
        String::from_utf8_lossy(&output.stderr)
    );
    print!("{}", String::from_utf8_lossy(&output.stdout));
}
