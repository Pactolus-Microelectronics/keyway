#include "oled.h"
#include "oled_font.h"

/* 8 pages of 128 bytes. A byte is a column of 8 dots, bit 0 at the top. This is
   the order of the chip's own memory, so the picture is sent as it is. */
static uint8_t memory[1024];

/* ---- drawing ---- */
/* One line in the middle of the screen. It grows up to size dots per font dot. */
static void line(const char *s, int top, int height, int size) {
    int n = 0;
    while (s[n] && n < 21) n++;                       /* 21 letters of 6 dots are all that fits */
    if (!n) return;
    int wide = 128 / (6 * n - 1);
    if (wide > size) wide = size;
    int tall = wide * 2 < size ? wide * 2 : size;     /* narrow letters may be up to twice as tall */
    int x = (128 - (6 * n - 1) * wide) / 2, y = top + (height - 7 * tall) / 2;
    for (int i = 0; i < n; i++, x += wide) {          /* one empty column after each letter */
        int c = (uint8_t)s[i] < 32 || (uint8_t)s[i] > 127 ? 95 : s[i] - 32;
        for (int column = 0; column < 5; column++) {
            uint64_t dots = 0;                        /* the 64 dots from top to bottom */
            for (int row = 0; row < 7; row++)
                if (font[c / 8][row][c % 8 * 6 + column] == '#') dots |= ((1ull << tall) - 1) << (y + row * tall);
            for (int k = 0; k < wide; k++, x++)
                for (int page = 0; page < 8; page++) memory[page * 128 + x] |= (uint8_t)(dots >> 8 * page);
        }
    }
}

/* ---- sending ---- */
static const uint8_t setup[] = {
    0xE3, 0xE3,         /* do nothing. If a transfer broke off after half a command, these are its values */
    0xA8, 63,           /* 64 lines */
    0xD3, 0, 0x40,      /* no shift */
    0xA1, 0xC8,         /* both directions turned. Common modules then stand upright; not seen on ours yet */
    0xDA, 0x12,         /* how the lines are wired in a panel of 128 x 64 */
    0x81, 0xFF,         /* as bright as it can */
    0xA4, 0xA6          /* show the memory, a 1 is a lit dot */
};
static const uint8_t home[] = { 0x20, 0, 0x21, 0, 127, 0x22, 0, 7 };   /* row by row, start at the top left */
static const uint8_t light[] = { 0x8D, 0x14, 0xAF };  /* make the panel's voltage inside the chip, and on: now the memory is ours */

enum { PIECE = 16, FIRST = 2, LAST = FIRST + sizeof memory / PIECE, DONE = LAST + 1 };
_Static_assert(sizeof setup <= PIECE && sizeof home <= PIECE && sizeof light <= PIECE, "a piece is too long");
static int step = DONE;                 /* the next piece */
static int fresh, tries;                /* does the picture have to go out (again); attempts left for this one */
static uint8_t address = 0x3C, known;   /* 0x3C or 0x3D; has it answered? */

void oled_draw(const char *small, const char *big) {
    for (uint32_t i = 0; i < sizeof memory; i++) memory[i] = 0;
    line(small, 1, 14, 2);              /* above dot 16: there, two-coloured screens change the colour */
    line(big, 16, 48, 6);
    fresh = 1;                          /* a picture on its way is sent to its end first, or new ones could stop it forever */
}

void oled_again(void) { fresh = 1; }    /* what is in memory now. If a picture is on its way, this waits for its end */

int oled_step(void) {
    if (step == DONE) {
        if (!fresh) return 0;
        fresh = 0;
        tries = 2;
        step = 0;                       /* always with the setup: maybe the screen is new, or lost its power */
    }
    const uint8_t *from = setup;
    uint32_t n = sizeof setup;
    if (step == 1) { from = home; n = sizeof home; }
    else if (step == LAST) { from = light; n = sizeof light; }
    else if (step >= FIRST) { from = memory + (step - FIRST) * PIECE; n = PIECE; }

    uint8_t out[1 + PIECE];
    out[0] = step >= FIRST && step < LAST ? 0x40 : 0x00;      /* dots or commands */
    for (uint32_t i = 0; i < n; i++) out[1 + i] = from[i];
    if (!oled_send(address, out, n + 1)) {
        if (!known) { known = 1; tries = 2; }                 /* the search for the address doesn't count */
        step++;
        return step < DONE || fresh;
    }

    if (!known) address ^= 1;
    if (--tries) { step = 0; return 1; }
    known = 0;
    step = DONE;
    return fresh;
}
