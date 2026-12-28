//! Wreck real cards, heal them, and compare every byte with the original.
use keyway::*;
use ofp::{BLOCKS, EXPO, check, seal, write};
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
    // The numbers in the text file bring everything back.
    write(include_str!("../../cards/teamgroup-6000.ofp.toml"), &mut c).unwrap();
    assert_eq!(c, b);
}
/// The public card with this many XMP and EXPO profiles. Real cards exist with fewer than two of each.
fn shape(xmp: usize, expo: usize) -> Vec<u8> {
    let mut b = card("teamgroup-6000").unwrap();
    if xmp == 1 {
        b[643] = 0b01;
        b[768..832].fill(0);
        seal(&mut b[640..704]);
    }
    if expo == 1 {
        b[EXPO + 5..EXPO + 7].copy_from_slice(&[0x03, 0x01]);
        b[EXPO + 50..EXPO + 90].fill(0);
        seal(&mut b[EXPO..EXPO + 128]);
    } else if expo == 0 {
        b[EXPO..EXPO + 128].fill(0);
    }
    assert_eq!(check(&b), 15);
    b
}
#[test]
fn nobody_can_say_if_there_was_a_second_profile() {
    let b = card("teamgroup-6000").unwrap();
    let mut noise = Noise(13);
    for _ in 0..500 {
        let mut c = b.clone();
        for i in [0, 2, 3] {
            noise.wreck(&mut c, i);
        }
        let (wrecked, lost) = (c.clone(), HEADER | PROFILE_2 | EXPO_BLOCK);
        for _ in 0..3 {
            assert_eq!(heal(&mut c), Healed { broken: lost, healed: 0, left: lost, names_lost: false });
            assert_eq!(c, wrecked);
        }
    }
}
/// However often somebody presses "heal": a profile that was there has its old bytes and is on the list, or its block is
/// still reported as broken. And the second press finds nothing more to do.
#[test]
fn healing_again_never_loses_a_profile() {
    let mut noise = Noise(17);
    for (xmp, expo) in [(2, 2), (2, 1), (2, 0), (1, 1), (1, 0)] {
        let b = shape(xmp, expo);
        for round in 0..2_000 {
            let mut c = b.clone();
            if round % 2 == 0 {
                (0..4).filter(|i| (round / 2 % 15 + 1) >> i & 1 == 1).for_each(|i| noise.wreck(&mut c, i));
            } else {
                for _ in 0..1 + noise.next() % 6 {
                    c[640 + noise.next() as usize % 320] = noise.next() as u8;
                }
            }
            // 1 in 65,536 damages keeps its checksum, and then nobody can see it.
            if BLOCKS.iter().enumerate().any(|(i, &(at, len))| check(&c) >> i & 1 == 1 && c[at..at + len] != b[at..at + len]) {
                continue;
            }
            let first = heal(&mut c);
            let once = c.clone();
            assert_eq!(heal(&mut c), Healed { broken: first.left, left: first.left, ..Healed::default() }, "{xmp}/{expo}, round {round}");
            assert!(c == once, "{xmp}/{expo}, round {round}: the second press changed something");
            let (good, same) = (|bit: u8| first.left & bit == 0, |at: usize, len: usize| c[at..at + len] == b[at..at + len]);
            assert!(!good(HEADER) || c[643] == b[643], "{xmp}/{expo}, round {round}: the header lists other profiles");
            assert!(!good(PROFILE_1) || same(704, 64));
            assert!(!good(PROFILE_2) || same(768, 64), "{xmp}/{expo}, round {round}: XMP profile 2 is another one");
            for n in 0..expo {
                assert!(!good(EXPO_BLOCK) || same(EXPO + 10 + 40 * n, 40) && c[EXPO + 5] & b[EXPO + 5] == b[EXPO + 5]);
            }
        }
    }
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
