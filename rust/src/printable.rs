//! Make untrusted text safe to print on a terminal.

use std::borrow::Cow;

fn escape(text: &str, keep: impl Fn(char) -> bool) -> Cow<'_, str> {
    let control = |character: char| character.is_control() && !keep(character);
    if !text.chars().any(control) {
        return Cow::Borrowed(text);
    }
    let mut escaped = String::with_capacity(text.len() + 8);
    for character in text.chars() {
        if control(character) {
            escaped.push_str(&format!("\\x{:02x}", u32::from(character)));
        } else {
            escaped.push(character);
        }
    }
    Cow::Owned(escaped)
}

/// Escape every control character, including tabs and line breaks, as `\xNN`.
pub fn line(text: &str) -> Cow<'_, str> {
    escape(text, |_| false)
}

/// Escape control characters other than tabs and line breaks as `\xNN`.
pub fn text(text: &str) -> Cow<'_, str> {
    escape(text, |character| matches!(character, '\n' | '\t'))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn escapes_terminal_controls() {
        assert_eq!(
            line("a\u{1b}[31m\tb\n\u{7f}\u{9b}é"),
            "a\\x1b[31m\\x09b\\x0a\\x7f\\x9bé"
        );
        assert_eq!(
            text("a\u{1b}]0;x\u{7}\tb\nc\r"),
            "a\\x1b]0;x\\x07\tb\nc\\x0d"
        );
        assert!(matches!(text("plain\ttext\n"), Cow::Borrowed(_)));
    }
}
