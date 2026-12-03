//! **The development window's label** (build E's Task 8; design §5.1: `window` is "labeled on
//! screen 'development: not timing-valid'"): the phrase as a fixed bitmap, white on black, from a
//! 5 × 7 pixel letter for each character it uses, written here so the display needs no font crate.
//! It is copied into the window's image after the drawer's panel, at its top-left corner: it is
//! never part of what the drawer draws, nor of what the match tests compare.

/// The phrase, as the design writes it.
pub const LABEL: &str = "development: not timing-valid";
/// Each letter's pixels are drawn `SCALE` × `SCALE`, a column between letters, `PAD` pixels of black
/// around the phrase.
pub const SCALE: u32 = 3;
pub const PAD: u32 = 6;

/// Each character's rows, top first, its five columns the low five bits (the leftmost the highest).
fn glyph(c: char) -> Option<[u8; 7]> {
    Some(match c {
        'a' => [0b00000, 0b00000, 0b01110, 0b00001, 0b01111, 0b10001, 0b01111],
        'd' => [0b00001, 0b00001, 0b01101, 0b10011, 0b10001, 0b10011, 0b01101],
        'e' => [0b00000, 0b00000, 0b01110, 0b10001, 0b11111, 0b10000, 0b01110],
        'g' => [0b00000, 0b01111, 0b10001, 0b10001, 0b01111, 0b00001, 0b01110],
        'i' => [0b00100, 0b00000, 0b01100, 0b00100, 0b00100, 0b00100, 0b01110],
        'l' => [0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110],
        'm' => [0b00000, 0b00000, 0b11010, 0b10101, 0b10101, 0b10101, 0b10101],
        'n' => [0b00000, 0b00000, 0b10110, 0b11001, 0b10001, 0b10001, 0b10001],
        'o' => [0b00000, 0b00000, 0b01110, 0b10001, 0b10001, 0b10001, 0b01110],
        'p' => [0b00000, 0b00000, 0b11110, 0b10001, 0b11110, 0b10000, 0b10000],
        't' => [0b01000, 0b01000, 0b11100, 0b01000, 0b01000, 0b01001, 0b00110],
        'v' => [0b00000, 0b00000, 0b10001, 0b10001, 0b10001, 0b01010, 0b00100],
        ':' => [0b00000, 0b01100, 0b01100, 0b00000, 0b01100, 0b01100, 0b00000],
        '-' => [0b00000, 0b00000, 0b00000, 0b11111, 0b00000, 0b00000, 0b00000],
        ' ' => [0; 7],
        _ => return None,
    })
}

/// **The label's pixels**, row-major from the top: `true` lit. Its width and height.
pub fn bitmap(text: &str) -> (Vec<bool>, [u32; 2]) {
    let n = text.chars().count() as u32;
    let w = 2 * PAD + n * 6 * SCALE - SCALE;
    let h = 2 * PAD + 7 * SCALE;
    let mut px = vec![false; (w * h) as usize];
    for (i, c) in text.chars().enumerate() {
        let rows = glyph(c).unwrap_or_else(|| panic!("the label has no letter for {c:?}"));
        for (row, bits) in rows.iter().enumerate() {
            for col in 0..5u32 {
                if bits & (1 << (4 - col)) == 0 {
                    continue;
                }
                for dy in 0..SCALE {
                    for dx in 0..SCALE {
                        let x = PAD + (i as u32 * 6 + col) * SCALE + dx;
                        let y = PAD + row as u32 * SCALE + dy;
                        px[(y * w + x) as usize] = true;
                    }
                }
            }
        }
    }
    (px, [w, h])
}

/// The label's pixels as words of the window's format: lit white, the rest black.
pub fn words(format: ash::vk::Format) -> (Vec<u32>, [u32; 2]) {
    let (px, size) = bitmap(LABEL);
    let (on, off) = (wlx_gpu::output::word_in(format, [1.0; 3]), wlx_gpu::output::word_in(format, [0.0; 3]));
    (px.iter().map(|&p| if p { on } else { off }).collect(), size)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The bitmap read back as text, one line per pixel row (`#` lit), at scale 1.
    fn ascii(text: &str) -> Vec<String> {
        let (px, [w, h]) = bitmap(text);
        (PAD..h - PAD)
            .step_by(SCALE as usize)
            .map(|y| (PAD..w - PAD).step_by(SCALE as usize).map(|x| if px[(y * w + x) as usize] { '#' } else { '.' }).collect())
            .collect()
    }

    #[test]
    fn every_character_of_the_label_has_a_letter_and_no_two_are_alike() {
        assert_eq!(LABEL, "development: not timing-valid", "the design's phrase");
        let mut seen: Vec<(char, [u8; 7])> = Vec::new();
        for c in LABEL.chars() {
            let g = glyph(c).unwrap_or_else(|| panic!("no letter for {c:?}"));
            assert!(g.iter().all(|row| row >> 5 == 0), "{c:?} is five columns wide");
            assert!(c == ' ' || g.iter().any(|&row| row != 0), "{c:?} is drawn");
            if let Some((other, _)) = seen.iter().find(|(o, h)| *o != c && *h == g) {
                panic!("{c:?} and {other:?} are drawn alike");
            }
            seen.push((c, g));
        }
    }

    #[test]
    fn the_label_is_drawn_where_its_letters_say() {
        let (px, [w, h]) = bitmap(LABEL);
        assert_eq!([w, h], [2 * PAD + 29 * 18 - SCALE, 2 * PAD + 21]);
        assert_eq!(px.len(), (w * h) as usize);
        // The padding is black all round.
        for x in 0..w {
            for y in (0..PAD).chain(h - PAD..h) {
                assert!(!px[(y * w + x) as usize]);
            }
        }
        let rows = ascii("dev");
        assert_eq!(rows.len(), 7);
        assert_eq!(rows[0], "....#............");
        assert_eq!(rows[2], ".##.#..###..#...#");
        assert_eq!(rows[6], ".##.#..###....#..");
        // Each lit letter pixel is a whole SCALE × SCALE square.
        let lit = px.iter().filter(|&&p| p).count() as u32;
        let dots: u32 = LABEL.chars().map(|c| glyph(c).unwrap().iter().map(|r| r.count_ones()).sum::<u32>()).sum();
        assert_eq!(lit, dots * SCALE * SCALE);
    }

    #[test]
    fn the_label_is_white_on_black_in_each_format() {
        use ash::vk::Format as F;
        for f in [F::A2B10G10R10_UNORM_PACK32, F::A2R10G10B10_UNORM_PACK32, F::B8G8R8A8_UNORM, F::R8G8B8A8_UNORM] {
            let (w, _) = words(f);
            let max = if wlx_gpu::output::ten_bit(f) { 1023 } else { 255 };
            assert!(w.iter().all(|&word| {
                let c = wlx_gpu::output::codes_in(f, word);
                c == [max; 3] || c == [0; 3]
            }));
            assert!(w.iter().any(|&word| wlx_gpu::output::codes_in(f, word) == [max; 3]), "{f:?}: something is lit");
        }
    }
}
