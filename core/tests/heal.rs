//! Wreck real cards, heal them, and compare every byte with the original.
use keyway::*;
use ofp::{BLOCKS, check, write};
/// The public card, or a private one if this computer has it. Tests skip a card
/// that isn't there.
fn card(name: &str) -> Option<Vec<u8>> {
    let root = concat!(env!("CARGO_MANIFEST_DIR"), "/..");
    let private = std::env::var("KEYWAY_CARDS").unwrap_or(format!("{root}/../private-cards"));
    std::fs::read(format!("{root}/cards/{name}.spd")).or_else(|_| std::fs::read(format!("{private}/{name}.spd"))).ok()
}
/// Deterministic noise, so that a failure can be repeated.
struct Noise(u32);
impl Noise {
    fn next(&mut self) -> u32 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 17;
        self.0 ^= self.0 << 5;
        self.0
    }
    fn wreck(&mut self, b: &mut [u8], i: usize) {
        let (at, len) = BLOCKS[i];
        while check(b) >> i & 1 == 1 {
            for x in &mut b[at..at + len] {
                *x = self.next() as u8;
            }
        }
    }
}
const ALL: [&str; 6] = ["teamgroup-6000", "teamgroup-8000", "corsair-5600", "crucial-5600", "geil-8000", "gskill-6000"];

#[test]
fn healthy_cards_stay_untouched() {
    for n in ALL {
        let Some(b) = card(n) else { continue };
        let mut c = b.clone();
        assert_eq!((check(&b), heal(&mut c), c == b), (15, Healed::default(), true), "{n}");
    }
}
#[test]
fn every_single_byte_change_is_noticed_in_the_right_block() {
    let b = card("teamgroup-6000").unwrap();
    let mut c = b.clone();
    for (i, (at, len)) in BLOCKS.into_iter().enumerate() {
        for a in at..at + len {
            for x in 1..=255 {
                c[a] ^= x;
                assert_eq!(check(&c), 15 & !(1 << i));
                c[a] ^= x;
            }
        }
    }
}
#[test]
fn a_wrecked_block_comes_back_on_the_stage_card() {
    let b = card("teamgroup-6000").unwrap();
    let mut noise = Noise(7);
    for i in 1..4 {
        for _ in 0..500 {
            let mut c = b.clone();
            noise.wreck(&mut c, i);
            let r = heal(&mut c);
            assert_eq!((r.broken, r.healed, r.left, r.names_lost), (1 << i, 1 << i, 0, false));
            assert_eq!(c, b, "block {i}");
        }
    }
}
#[test]
fn a_lost_header_gets_plain_names() {
    let b = card("teamgroup-6000").unwrap();
    let mut c = b.clone();
    Noise(3).wreck(&mut c, 0);
    let r = heal(&mut c);
    assert_eq!((r.healed, r.left, r.names_lost), (HEADER, 0, true));
    assert_eq!(&c[654..686], b"6000-38-38-38-785600-40-40-40-84");
    let same = (640..704).filter(|&i| c[i] == b[i]).count();
    assert!(same >= 30, "{same}");
    assert_eq!(c[704..], b[704..]);
}
#[test]
fn both_copies_gone_is_reported_and_nothing_is_invented() {
    let b = card("teamgroup-6000").unwrap();
    let mut noise = Noise(11);
    let mut c = b.clone();
    noise.wreck(&mut c, 1);
    noise.wreck(&mut c, 3);
    let wrecked = c.clone();
    let r = heal(&mut c);
    assert_eq!((r.broken, r.healed, r.left), (PROFILE_1 | EXPO_BLOCK, 0, PROFILE_1 | EXPO_BLOCK));
    assert_eq!(c, wrecked);
    // The numbers on the box bring everything back.
    write(include_str!("../../cards/teamgroup-6000.ofp.toml"), &mut c).unwrap();
    assert_eq!(c, b);
}
#[test]
fn garbage_never_panics_and_healed_blocks_always_match() {
    let mut noise = Noise(99);
    for _ in 0..20_000 {
        let mut c = card("teamgroup-6000").unwrap();
        for _ in 0..noise.next() % 40 {
            let (a, v) = (640 + noise.next() as usize % 320, noise.next() as u8);
            c[a] = v;
        }
        let r = heal(&mut c);
        assert_eq!(r.broken, r.healed | r.left);
        assert_eq!(check(&c), 15 & !r.left);
    }
    assert_eq!(heal(&mut [0; 10]), Healed::default());
}
#[test]
fn other_makers_print_how_close_they_get() {
    let mut noise = Noise(5);
    for n in ALL {
        let Some(b) = card(n) else { continue };
        for (i, &(at, len)) in BLOCKS.iter().enumerate().skip(1) {
            let mut c = b.clone();
            noise.wreck(&mut c, i);
            let r = heal(&mut c);
            let same = (at..at + len).filter(|&a| c[a] == b[a]).count();
            println!("{n:15} block {i}: {same:3} of {len}, still broken {:04b}", r.left);
        }
    }
}
#[test]
fn a_new_card_is_healthy_and_spdr_reads_it_clean() {
    let mut b = card("teamgroup-6000").unwrap();
    unbrand(&mut b, b"TEDU-RAM-01").unwrap();
    write(&include_str!("../../cards/teamgroup-6000.ofp.toml").replace("TG-6000-38-38-78", "HOCAM-6000"), &mut b).unwrap();
    assert_eq!(check(&b), 15);
    let mut n = 0;
    spdr::lint(&b, &mut |_| n += 1);
    assert_eq!(n, 0);
}
