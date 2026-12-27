//! Finds damaged blocks by their checksums and rebuilds each one from its twin.
//!
//! A module states its fast settings twice: once in Intel's format and once in
//! AMD's. If one copy is damaged, the other still knows the numbers.

use ofp::{BLOCKS, EXPO, UNCONFIRMED_HEADER_7_9, check, get16, seal, volts};

const XMP: usize = ofp::AREA;
const NAME: usize = 16;

fn put16(b: &mut [u8], at: usize, v: u16) {
    if let Some(s) = b.get_mut(at..at + 2) {
        s.copy_from_slice(&v.to_le_bytes());
    }
}

/// Bit of the XMP header in a block mask.
pub const HEADER: u8 = 1;
/// Bit of XMP profile 1 in a block mask.
pub const PROFILE_1: u8 = 2;
/// Bit of XMP profile 2 in a block mask.
pub const PROFILE_2: u8 = 4;
/// Bit of the EXPO block in a block mask.
pub const EXPO_BLOCK: u8 = 8;

/// What [`heal`] did. Every field is a mask of block bits.
#[derive(Clone, Copy, Debug, Default, PartialEq, Eq)]
pub struct Healed {
    /// Blocks whose checksum did not match before.
    pub broken: u8,
    /// Broken blocks that were rebuilt.
    pub healed: u8,
    /// Blocks that still do not match: no healthy twin was left.
    pub left: u8,
    /// The header was rebuilt, so the profile names are new. No other block
    /// stores the names.
    pub names_lost: bool,
}

fn block(image: &[u8], i: usize) -> &[u8] {
    BLOCKS.get(i).and_then(|&(at, len)| image.get(at..at + len)).unwrap_or(&[])
}

/// The fields that both formats store: three voltages, the clock and nine
/// timings.
#[derive(Clone, Copy)]
struct Shared {
    vdd: u8,
    vddq: u8,
    vpp: u8,
    clock: u16,
    times: [u16; 9],
}

impl Shared {
    fn from_xmp(p: &[u8]) -> Option<Self> {
        let g = |i: usize| p.get(i).copied().unwrap_or(0);
        Self { vpp: g(0), vdd: g(1), vddq: g(2), clock: get16(p, 5), times: core::array::from_fn(|i| get16(p, 13 + 2 * i)) }.used()
    }
    fn from_expo(e: &[u8]) -> Option<Self> {
        let g = |i: usize| e.get(i).copied().unwrap_or(0);
        Self { vdd: g(0), vddq: g(1), vpp: g(2), clock: get16(e, 4), times: core::array::from_fn(|i| get16(e, 6 + 2 * i)) }.used()
    }
    fn used(self) -> Option<Self> {
        (self.clock != 0).then_some(self)
    }
    /// Data rate, rounded to the 100 MT/s that a box shows.
    fn rate(&self) -> u32 {
        (2_000_000 / u32::from(self.clock.max(1)) + 50) / 100 * 100
    }
    fn ticks(&self, i: usize) -> u16 {
        let t = self.times.get(i).copied().unwrap_or(0);
        t.saturating_add(self.clock / 2) / self.clock.max(1)
    }
    fn write_xmp(&self, p: &mut [u8]) {
        p.fill(0);
        if let Some(v) = p.get_mut(..5) {
            v.copy_from_slice(&[self.vpp, self.vdd, self.vddq, 0, volts(1100)]);
        }
        put16(p, 5, self.clock);
        let bit = usize::from(self.ticks(0).saturating_sub(20) / 2).min(39);
        if let Some(b) = p.get_mut(7 + bit / 8) {
            *b = 1 << (bit % 8);
        }
        for (i, t) in self.times.iter().enumerate() {
            put16(p, 13 + 2 * i, *t);
        }
        if let Some(b) = p.get_mut(0x3C) {
            *b = 2;
        }
        seal(p);
    }
    fn write_expo(&self, e: &mut [u8]) {
        if let Some(v) = e.get_mut(..4) {
            v.copy_from_slice(&[self.vdd, self.vddq, self.vpp, 0]);
        }
        put16(e, 4, self.clock);
        for (i, t) in self.times.iter().enumerate() {
            put16(e, 6 + 2 * i, *t);
        }
        let faw = (64_000_000 / self.rate().max(1)) as u16;
        for (i, t) in [5_000, 5_000, 20_000, 10_000, faw, 10_000, 2_500, 7_500].iter().enumerate() {
            put16(e, 24 + 2 * i, *t);
        }
    }
    /// A plain name for a profile whose real name is lost: `6000-38-38-38-78`.
    fn write_name(&self, out: &mut [u8]) {
        out.fill(b' ');
        let numbers = [self.rate(), self.ticks(0).into(), self.ticks(1).into(), self.ticks(2).into(), self.ticks(3).into()];
        let mut at = 0;
        for (k, n) in numbers.into_iter().enumerate() {
            if k > 0 {
                if let Some(b) = out.get_mut(at) {
                    *b = b'-';
                }
                at += 1;
            }
            for d in [1000, 100, 10, 1] {
                if n >= d || d == 1 {
                    if let Some(b) = out.get_mut(at) {
                        *b = b'0' + (n / d % 10) as u8;
                    }
                    at += 1;
                }
            }
        }
    }
}

