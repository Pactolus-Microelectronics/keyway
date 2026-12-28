/* Tests the screen on a laptop, against a small model of an SSD1306.
   cc -std=c11 -Wall -Wextra -Werror -Ifirmware tests/oled_test.c firmware/oled.c -o oled_test && ./oled_test
   ./oled_test pictures   also writes oled-1.pbm, oled-2.pbm ... into this folder
   ./oled_test "HEALTHY" "6000"   shows these two lines as text */
#include "oled.h"
#include <stdio.h>
#include <string.h>

static int checks, failed;
#define CHECK(x) do { checks++; if (!(x)) { failed++; printf("%s:%d: wrong: %s\n", __FILE__, __LINE__, #x); } } while (0)

/* ---- the model: what the datasheet says, and only the commands that a screen of 128 x 64 needs ---- */
static struct {
    int there, address, hangs;            /* is it connected; its address; is the bus stuck? */
    int fail_at, fail_after;              /* this transfer breaks off, once, after so many bytes; 0 = none */
    uint8_t ram[8][128];
    int lines, offset, wires, mode, column, page, from_column, to_column, from_page, to_page, on, pump, mirror_x, mirror_y;
    uint8_t cmd[8]; int have;             /* a command and its values, as far as they arrived */
} chip;
static uint32_t us, longest, transfers;   /* the time on the bus at 100 kHz */

static void chip_off(void) {              /* power off and on again: the RESET values of table 9-1 */
    int there = chip.there, address = chip.address;
    memset(&chip, 0, sizeof chip);
    chip.there = there; chip.address = address;
    chip.lines = 64; chip.wires = 0x12; chip.mode = 2; chip.to_column = 127; chip.to_page = 7;
    memset(chip.ram, 0xA5, sizeof chip.ram);      /* after power-up the memory holds anything */
}
static int values(uint8_t c) {            /* how many values follow a command; -1 = we don't know it */
    switch (c) {
    case 0x21: case 0x22: return 2;
    case 0x20: case 0x81: case 0x8D: case 0xA8: case 0xD3: case 0xD5: case 0xD9: case 0xDA: case 0xDB: return 1;
    case 0xA0: case 0xA1: case 0xA4: case 0xA6: case 0xAE: case 0xAF: case 0xC0: case 0xC8: case 0x40: case 0xE3: return 0;
    }
    return -1;
}
static void command(uint8_t b) {
    chip.cmd[chip.have++] = b;
    const uint8_t *c = chip.cmd;
    int n = values(c[0]);
    if (n < 0) { CHECK(!"unknown command"); chip.have = 0; return; }
    if (chip.have <= n) return;
    chip.have = 0;
    switch (c[0]) {
    case 0x20: chip.mode = c[1] & 3; break;
    case 0x21: chip.column = chip.from_column = c[1]; chip.to_column = c[2]; break;
    case 0x22: chip.page = chip.from_page = c[1]; chip.to_page = c[2]; break;
    case 0x8D: chip.pump = c[1] == 0x14; break;
    case 0xA0: case 0xA1: chip.mirror_x = c[0] & 1; break;
    case 0xC0: case 0xC8: chip.mirror_y = c[0] >> 3 & 1; break;
    case 0xAE: case 0xAF: chip.on = c[0] & 1; break;
    case 0xA8: chip.lines = c[1] + 1; break;
    case 0xD3: chip.offset = c[1]; break;
    case 0xDA: chip.wires = c[1]; break;
    }
}
static void data(uint8_t b) {             /* horizontal addressing, section 10.1.3 */
    CHECK(chip.mode == 0);
    chip.ram[chip.page][chip.column] = b;
    if (chip.column++ == chip.to_column) {
        chip.column = chip.from_column;
        if (chip.page++ == chip.to_page) chip.page = chip.from_page;
    }
}
int oled_send(uint8_t address, const uint8_t *bytes, uint32_t n) {
    uint32_t took = 20 + 90;              /* START, STOP and the address: 11 bits of 10 us */
    int bad = 0;
    transfers++;
    if (chip.hangs) { took = 2000; bad = 1; }
    else if (!chip.there || address != chip.address) bad = 1;
    else {
        CHECK(n >= 2 && n <= 17); CHECK(bytes[0] == 0x00 || bytes[0] == 0x40);
        if (chip.fail_at && !--chip.fail_at) { if (n > (uint32_t)chip.fail_after) n = (uint32_t)chip.fail_after; bad = 1; }
        took += 90 * n;
        for (uint32_t i = 1; i < n; i++) if (bytes[0] == 0x40) data(bytes[i]); else command(bytes[i]);
    }
    us += took;
    if (took > longest) longest = took;
    return bad;
}

