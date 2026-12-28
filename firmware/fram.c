/* What to say to the F-RAM, and when to stay silent. No register here: see fram.h.

   The chip is a CY15V116QSN. Pages are from Infineon's datasheet 002-26981 Rev. *F.
   It works from 1.71 to 1.89 V (page 93). Above 2.4 V it can be damaged (page 92),
   so nothing here opens the pins before two locks are open: see below.

   Without a chip that gives the right ID, 16 KB of normal memory take its place.
   With one, that memory keeps a copy of the first 16 KB, which is all that Keyway
   uses. If a wire comes loose in the middle of the show, the same cards are there. */
#include "board.h"
#include "fram.h"
#include "rail.h"

enum { WREN = 0x06, WRDI = 0x04, WRITE = 0x02, READ = 0x03, RDID = 0x9F };   /* pages 32, 33, 47, 58 and 80 */
#define CHIP_ID   0x06805160u    /* page 108. Its 3 V sister, CY15B116QSN, says 0x06825160 */
#define CHIP_SIZE 0x200000u      /* 2 MB. After the last byte comes the first one: pages 47 and 58 */

static uint8_t memory[16 * 1024];
static uint32_t id;              /* the last answer, also a wrong one. 0: nobody asked, or nobody answered */
static int real;                 /* the F-RAM holds the cards */
static int open;                 /* the pins are ours, and the level shifter is on. With OE at its VA it is always on with the 1.8 V: board_hw.c */
static uint32_t gaps;            /* how often we had to let go of the pins, or got a wrong ID */

/* TWO LOCKS, and the pins open only when both are open.
   1. A person has measured the supply at the F-RAM with a multimeter on that day, and has typed the
      value: bash flash.sh --i-measured 1.80. Without it nobody has, and FRAM_HAND_MV is 0.
   2. The board measures 1,710 to 1,890 mV right now (rail.h). 0 means "not measured", and that is a no:
      the typed value never stands in for it.
   The board can't replace the person: some bad supplies look good to it (rail.h). And the person can't
   replace the board: a wire can come loose a minute later. */
#ifndef FRAM_HAND_MV
#define FRAM_HAND_MV 0
#endif
static int supply_ok(void) { return rail_ok(FRAM_HAND_MV) && rail_ok(rail_mv()); }

/* Reads the ID, 8 bytes, the lowest one first (page 80). No waiting clocks before
   it: that is the factory setting (page 28). All bits 0 or 1 mean that nothing is there. */
static int answers(void) {
    uint32_t low = 0, high = 0;
    fram_select(1);
    fram_swap(RDID);
    for (int i = 0; i < 32; i += 8) low |= (uint32_t)fram_swap(0) << i;
    for (int i = 0; i < 32; i += 8) high |= (uint32_t)fram_swap(0) << i;
    fram_select(0);
    id = low ? low : high;
    return (low & ~7u) == CHIP_ID && !high;    /* the last 3 bits are the revision of the chip (page 80) */
}

/* WREN unlocks the chip for writes, WRDI locks it. Each is a command of its own (pages 32 and 33).
   The chip stays unlocked after a write (page 47). Then one wrong bit would turn a read, 03, into a
   write, 02, and erase a card. So we lock it after every write, before anybody reads. */
static void one(uint8_t what) { fram_select(1); fram_swap(what); fram_select(0); }

/* Waits so many milliseconds, 10 at most. The number of turns is a limit for a clock that stands still:
   100,000 turns of 5 cycles or more are at least 31 ms at 16 MHz. */
static void wait(uint32_t time) {
    uint32_t t = millis();
    for (uint32_t turns = 100000; millis() - t < time && turns; turns--) { }
}

static void let_go(void) { fram_pins(0); open = 0; gaps++; }

/* Final until the next start, because from then on the chip's cards are old. */
static void give_up(void) { let_go(); real = 0; }

/* Two good measurements in a row, 2 ms apart, in 5 tries. The chip needs 0.45 ms after its supply
   is there (tPU, page 107), so after this it hears us. */
static int supply_stays(void) {
    for (int tries = 5, good = 0; tries; tries--) {
        wait(2);
        good = supply_ok() ? good + 1 : 0;
        if (good == 2) return 1;
    }
    return 0;
}

/* Takes the pins and looks who is there, twice if need be: one wrong bit isn't a missing chip. The chip may
   still be unlocked, from a write that the reset button has cut off, so we lock it first of all. */
