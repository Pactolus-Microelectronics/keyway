#![no_std]
#![forbid(unsafe_code)]
//! Keyway: repairs the fast-profile part of a DDR5 ID card.
//!
//! The ID card (SPD) of a DDR5 module is 1,024 bytes. Bytes 640..=959 hold the
//! Intel XMP 3.0 and AMD EXPO profiles in four sealed blocks. This crate
//! rebuilds a damaged block from its healthy twin ([`heal`]). Checking the seals
//! and writing both formats from one open text file is the job of [`ofp`], the
//! Open Fast Profile crate.
//!
//! It only changes a byte buffer. It never talks to a memory module.

mod heal;
mod unbrand;
pub use heal::*;
pub use ofp;
pub use unbrand::*;