/* ---- what a person sees. On most modules the glass is mounted so that A1 and C8 together stand upright ---- */
static int dot(int x, int y) {
    if (!chip.on || !chip.pump || chip.lines != 64 || chip.offset || chip.wires != 0x12) return 0;
    if (!chip.mirror_x) x = 127 - x;
    if (!chip.mirror_y) y = 63 - y;
    return chip.ram[y / 8][x] >> y % 8 & 1;
}
static uint32_t dots(int y0, int y1) { uint32_t n = 0; for (int y = y0; y < y1; y++) for (int x = 0; x < 128; x++) n += (uint32_t)dot(x, y); return n; }
static void show(void) {                  /* two rows of dots in one row of text */
    for (int y = 0; y < 64; y += 2) { for (int x = 0; x < 128; x++) putchar(" '.:"[dot(x, y) + 2 * dot(x, y + 1)]); putchar('\n'); }
}
static void picture(int number) {
    char name[24];
    snprintf(name, sizeof name, "oled-%d.pbm", number);
    FILE *f = fopen(name, "w");
    if (!f) return;
    fprintf(f, "P1\n128 64\n");
    for (int y = 0; y < 64; y++) { for (int x = 0; x < 128; x++) fputc('0' + dot(x, y), f); fputc('\n', f); }
    fclose(f);
}
static int send_all(void) { int n = 1; while (oled_step()) if (++n > 1000) return -1; return n; }

static void connect(int address) { chip.there = 1; chip.address = address; chip_off(); }

/* As after the start: no address is known, and 0x3C comes first. A screen at 0x3C is found and taken away again. */
static void forget(void) {
    connect(0x3C);
    for (int i = 0; i < 3; i++) { if (i == 2) chip.there = 0; oled_draw("", ""); send_all(); }
}

static void test_picture(void) {
    connect(0x3C);
    CHECK(oled_step() == 0); CHECK(transfers == 0);       /* nothing drawn, nothing to send */
    oled_again(); CHECK(send_all() == 67); CHECK(chip.on && dots(0, 64) == 0);    /* asked before anything is drawn: an empty screen */
    us = longest = 0;
    oled_draw("I", "I");
    CHECK(us == 0);                                       /* drawing never touches the bus */
    CHECK(send_all() == 67);
    CHECK(longest < 1800); CHECK(us < 120000);
    printf("oled: longest piece %.2f ms, whole picture %.0f ms at 100 kHz\n", longest / 1000., us / 1000.);

    /* The letter I by hand: .###. 5 x ..#.. .###. = 11 dots. Small: 2 x 2 each, big: 6 x 6 each. */
    CHECK(dots(0, 16) == 11 * 4); CHECK(dots(16, 64) == 11 * 36);
    CHECK(dot(62, 1)); CHECK(!dot(62, 4)); CHECK(dot(64, 4));    /* upright and in the middle */
    CHECK(dot(55, 19)); CHECK(dot(72, 19)); CHECK(!dot(54, 19)); CHECK(!dot(73, 19)); CHECK(dot(55, 60)); CHECK(!dot(55, 61)); CHECK(!dot(55, 40));

    /* The letter L has its leg on the left and its foot at the bottom: not mirrored, not upside down. */
    oled_draw("", "L"); send_all();
    CHECK(dot(49, 40)); CHECK(!dot(78, 40)); CHECK(dot(78, 60)); CHECK(!dot(78, 19));

    /* The next picture leaves nothing of the last one. */
    oled_draw("", ""); send_all(); CHECK(dots(0, 64) == 0);
}

static void test_letters(void) {
    /* Each of the 95 characters has its own shape, apart from the space, which is empty, and 0 and O. */
    static uint8_t seen[96][1024];
    char s[2] = { 0, 0 };
    connect(0x3C);
    for (int c = 32; c < 128; c++) {
        s[0] = (char)c;
        oled_draw("", s); send_all();
        memcpy(seen[c - 32], chip.ram, 1024);
        CHECK((dots(0, 64) == 0) == (c == ' '));
        for (int d = 32; d < c; d++) if (!memcmp(seen[c - 32], seen[d - 32], 1024)) { if (!(d == '0' && c == 'O')) { CHECK(!"two letters look the same"); printf("%c %c\n", d, c); } }
    }
    /* A letter that we don't have is the empty box, the same as code 127. */
    static const char *strange[4] = { "\xC5", "\x01", "\x1F", "\xFF" };
    for (int i = 0; i < 4; i++) { oled_draw("", strange[i]); send_all(); CHECK(!memcmp(seen[95], chip.ram, 1024)); }
}