/// Rebuild every damaged block that still has a healthy twin.
///
/// The EXPO block is rebuilt from XMP, an XMP profile from EXPO, and the XMP
/// header from its profiles. A healthy block is never changed, and a block
/// without a healthy twin is left exactly as it is. A second call finds nothing
/// more to do.
///
/// If the header and XMP profile 2 are both damaged, and EXPO doesn't show a second
/// profile, nobody can say if there was one. Then the header is left, and a damaged
/// EXPO block too.
///
/// Limits: a card that never had an EXPO block looks the same as one whose EXPO
/// block was wiped, so noise in that empty area becomes a valid EXPO block. And if
/// EXPO had more profiles than XMP, a rebuilt EXPO block has only those of XMP.
pub fn heal(image: &mut [u8]) -> Healed {
    if image.len() < 1024 {
        return Healed::default();
    }
    let ok = check(image);
    let good = |m: u8| ok & m == m;
    let mut out = Healed { broken: !ok & 0b1111, ..Healed::default() };
    let twin = |image: &[u8], n: usize| Shared::from_expo(image.get(EXPO + 10 + 40 * n..EXPO + 50 + 40 * n).unwrap_or(&[]));
    // Is there a second profile? Ask the healthy blocks only. EXPO can say yes but never no, because a card can have
    // two XMP profiles and only one EXPO profile, or none. None means that nobody can say. Then we may not write
    // "one profile" into a new header: the next heal would believe it and empty the damaged profile 2.
    let two = if good(HEADER) {
        Some(image[XMP + 3] & 2 != 0)
    } else if good(PROFILE_2) {
        Some(Shared::from_xmp(block(image, 2)).is_some())
    } else {
        (good(EXPO_BLOCK) && twin(image, 1).is_some()).then_some(true)
    };

    for (n, bit) in [(0, PROFILE_1), (1, PROFILE_2)] {
        if good(bit) {
            continue;
        }
        let at = XMP + 64 * (n + 1);
        // A healthy header that doesn't list this profile means it was empty.
        if good(HEADER) && image[XMP + 3] >> n & 1 == 0 {
            image[at..at + 64].fill(0);
            out.healed |= bit;
        } else if let (true, Some(s)) = (good(EXPO_BLOCK), twin(image, n)) {
            s.write_xmp(&mut image[at..at + 64]);
            out.healed |= bit;
        }
    }
    let now = check(image);
    let first = Shared::from_xmp(block(image, 1)).filter(|_| now & PROFILE_1 != 0);
    let second = Shared::from_xmp(block(image, 2)).filter(|_| now & PROFILE_2 != 0 && two == Some(true));
    let (two, all) = (second.is_some(), second.is_some() || two == Some(false)); // all: every profile that was there is here
    if let (false, true, Some(a)) = (good(EXPO_BLOCK), all, first) {
        let e = &mut image[EXPO..EXPO + 128];
        e.fill(0);
        e[..7].copy_from_slice(&[b'E', b'X', b'P', b'O', 0x10, if two { 0x33 } else { 0x03 }, if two { 0x11 } else { 0x01 }]);
        a.write_expo(&mut e[10..50]);
        if let Some(b) = second {
            b.write_expo(&mut e[50..90]);
        }
        seal(e);
        out.healed |= EXPO_BLOCK;
    }
    if let (false, true, Some(a)) = (good(HEADER), all, first) {
        let pmic = [image[198], image[199]];
        let h = &mut image[XMP..XMP + 64];
        h.fill(0);
        h[..4].copy_from_slice(&[0x0C, 0x4A, 0x30, if two { 0b11 } else { 0b01 }]);
        h[5..7].copy_from_slice(&pmic);
        h[7..10].copy_from_slice(&UNCONFIRMED_HEADER_7_9);
        h[14..62].fill(b' ');
        a.write_name(&mut h[14..14 + NAME]);
        if let Some(b) = second {
            b.write_name(&mut h[14 + NAME..14 + 2 * NAME]);
        }
        seal(h);
        out.healed |= HEADER;
        out.names_lost = true;
    }
    out.left = !check(image) & 0b1111;
    out
}
