#![no_std]
//! The C interface of Keyway, see `keyway.h`. The board and the browser page
//! both call these functions, so both run the same Rust code.
use core::fmt::Write;
use spdr::*;
struct Buf<'a> { b: &'a mut [u8], n: usize }
impl Write for Buf<'_> {
    fn write_str(&mut self, s: &str) -> core::fmt::Result {
        for &c in s.as_bytes() { if self.n < self.b.len() { self.b[self.n] = c; self.n += 1; } else { return Err(core::fmt::Error); } }
        Ok(())
    }
}
fn seal(w: &mut Buf, k: &str, c: &CrcStatus) { let _ = writeln!(w, "seal|{k}|{:04X}|{:04X}|{}", c.computed, c.stored, c.matches as u8); }
fn rated(w: &mut Buf, k: &str, name: &str, r: &RatedTimings) {
    let ck = |p: Picoseconds| if r.cycle_time.0 == 0 { 0 } else { (p.0 + r.cycle_time.0 / 2) / r.cycle_time.0 };
    let _ = writeln!(w, "prof|{k}|{name}|{}|{}|{}|{}|{}|{}|{}|{}", r.data_rate_mt_s, r.cycle_time.0, ck(r.taa), ck(r.trcd), ck(r.trp), ck(r.tras), r.vdd.0, r.vpp.0);
}
pub fn read(img: &[u8], out: &mut [u8]) -> usize {
    let w = &mut Buf { b: out, n: 0 };
    if let Ok(m) = decode_manufacturing(img) { let _ = writeln!(w, "part|{}", m.part_number); }
    match decode_vendor_profiles(img) {
        Ok(v) => {
            if let Xmp::Present { header_crc, profile1, profile2 } = v.xmp {
                seal(w, "XH", &header_crc);
                for (k, p) in [("X1", profile1), ("X2", profile2)] {
                    if let Some(p) = p { seal(w, k, &p.crc); rated(w, k, p.name.unwrap_or(""), &p.rated); }
                }
            }
            if let Expo::Present { block_crc, profile1, profile2 } = v.expo {
                seal(w, "E", &block_crc);
                for (k, p) in [("E1", profile1), ("E2", profile2)] { if let Some(p) = p { rated(w, k, "", &p.rated); } }
            }
        }
        Err(e) => { let _ = writeln!(w, "err|{e}"); }
    }
    w.n
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 readable bytes and `out` to `cap` writable bytes.
pub unsafe extern "C" fn kw_read(img: *const u8, out: *mut u8, cap: usize) -> usize {
    let (i, o) = unsafe { (core::slice::from_raw_parts(img, 1024), core::slice::from_raw_parts_mut(out, cap)) };
    read(i, o)
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 writable bytes, `text` to `len` readable bytes and
/// `from` to 320 writable bytes.
pub unsafe extern "C" fn kw_write(img: *mut u8, text: *const u8, len: usize, from: *mut u8) -> u32 {
    let (i, t, f) = unsafe { (core::slice::from_raw_parts_mut(img, 1024), core::slice::from_raw_parts(text, len), core::slice::from_raw_parts_mut(from, 320)) };
    let r = core::str::from_utf8(t).map_err(|_| ofp::Error { line: 0, kind: ofp::ErrorKind::Form }).and_then(|t| ofp::write(t, i));
    match r {
        Ok(o) => { f.iter_mut().zip(o).for_each(|(a, b)| *a = b as u8); 0 }
        Err(e) => e.kind as u32 | u32::from(e.line) << 8,
    }
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 readable bytes and `out` to `cap` writable bytes.
pub unsafe extern "C" fn kw_file(img: *const u8, out: *mut u8, cap: usize) -> usize {
    let (i, o) = unsafe { (core::slice::from_raw_parts(img, 1024), core::slice::from_raw_parts_mut(out, cap)) };
    let w = &mut Buf { b: o, n: 0 };
    match ofp::read(i, w) { Ok(_) => w.n, Err(_) => 0 }
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 writable bytes, `name` to `len` readable bytes.
pub unsafe extern "C" fn kw_unbrand(img: *mut u8, name: *const u8, len: usize) -> u32 {
    let (i, n) = unsafe { (core::slice::from_raw_parts_mut(img, 1024), core::slice::from_raw_parts(name, len)) };
    match keyway::unbrand(i, n) { Ok(()) => 0, Err(e) => 1 + e as u32 }
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 readable bytes and `out` to 8 writable numbers.
pub unsafe extern "C" fn kw_check(img: *const u8, out: *mut u16) -> u32 {
    let (i, o) = unsafe { (core::slice::from_raw_parts(img, 1024), core::slice::from_raw_parts_mut(out, 8)) };
    for (k, s) in ofp::seals(i).iter().enumerate() { o[2 * k] = s.calculated; o[2 * k + 1] = s.stored; }
    ofp::check(i).into()
}
#[unsafe(no_mangle)]
/// # Safety
/// `img` must point to 1,024 writable bytes.
pub unsafe extern "C" fn kw_heal(img: *mut u8) -> u32 {
    let r = keyway::heal(unsafe { core::slice::from_raw_parts_mut(img, 1024) });
    u32::from(r.broken) | u32::from(r.healed) << 4 | u32::from(r.left) << 8 | u32::from(r.names_lost) << 12
}
#[cfg(target_arch = "wasm32")]
#[unsafe(no_mangle)]
pub static mut IMG: [u8; 1024] = [0; 1024];
#[cfg(target_arch = "wasm32")]
#[unsafe(no_mangle)]
pub static mut FROM: [u8; 320] = [0; 320];
#[cfg(target_arch = "wasm32")]
#[unsafe(no_mangle)]
pub static mut OUT: [u8; 4096] = [0; 4096];
#[cfg(not(test))]
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! {
    // On the board, a panic ends where every fault ends: in startup.s. It switches the F-RAM's level shifter off.
    #[cfg(target_arch = "arm")]
    {
        unsafe extern "C" { fn Stop() -> !; }
        unsafe { Stop() }
    }
    #[cfg(not(target_arch = "arm"))]
    loop {}
}