static void test_length(void) {
    /* Every length fits: nothing is lit in the row between the lines, and too long lines are cut, not wrapped. */
    char s[64];
    uint8_t cut[1024];
    connect(0x3C);
    for (int n = 1; n < 40; n++) {
        memset(s, 'H', sizeof s); s[n] = 0;
        oled_draw(s, s); send_all();
        int left = 128, right = -1;
        for (int y = 0; y < 64; y++) for (int x = 0; x < 128; x++) if (dot(x, y)) { if (x < left) left = x; if (x > right) right = x; }
        CHECK(left >= 0 && right <= 127); CHECK(left - (127 - right) <= 1 && (127 - right) - left <= 1);
        CHECK(dots(15, 17) == 0); CHECK(dots(63, 64) == 0);
        int wide = 0;                                     /* letters in the big line: count the left legs */
        for (int x = 0; x < 128; x++) wide += dot(x, 40) && !(x && dot(x - 1, 40));
        CHECK(wide >= (n < 21 ? n : 21));
        int high = 0;                                     /* 42 dots high up to 7 letters; narrow letters stay twice as tall */
        for (int y = 16; y < 64; y++) high += dots(y, y + 1) != 0;
        CHECK(high == (n < 8 ? 42 : n < 11 ? 28 : 14));
        if (n == 21) memcpy(cut, chip.ram, 1024);
        if (n > 21) CHECK(!memcmp(cut, chip.ram, 1024));
    }
}

static void test_missing(void) {
    /* No screen: two short attempts per picture, one at each address, and then silence. */
    memset(&chip, 0, sizeof chip);
    us = transfers = 0;
    oled_draw("KEYWAY", "6000");
    for (int i = 0; i < 1000; i++) oled_step();
    printf("oled: a missing screen costs %.2f ms per picture", us / 1000.);
    CHECK(us < 5000); CHECK(transfers == 2);
    /* A new picture between the two attempts gets its own two attempts. */
    oled_draw("KEYWAY", "6000"); oled_step(); oled_draw("KEYWAY", "8000"); CHECK(oled_step() == 1);
    CHECK(oled_step() == 1); CHECK(oled_step() == 0);
    /* The worst case: something holds the bus, and each attempt runs into its limit of 2 ms. */
    chip.hangs = 1; us = 0;
    oled_draw("KEYWAY", "6000");
    for (int i = 0; i < 1000; i++) oled_step();
    printf(", a stuck bus %.2f ms\n", us / 1000.);
    CHECK(us < 5000);
    /* It is plugged in later: the next picture brings it to life. When a screen with the other
       address takes its place, the first picture notices that it's gone and the second one appears. */
    connect(0x3C); oled_draw("I", "I"); send_all(); CHECK(dots(0, 64) == 11 * 40);
    chip.there = 0; oled_draw("I", "I"); send_all();
    connect(0x3D); oled_draw("I", "I"); send_all(); CHECK(dots(0, 64) == 11 * 40);
    chip.there = 0; oled_draw("I", "I"); send_all();
}

static void test_trouble(void) {
    uint8_t good[1024];
    connect(0x3C); oled_draw("CARD 3", "6000"); send_all(); memcpy(good, chip.ram, 1024);
    /* One transfer breaks off, at every possible place: the picture starts again and is complete.
       We assume that the chip still waits for the value of a half command. The datasheet doesn't say. */
    uint32_t want = dots(0, 64);
    for (int at = 1; at <= 67; at++) for (int after = 0; after <= 17; after++) {
        chip_off(); chip.fail_at = at; chip.fail_after = after;
        oled_draw("CARD 3", "6000"); CHECK(send_all() > 0);
        CHECK(!memcmp(good, chip.ram, 1024)); CHECK(dots(0, 64) == want);
    }
    /* The same in the very first picture, when nobody knows the address yet. Only the first transfer to
       the right address can't be saved: then it looks like no screen, and the next picture helps. */
    for (int address = 0x3C; address <= 0x3D; address++) for (int at = 2; at <= 67; at++) {
        forget(); connect(address); chip.fail_at = at; chip.fail_after = 1;
        oled_draw("CARD 3", "6000"); send_all(); CHECK(dots(0, 64) == want);
    }
    forget(); connect(0x3C); chip.fail_at = 1;
    oled_draw("CARD 3", "6000"); send_all(); CHECK(dots(0, 64) == 0);
    oled_draw("CARD 3", "6000"); send_all(); CHECK(dots(0, 64) == want);
    /* The screen lost its power for a moment: the next picture sets it up again. */
    chip_off(); oled_draw("CARD 3", "6000"); send_all(); CHECK(!memcmp(good, chip.ram, 1024)); CHECK(chip.on && chip.pump);
    /* main.c draws again after every 10 pieces: the picture still gets to its end, and the last text wins. */
    uint8_t same[1024];
    oled_draw("X", "88"); send_all(); memcpy(same, chip.ram, 1024);
    oled_draw("", ""); send_all(); CHECK(dots(0, 64) == 0);
    for (int i = 0; i < 100; i++) { oled_draw("X", "88"); for (int k = 0; k < 10; k++) oled_step(); }
    CHECK(!memcmp(same, chip.ram, 1024));
    oled_draw("CARD 3", "6000"); send_all(); CHECK(!memcmp(good, chip.ram, 1024));
}

