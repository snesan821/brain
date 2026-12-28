//! Read JSON strings, one a line, and print each as [the redacted text, the redacted path], so that a test can compare
//! the rules of both CLIs on many texts at once.

#[allow(dead_code)]
#[path = "../src/redact.rs"]
mod redact;

use std::io::{BufRead, Write, stdin, stdout};

fn main() -> anyhow::Result<()> {
    redact::expect_many();
    let mut out = stdout().lock();
    for line in stdin().lock().lines() {
        let text: String = serde_json::from_str(&line?)?;
        let pair = [redact::redact_text(&text), redact::redact_path(&text)];
        writeln!(out, "{}", serde_json::to_string(&pair)?)?;
    }
    Ok(())
}
