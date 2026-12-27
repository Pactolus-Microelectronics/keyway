/* Keyway: a repair tool for the ID card of a RAM stick.
   One text line comes in over USART2, one JSON line goes out. Lines that start
   with ~ show the work: every F-RAM access, checksum, light and tone. */
#include "board.h"
#include "keyway.h"
#include "cards.h"

#define SLOT(n) ((uint32_t)(n) * 1024u)
enum { MADE = 7, STICK = 8, LOG = 9 };

static uint8_t card[1024], text[2048], from[320];
static char file[2048]; /* the Open Fast Profile file, line by line */
static uint32_t repairs, file_len;

/* ---- output ---- */
static void put(const char *s) { while (*s) uart_put(*s++); }
static void num(uint32_t v) { char b[11]; int i = 10; b[10] = 0; do b[--i] = (char)('0' + v % 10); while (v /= 10); put(b + i); }
static void hex(uint32_t v, int digits) { while (digits--) uart_put("0123456789ABCDEF"[v >> 4 * digits & 15]); }

/* ---- F-RAM, with a trace line for every access ---- */
static void load(uint32_t at, uint8_t *to, uint32_t n) { fram_read(at, to, n); put("~fram r "); hex(at, 6); uart_put(' '); num(n); put("\n"); }
static void save(uint32_t at, const uint8_t *from, uint32_t n) { fram_write(at, from, n); put("~fram w "); hex(at, 6); uart_put(' '); num(n); put("\n"); }

/* ---- input ---- */
static int word(const char **p, const char *w) {
    const char *s = *p;
    while (*w) if (*s++ != *w++) return 0;
    if (*s && *s != ' ') return 0;
    *p = *s ? s + 1 : s;
    return 1;
}
static uint32_t number(const char **p, int base) {
    uint32_t v = 0;
    for (;; ++*p) {
        char c = **p;
        int d = c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : 99;
        if (d >= base) break;
        v = v * (uint32_t)base + (uint32_t)d;
    }
    if (**p == ' ') ++*p;
    return v;
}