/* The same picture once more, without drawing it: for a screen that lost its power and that nobody has told anything new. */
static void test_again(void) {
    uint8_t good[1024], other[1024];
    connect(0x3C); oled_draw("CARD 3", "6000"); send_all(); memcpy(good, chip.ram, 1024);
    uint32_t want = dots(0, 64);
    /* It is dark after a loose contact, and stays dark. Then the whole picture comes back, with the setup. */
    chip_off(); CHECK(oled_step() == 0); CHECK(dots(0, 64) == 0);
    transfers = 0; oled_again(); CHECK(transfers == 0);   /* this never touches the bus either */
    CHECK(send_all() == 67); CHECK(!memcmp(good, chip.ram, 1024)); CHECK(chip.on && chip.pump); CHECK(dots(0, 64) == want);
    CHECK(oled_step() == 0);                              /* once, not for ever */
    /* A screen that is well shows the same picture all the time. */
    oled_again(); do CHECK(dots(0, 64) == want); while (oled_step());
    /* In the middle of a picture, at every place: this one goes to its end first, and doesn't start over. Then comes the other one. */
    for (int at = 1; at < 67; at++) {
        oled_draw("X", "88"); send_all(); memcpy(other, chip.ram, 1024);
        oled_draw("CARD 3", "6000");
        for (int i = 0; i < at; i++) oled_step();
        oled_again();
        for (int i = at; i < 67; i++) CHECK(oled_step() == 1);
        CHECK(!memcmp(good, chip.ram, 1024));             /* 67 pieces in all, and it is complete */
        CHECK(memcmp(good, other, 1024)); CHECK(send_all() == 67); CHECK(!memcmp(good, chip.ram, 1024));
    }
    /* Asked again and again, after every 10 pieces: each picture still gets to its end. */
    chip_off(); for (int i = 0; i < 100; i++) { oled_again(); for (int k = 0; k < 10; k++) oled_step(); }
    CHECK(!memcmp(good, chip.ram, 1024)); CHECK(dots(0, 64) == want); send_all();
    /* A picture that is drawn and not on its way yet isn't lost, and isn't sent twice. */
    oled_draw("X", "88"); oled_again(); CHECK(send_all() == 67); CHECK(!memcmp(other, chip.ram, 1024));
    oled_again(); oled_draw("CARD 3", "6000"); CHECK(send_all() == 67); CHECK(!memcmp(good, chip.ram, 1024));
    /* The contact is lost in the middle, at every place, and comes back: the next time helps. */
    for (int at = 0; at < 67; at++) {
        oled_again(); for (int i = 0; i < at; i++) oled_step();
        chip.there = 0; send_all(); CHECK(oled_step() == 0);
        chip.there = 1; chip_off(); oled_again(); send_all(); CHECK(!memcmp(good, chip.ram, 1024)); CHECK(dots(0, 64) == want);
    }
    /* Without a screen it costs two short attempts, and with a stuck bus no more than a new picture. */
    chip.there = 0; oled_again(); send_all();
    us = transfers = 0; oled_again(); for (int i = 0; i < 1000; i++) oled_step();
    CHECK(transfers == 2); CHECK(us < 300);
    chip.hangs = 1; us = transfers = 0; oled_again(); for (int i = 0; i < 1000; i++) oled_step();
    CHECK(transfers == 2); CHECK(us < 5000);
    chip.hangs = 0; connect(0x3C); oled_again(); send_all(); CHECK(dots(0, 64) == want);
}

static void pictures(void) {
    static const char *text[][2] = {
        { "TEAMGROUP", "6000" }, { "CARD 3 OF 6", "HEALTHY" }, { "BLOCK 2", "BROKEN" }, { "F-RAM SUPPLY", "1.80 V" },
        { " !\"#$%&'()*+,-./01234", "56789:;<=>?@ABCDEFGHI" }, { "JKLMNOPQRSTUVWXYZ[\\]^", "_`abcdefghijklmnopqrs" }, { "tuvwxyz{|}~\x7f", "gjpqy" },
    };
    connect(0x3C);
    for (int i = 0; i < (int)(sizeof text / sizeof *text); i++) { oled_draw(text[i][0], text[i][1]); send_all(); picture(i + 1); }
}

int main(int n, char **arg) {
    if (n == 3) { connect(0x3C); oled_draw(arg[1], arg[2]); send_all(); show(); return 0; }
    test_picture();
    test_letters();
    test_length();
    test_missing();
    test_trouble();
    test_again();
    if (n == 2) pictures();
    printf("oled: %d checks, %d failed\n", checks, failed);
    return failed != 0;
}