static int hello(void) {
    fram_pins(1);
    open = answers() || answers();
    if (open) one(WRDI); else fram_pins(0);
    return open;
}

/* Is the supply right, and is the chip there? A bad measurement can be noise, or somebody has pulled
   the stick. Nobody can tell yet. So the pins let go at once, and we look again. */
static int ready(void) {
    if (!real) return 0;
    if (open && supply_ok()) {
        if (answers()) return 1;
        gaps++;                                 /* one wrong bit, or a loose wire? The access around us starts again: see THE RULE below */
        if (!answers()) give_up();              /* at once, so a supply that was gone for a moment has no time to come back unseen */
        return real;
    }
    let_go();
    id = 0;
    if (!supply_stays() || !hello()) give_up();
    return real;
}

static void begin(uint8_t what, uint32_t at) {
    fram_select(1);
    fram_swap(what);
    fram_swap((uint8_t)(at >> 16 & 0x1F));      /* 21 bits of address; the chip ignores the 3 bits above (page 46) */
    fram_swap((uint8_t)(at >> 8));
    fram_swap((uint8_t)at);
}

/* Does the chip hold these bytes? It never says that something went wrong on the way. So we look. */
static int holds(uint32_t at, const uint8_t *what, uint32_t n) {
    int same = 1;
    begin(READ, at);                            /* no waiting clocks here either: page 20 */
    for (uint32_t i = 0; i < n; i++) same &= fram_swap(0) == what[i];
    fram_select(0);
    return same;
}

void fram_start(void) {
    let_go();                                   /* from the first moment on, we hold the level shifter off, if its OE hangs on PB11 */
    real = 0;
    id = 0;
    wait(10);                                   /* for the supply to rise */
    for (int tries = 3; tries && !real; tries--) {   /* three, for a chip that starts slowly */
        if (!supply_stays()) return;
        real = hello();
    }
    if (!real) return;
    for (uint32_t at = 0; at < sizeof memory; at += 1024) fram_read(at, memory + at, 1024);   /* in pieces, because each one looks after the supply */
    if (!real) for (uint32_t i = 0; i < sizeof memory; i++) memory[i] = 0;   /* half a copy is worse than none */
}
void fram_idle(void) {
    static uint32_t last;
    if (!rail_ok(FRAM_HAND_MV) || millis() - last < 100) return;
    last = millis();
    if (!supply_ok() && open) let_go();         /* with closed pins too: rail_max() must hear of a voltage that is too high */
}
int fram_real(void) { return real; }
uint32_t fram_id(void) { ready(); return id; }

/* THE RULE FOR EVERY ACCESS: go over the wire, look if the chip is there, go over the wire again.
   A dead chip answers with all bits 0 or all bits 1, and twice the same. But a gap that spoils a
   byte both times has also spoiled the look in between, and ready() sees it. If the supply had
   gone and is back, nothing counts, and we start again. Three times are enough.

   fram_read reads everything twice. Two different answers mean a bad wire, and one wrong bit is
   enough to do harm: main.c would miss its mark, and write over a card that somebody made. */
void fram_read(uint32_t at, uint8_t *to, uint32_t n) {
    for (int tries = 3; tries && ready(); tries--) {
        uint32_t before = gaps;
        begin(READ, at);
        for (uint32_t i = 0; i < n; i++) to[i] = fram_swap(0);
        fram_select(0);
        if (!ready()) break;
        if (gaps != before) continue;
        if (holds(at, to, n)) return;
        break;
    }
    if (real) give_up();
    while (n--) *to++ = memory[at++ % sizeof memory];
}

/* fram_write writes, and then reads what it wrote. */
void fram_write(uint32_t at, const uint8_t *from, uint32_t n) {
    for (int tries = 3; tries && ready(); tries--) {
        uint32_t before = gaps;
        one(WREN);                              /* before every write */
        begin(WRITE, at);
        for (uint32_t i = 0; i < n; i++) fram_swap(from[i]);
        fram_select(0);
        one(WRDI);
        if (!ready()) break;
        if (gaps != before) continue;
        if (!holds(at, from, n)) break;
        for (uint32_t i = 0; i < n; i++) if ((at + i) % CHIP_SIZE < sizeof memory) memory[(at + i) % CHIP_SIZE] = from[i];
        return;
    }
    if (real) give_up();
    while (n--) memory[at++ % sizeof memory] = *from++;
}