/* ---- the acts ---- */
static void check(void) {
    static const uint16_t note[4] = { 523, 659, 784, 1047 };
    uint16_t k[8];
    load(SLOT(STICK), card, 1024);
    uint32_t ok = kw_check(card, k);
    for (int i = 0; i < 4; i++) {
        put("~crc "); num((uint32_t)i); uart_put(' '); hex(k[2 * i], 4); uart_put(' '); hex(k[2 * i + 1], 4); put("\n");
        lights(ok & ((2u << i) - 1)); tone(ok >> i & 1 ? note[i] : 110);
        put("~light "); num((uint32_t)i); put(ok >> i & 1 ? " 1\n~tone " : " 0\n~tone "); num(ok >> i & 1 ? note[i] : 110); put("\n");
    }
    put("{\"r\":\"check\",\"ok\":"); num(ok); put(",\"calc\":[");
    for (int i = 0; i < 4; i++) { put(i ? ",\"" : "\""); hex(k[2 * i], 4); uart_put('"'); }
    put("],\"kept\":[");
    for (int i = 0; i < 4; i++) { put(i ? ",\"" : "\""); hex(k[2 * i + 1], 4); uart_put('"'); }
    put("]}\n");
}
static void heal(void) {
    load(SLOT(STICK), card, 1024);
    uint32_t r = kw_heal(card);
    if (r >> 4 & 15) {
        uint8_t line[4] = { (uint8_t)(r & 15), (uint8_t)(r >> 4 & 15), (uint8_t)(r >> 8 & 15), 1 };
        save(SLOT(STICK) + 640, card + 640, 320);
        save(SLOT(LOG) + repairs % 256 * 4, line, 4);
        repairs++;
    }
    put("{\"r\":\"heal\",\"broken\":"); num(r & 15); put(",\"healed\":"); num(r >> 4 & 15);
    put(",\"left\":"); num(r >> 8 & 15); put(",\"names\":"); num(r >> 12 & 1); put(",\"repairs\":"); num(repairs); put("}\n");
}
/* src: a new file. src LINE: one more line. */
static void source(const char *p) {
    uint32_t n = file_len;
    if (!*p) n = 0;
    else {
        while (*p && n < sizeof file - 1) file[n++] = *p++;
        if (*p) { put("{\"r\":\"err\",\"m\":\"the file is too long for the board\"}\n"); return; }
        file[n++] = '\n';
    }
    file_len = n;
    put("{\"r\":\"src\",\"n\":"); num(n); put("}\n");
}
/* write: the file goes on the stick. make: it goes on a new, unbranded card. */
static void build(int fresh) {
    uint32_t err = 0;
    load(fresh ? SLOT(1) : SLOT(STICK), card, 1024);
    if (fresh) err = kw_unbrand(card, (const uint8_t *)"KEYWAY-DEMO", 11);
    if (!err) err = kw_write(card, file, file_len, from);
    if (!err) {
        if (fresh) save(SLOT(MADE), card, 1024);
        save(SLOT(STICK), card, 1024);
    }
    put(fresh ? "{\"r\":\"make\",\"err\":" : "{\"r\":\"write\",\"err\":"); num(err & 255); put(",\"line\":"); num(err >> 8);
    put(",\"from\":\"");
    for (int i = 0; !err && i < 320; i++) uart_put((char)('0' + from[i]));
    put("\"}\n");
}
static void unbuild(void) {
    load(SLOT(STICK), card, 1024);
    uint32_t n = kw_file(card, text, sizeof text);
    put("{\"r\":\"file\",\"text\":\"");
    for (uint32_t i = 0; i < n; i++) {
        if (text[i] == '\n') { put("\\n"); continue; }
        if (text[i] == '"') uart_put('\\');
        uart_put((char)text[i]);
    }
    put("\"}\n");
}
static void run(const char *p) {
    if (word(&p, "hello")) {
        put("{\"r\":\"hello\",\"fw\":\"keyway 0.1\",\"cpu\":\""); hex(*(volatile uint32_t *)0xE000ED00, 8);
        put("\",\"fram\":\""); hex(fram_id(), 8); put("\",\"mv\":"); num(rail_mv()); put(",\"real\":"); put(board_real()); put("}\n");
    } else if (word(&p, "map")) {
        put("{\"r\":\"map\",\"slots\":[");
        for (uint32_t s = 1, some = 0; s <= STICK; s++) {
            uint8_t n[30];
            fram_read(SLOT(s) + 521, n, 30);
            if (!n[0]) continue;
            put(some++ ? ",[" : "["); num(s); put(",\"");
            for (int i = 0; i < 30 && n[i]; i++) if (n[i] != ' ' || (i < 29 && n[i + 1] > ' ')) uart_put((char)n[i]);
            put("\"]");
        }
        put("]}\n");
    } else if (word(&p, "dump")) {
        uint32_t s = number(&p, 10) & 15;
        load(SLOT(s), card, 1024);
        put("{\"r\":\"dump\",\"s\":"); num(s); put(",\"hex\":\"");
        for (int i = 0; i < 1024; i++) hex(card[i], 2);
        put("\"}\n");
    } else if (word(&p, "plug")) {
        uint32_t s = number(&p, 10) & 15;
        load(SLOT(s), card, 1024);
        save(SLOT(STICK), card, 1024);
        put("{\"r\":\"plug\",\"s\":"); num(s); put("}\n");
    } else if (word(&p, "read")) {
        load(SLOT(STICK), card, 1024);
        uint32_t n = kw_read(card, text, 1400);
        put("{\"r\":\"read\",\"text\":\"");
        for (uint32_t i = 0; i < n; i++) if (text[i] == '\n') put("\\n"); else uart_put(text[i] == '"' || text[i] == '\\' || text[i] < 32 || text[i] > 126 ? '?' : (char)text[i]);
        put("\"}\n");
    } else if (word(&p, "check")) check();
    else if (word(&p, "heal")) heal();
    else if (word(&p, "src")) source(p);
    else if (word(&p, "write")) build(0);
    else if (word(&p, "make")) build(1);
    else if (word(&p, "file")) unbuild();
    else if (word(&p, "poke")) {
        uint32_t a = number(&p, 10);
        uint8_t v = (uint8_t)number(&p, 16), was;
        if (a < 640 || a > 959) { put("{\"r\":\"err\",\"m\":\"poke works on bytes 640 to 959\"}\n"); return; }
        fram_read(SLOT(STICK) + a, &was, 1);
        save(SLOT(STICK) + a, &v, 1);
        put("{\"r\":\"poke\",\"a\":"); num(a); put(",\"was\":\""); hex(was, 2); put("\",\"now\":\""); hex(v, 2); put("\"}\n");
    } else put("{\"r\":\"err\",\"m\":\"unknown command\"}\n");
}
int main(void) {
    static char line[480];
    board_init();
    uart_init();
    for (uint32_t i = 0; i < CARDS; i++) fram_write(SLOT(i + 1), cards[i], 1024);
    fram_write(SLOT(STICK), cards[0], 1024);
    put("{\"r\":\"boot\"}\n");
    for (;;) if (!uart_line(line, sizeof line)) board_idle(); else {
        uint32_t before = uart_interrupts;
        run(line);
        put("~irq "); num(before); put("\n");
        uart_interrupts -= before;
    }
}
