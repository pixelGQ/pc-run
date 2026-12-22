//! Texts from outside: names and titles of jobs, names of projects.

/// One line that is safe to show: no control characters, nothing invisible or turning the direction of writing,
/// at most `limit` characters.
pub fn clean(text: &str, limit: usize) -> String {
    let mut line = String::new();
    let mut length = 0;
    let mut gap = false;
    for char in text.chars() {
        if char.is_whitespace() || char.is_control() {
            gap = length > 0;
            continue;
        }
        if is_invisible(char) {
            continue;
        }
        let wanted = if gap { 2 } else { 1 };
        if length + wanted > limit {
            // The last character makes room for the mark that something is missing.
            if length >= limit {
                line.pop();
            }
            line.push('…');
            return line;
        }
        if gap {
            line.push(' ');
        }
        line.push(char);
        length += wanted;
        gap = false;
    }
    line
}

/// Formatting characters, fillers, private use and the like: they show nothing or change how the rest is read.
fn is_invisible(char: char) -> bool {
    matches!(u32::from(char),
        0x00AD | 0x034F | 0x061C | 0x115F..=0x1160 | 0x17B4..=0x17B5 | 0x180B..=0x180F | 0x200B..=0x200F
        | 0x2028..=0x202E | 0x2060..=0x206F | 0x3164 | 0xE000..=0xF8FF | 0xFE00..=0xFE0F | 0xFEFF | 0xFFA0
        | 0xFFF0..=0xFFFB | 0xE0000..=0x10FFFF)
}

/// What makes two names the same project: the cleaned text without regard to capitals.
pub fn key(text: &str) -> Option<String> {
    let key = clean(text, 40).to_lowercase();
    (!key.is_empty()).then_some(key)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn plain_texts_stay() {
        assert_eq!(clean("Проверка типов, PR 204", 60), "Проверка типов, PR 204");
        assert_eq!(clean("", 60), "");
        assert_eq!(clean("<b>&amp;</b>", 60), "<b>&amp;</b>"); // escaped by the page, which only sets text
    }

    #[test]
    fn control_and_invisible_characters_go() {
        assert_eq!(clean("a\0b\r\n\tc\x1b[31m", 60), "a b c [31m");
        assert_eq!(clean("safe\u{202e}exe.\u{200b}txt\u{feff}", 60), "safeexe.txt");
        assert_eq!(clean("  \u{85} a \u{2028} b  ", 60), "a b");
    }

    #[test]
    fn long_texts_are_cut_with_a_mark() {
        assert_eq!(clean("abcdef", 6), "abcdef");
        assert_eq!(clean("abcdefg", 6), "abcde…");
        assert_eq!(clean("abcde fg", 6), "abcde…");
        for text in ["ы".repeat(5000), "a ".repeat(5000), "\u{202e}".repeat(5000)] {
            for limit in 1..9 {
                assert!(clean(&text, limit).chars().count() <= limit);
            }
        }
    }

    #[test]
    fn keys() {
        assert_eq!(key(" Shop\u{202e} 2 "), Some("shop 2".into()));
        assert_eq!(key("Лавка"), Some("лавка".into()));
        assert_eq!(key("\0\u{200b} "), None);
    }
}
