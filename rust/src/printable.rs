//! Make untrusted text safe to print on a terminal.

use std::borrow::Cow;

/// Unicode Bidi_Control characters, which can reorder how the rest of a line displays.
fn bidi_control(character: char) -> bool {
    matches!(
        character,
        '\u{61c}' | '\u{200e}' | '\u{200f}' | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
    )
}

fn escape(text: &str, keep: impl Fn(char) -> bool) -> Cow<'_, str> {
    let control =
        |character: char| (character.is_control() && !keep(character)) || bidi_control(character);
    if !text.chars().any(control) {
        return Cow::Borrowed(text);
    }
    let mut escaped = String::with_capacity(text.len() + 8);
    for character in text.chars() {
        if control(character) {
            let code = u32::from(character);
            if code < 0x100 {
                escaped.push_str(&format!("\\x{code:02x}"));
            } else {
                escaped.push_str(&format!("\\u{code:04x}"));
            }
        } else {
            escaped.push(character);
        }
    }
    Cow::Owned(escaped)
}

/// Escape every control character, including tabs and line breaks, as `\xNN`, and
/// bidirectional controls as `\uNNNN`.
pub fn line(text: &str) -> Cow<'_, str> {
    escape(text, |_| false)
}

/// Escape control characters other than tabs and line breaks as `\xNN`, and
/// bidirectional controls as `\uNNNN`.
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
        assert_eq!(
            line("invoice\u{202e}fdp.md \u{2066}x\u{2069}\u{200f}"),
            "invoice\\u202efdp.md \\u2066x\\u2069\\u200f"
        );
        assert_eq!(text("a\u{61c}b"), "a\\u061cb");
        assert!(matches!(text("plain\ttext\n"), Cow::Borrowed(_)));
    }
}
