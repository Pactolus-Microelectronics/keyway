/* Keyway: a repair tool for the ID card of a RAM stick.
   One text line comes in over USART2, one JSON line goes out. Lines that start
   with ~ show the work: every F-RAM access, checksum and light. One of them
   belongs to no command, and comes without a question: ~high, see main(). */
#include "board.h"
#include "rail.h"
#include "keyway.h"
#include "cards.h"

#ifndef CPUID                  /* tests/main_test.c has its own */
#define CPUID (*(volatile uint32_t *)0xE000ED00)
#endif
#define SLOT(n) ((uint32_t)(n) * 1024u)
enum { MADE = 7, STICK = 8, LOG = 9, SECOND = 13, TEST = 14 };
static const char OWN[] = "KEYWAY-DEMO";   /* the model name of every card that make writes */
enum { NAME = 521, UNFINISHED = 1 };   /* the first letter of a card's name, and what stands there while a new card is on its way */
_Static_assert(CARDS < MADE, "the cards would reach the place of the new card");

static uint8_t card[1024], text[2048], from[320];
static char file[2048]; /* the Open Fast Profile file, line by line */
static uint32_t repairs, file_len;
static uint32_t plugged = 1;   /* the place that was copied to the stick last */
static int news = 1;           /* the screen needs a new picture */
static int anew;               /* this start has written everything anew: a card that was made before is gone */

/* ---- output ---- */
/* A whole card takes 0.2 s on its way to the laptop. In that time too, somebody must look after the F-RAM's supply. */
static void letter(char c) { uart_put(c); fram_idle(); }
static void put(const char *s) { while (*s) letter(*s++); }
static void num(uint32_t v) { char b[11]; int i = 10; b[10] = 0; do b[--i] = (char)('0' + v % 10); while (v /= 10); put(b + i); }
static void hex(uint32_t v, int digits) { while (digits--) letter("0123456789ABCDEF"[v >> 4 * digits & 15]); }

/* ---- F-RAM, with a trace line for every access ---- */
static int fram_was;           /* was it in use at the end of the start, or at the last access that the laptop has heard of? */
static void trace(const char *what, uint32_t at, uint32_t n) {
    int is = fram_real();
    if (fram_was && !is) put("~fram lost\n"); /* once: from here on, normal memory stands in for it */
    fram_was = is;
    put(what); hex(at, 6); letter(' '); num(n); put("\n");
}
static void load(uint32_t at, uint8_t *to, uint32_t n) { fram_read(at, to, n); trace("~fram r ", at, n); }
static void save(uint32_t at, const uint8_t *from, uint32_t n) { fram_write(at, from, n); trace("~fram w ", at, n); }

/* The new card goes to its place. It's on the stick already. Without power in the middle of this, half a card
   would stay there for ever. So the first letter of its name is UNFINISHED until the rest has arrived, and a
   start that finds that copies the stick again. */
static void keep_new_card(void) {
    uint8_t first = card[NAME], mark = UNFINISHED;
    save(SLOT(MADE) + NAME, &mark, 1);
    card[NAME] = mark;
    save(SLOT(MADE), card, 1024);
    card[NAME] = first;
    save(SLOT(MADE) + NAME, &first, 1);
}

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
    uint16_t k[8];
    load(SLOT(STICK), card, 1024);
    uint32_t ok = kw_check(card, k);
    for (int i = 0; i < 4; i++) {
        put("~crc "); num((uint32_t)i); letter(' '); hex(k[2 * i], 4); letter(' '); hex(k[2 * i + 1], 4); put("\n");
        lights(ok & ((2u << i) - 1));
        put("~light "); num((uint32_t)i); put(ok >> i & 1 ? " 1\n" : " 0\n");
    }
    news = 1;
    put("{\"r\":\"check\",\"ok\":"); num(ok); put(",\"calc\":[");
    for (int i = 0; i < 4; i++) { put(i ? ",\"" : "\""); hex(k[2 * i], 4); letter('"'); }
    put("],\"kept\":[");
    for (int i = 0; i < 4; i++) { put(i ? ",\"" : "\""); hex(k[2 * i + 1], 4); letter('"'); }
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
        news = 1;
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
    if (fresh) err = kw_unbrand(card, (const uint8_t *)OWN, sizeof OWN - 1);
    if (!err) err = kw_write(card, file, file_len, from);
    if (!err) {
        save(SLOT(STICK), card, 1024);
        if (fresh) keep_new_card();
        news = 1;
    }
    put(fresh ? "{\"r\":\"make\",\"err\":" : "{\"r\":\"write\",\"err\":"); num(err & 255); put(",\"line\":"); num(err >> 8);
    /* fram.c reads back what it writes. So 1 means: the whole card is in the F-RAM, and stays without power. */
    put(",\"stays\":"); num(!err && fram_real()); put(",\"from\":\"");
    for (int i = 0; !err && i < 320; i++) letter((char)('0' + from[i]));
    put("\"}\n");
}
static void unbuild(void) {
    load(SLOT(STICK), card, 1024);
    uint32_t n = kw_file(card, text, sizeof text);
    put("{\"r\":\"file\",\"text\":\"");
    for (uint32_t i = 0; i < n; i++) {
        if (text[i] == '\n') { put("\\n"); continue; }
        if (text[i] == '"') letter('\\');
        letter((char)text[i]);
    }
    put("\"}\n");
}
/* The F-RAM has two locks (fram.c), and "hello" shows both: "mv" is what the board measures now, and
   "typed" is what a person has measured and typed at the build. 0: nobody did.
   "max" is the highest voltage that the board has measured since its start, this measurement included. */
#ifndef FRAM_HAND_MV
#define FRAM_HAND_MV 0
#endif
static void run(const char *p) {
    if (word(&p, "hello")) {
        put("{\"r\":\"hello\",\"fw\":\"keyway 0.1\",\"cpu\":\""); hex(CPUID, 8);
        put("\",\"fram\":\""); hex(fram_id(), 8); put("\",\"mv\":"); num(rail_mv());
        put(",\"max\":"); num(rail_max()); put(",\"typed\":"); num(FRAM_HAND_MV);
        put(",\"new\":"); num((uint32_t)anew); put(",\"real\":"); put(board_real()); put("}\n");
    } else if (word(&p, "map")) {
        put("{\"r\":\"map\",\"slots\":[");
        for (uint32_t s = 1, some = 0; s <= STICK; s++) {
            uint8_t n[30];
            fram_read(SLOT(s) + NAME, n, 30);
            if (!n[0]) continue;
            put(some++ ? ",[" : "["); num(s); put(",\"");
            int end = 0;                                          /* the name without the spaces at its end */
            for (int i = 0; i < 30 && n[i]; i++) if (n[i] != ' ') end = i + 1;
            for (int i = 0; i < end; i++) letter(n[i] < 32 || n[i] > 126 || n[i] == '"' || n[i] == '\\' ? '?' : (char)n[i]);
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
        plugged = s;
        news = 1;
        put("{\"r\":\"plug\",\"s\":"); num(s); put("}\n");
    } else if (word(&p, "read")) {
        load(SLOT(STICK), card, 1024);
        uint32_t n = kw_read(card, text, 1400);
        put("{\"r\":\"read\",\"text\":\"");
        for (uint32_t i = 0; i < n; i++) if (text[i] == '\n') put("\\n"); else letter(text[i] == '"' || text[i] == '\\' || text[i] < 32 || text[i] > 126 ? '?' : (char)text[i]);
        put("\"}\n");
    } else if (word(&p, "check")) check();
    else if (word(&p, "heal")) heal();
    else if (word(&p, "src")) source(p);
    else if (word(&p, "write")) build(0);
    else if (word(&p, "make")) build(1);
    else if (word(&p, "file")) unbuild();
    else if (word(&p, "test")) { board_test(); put("{\"r\":\"test\",\"seconds\":20}\n"); }
    else if (word(&p, "poke")) {
        uint32_t a = number(&p, 10);
        uint8_t v = (uint8_t)number(&p, 16), was;
        /* XMP and EXPO, and the 32 bytes of the OFP profile behind them (CARD.md). The maker's data comes after that. */
        if (a < 640 || a > 991) { put("{\"r\":\"err\",\"m\":\"poke works on bytes 640 to 991\"}\n"); return; }
        fram_read(SLOT(STICK) + a, &was, 1);
        save(SLOT(STICK) + a, &v, 1);
        put("{\"r\":\"poke\",\"a\":"); num(a); put(",\"was\":\""); hex(was, 2); put("\",\"now\":\""); hex(v, 2); put("\"}\n");
    } else put("{\"r\":\"err\",\"m\":\"unknown command\"}\n");
}

/* ---- the blue button ---- */
/* Runs a command as if the laptop had sent it. The line ~press tells the laptop that everything up
   to the next JSON line belongs to the button, and isn't the answer to its own command. */
static void press(const char *command) { put("~press "); put(command); put("\n"); run(command); }
/* Damage that heal can repair: the CAS latency in XMP, or the one in EXPO. Some cards hold only one
   of the two formats, and a block without a twin can't be healed. So we try it on a copy first. */
static void press_break(void) {
    static char command[2][12] = { "poke 717 00", "poke 848 00" };
    static const uint16_t at[2] = { 717, 848 };
    int i = 0;
    for (; i < 2; i++) {
        fram_read(SLOT(STICK), card, 1024);
        uint8_t v = card[at[i]] = (uint8_t)~card[at[i]];
        command[i][9] = "0123456789ABCDEF"[v >> 4];
        command[i][10] = "0123456789ABCDEF"[v & 15];
        if (!(kw_heal(card) >> 8 & 15)) break;
    }
    press(command[i % 2]);                    /* neither can be healed: the first one, and a short press brings the next card */
}
/* Short: the next card. Long: break this one, or heal it if it is broken. Then the lights show how it is. */
static void pressed(int is_long) {
    static char command[] = "plug 0";
    uint16_t k[8];
    if (!is_long) { command[5] = (char)('1' + (plugged < CARDS ? plugged : 0)); press(command); }
    else {
        fram_read(SLOT(STICK), card, 1024);
        if (kw_check(card, k) == 15) press_break(); else press("heal");
    }
    press("check");
}

/* ---- the small screen ---- */
/* A small line and a large one. Up to four large letters can be read from three metres. */
static char small[17], large[17];
static void copy(char *to, const char *what) { int i = 0; for (; i < 16 && what[i]; i++) to[i] = what[i]; to[i] = 0; }
static int starts(const uint8_t *p, const char *with) { while (*with) if (*p++ != (uint8_t)*with++) return 0; return 1; }
static void show(void) {
    static const char *const block[4] = { "XMP", "P1", "P2", "EXPO" };
    static const char speed[] = "\nspeed = ";
    static const char name[] = "\nname = \"";
    uint16_t k[8];
    uint32_t mv = rail_mv();
    fram_read(SLOT(STICK), card, 1024);
    uint32_t ok = kw_check(card, k), i = 0;
    int wrong = mv < RAIL_MIN || mv > RAIL_MAX;
    if (wrong && FRAM_HAND_MV > 0) {           /* somebody uses the F-RAM. The number can come from a bad contact, so say what to do */
        copy(small, mv > RAIL_MAX ? "SWITCH OFF" : "SUPPLY?");
        copy(large, mv > RAIL_MAX ? "1.8 V" : "MEASURE");
    } else if (mv && wrong) {
        char digits[11];
        i = 10; digits[10] = 0;
        do digits[--i] = (char)('0' + mv % 10); while (mv /= 10);
        copy(small, "SUPPLY mV");
        copy(large, digits + i);
    } else if (ok != 15) {
        while (ok >> i & 1) i++;
        copy(small, "BROKEN");
        copy(large, block[i]);
    } else {
        /* The speed of the first profile, from the file that this card becomes. */
        uint32_t n = (uint32_t)kw_file(card, text, sizeof text), d = 0;
        while (i + sizeof speed <= n && !starts(text + i, speed)) i++;
        copy(large, "OK");
        for (i += sizeof speed - 1; i < n && d < 5 && text[i] >= '0' && text[i] <= '9'; i++) { large[d++] = (char)text[i]; large[d] = 0; }
        if (d && starts(card + NAME, OWN)) {   /* a card from make: large the typed name, small the speed */
            copy(small, "DDR5-");
            copy(small + 5, large);
            for (i = 0; i + sizeof name <= n && !starts(text + i, name); i++) { }
            for (i += sizeof name - 1, d = 0; i < n && d < 16 && text[i] != '"'; i++) { large[d++] = (char)text[i]; large[d] = 0; }
        } else {                               /* a library card: its model name, without the spaces behind it */
            for (i = d = 0; i < 16; i++) if ((small[i] = (char)card[NAME + i]) != ' ' && small[i]) d = i + 1;
            small[d] = 0;
        }
    }
    screen(small, large);
}

/* ---- the start ---- */
/* The F-RAM keeps the cards without power, so they are written only once. A mark says that they are all
   there. It is erased first and written last: a cable that is pulled in between leaves no mark, and the
   next start begins again. The button, held at power-up, asks for that too.
   A mark that we only fail to read must never cost a card. So there are two marks, far apart, because one
   wrong address bit can write over one of them. We look at each three times, 10 ms apart, because a wire can
   be loose for a moment. And before we erase anything, the line must carry every possible byte. */
static void start(void) {
    static const uint8_t mark[8] = { 'K', 'E', 'Y', 'W', 'A', 'Y', '1', CARDS }, nothing[1024];
    uint8_t m[8];
    int there = 0;
    for (int look = 0; look < 6 && !there; look++) {
        uint32_t t = millis();
        for (volatile uint32_t n = 50000; look && n && millis() - t < 10; n--) { }   /* a limit, because the emulator has no clock */
        fram_read(look & 1 ? SLOT(SECOND) : 0, m, 8);
        there = 1;
        for (int i = 0; i < 8; i++) there &= m[i] == mark[i];
    }
    if (!there || button_held()) {
        for (int i = 0; i < 256; i++) card[i] = (uint8_t)i;
        fram_write(SLOT(TEST), card, 256);         /* on a bad line, fram.c gives the F-RAM up here, and the cards in it stay */
        fram_write(SLOT(SECOND), nothing, 8);
        fram_write(0, nothing, 1024);
        for (uint32_t s = 1; s <= LOG; s++) fram_write(SLOT(s), s <= CARDS ? cards[s - 1] : s == STICK ? cards[0] : nothing, 1024);
        fram_write(0, mark, 8);
        fram_write(SLOT(SECOND), mark, 8);
        anew = 1;
    }
    fram_read(SLOT(MADE) + NAME, m, 1);
    if (m[0] == UNFINISHED) {                  /* the power went away in the middle of make */
        fram_read(SLOT(STICK), card, 1024);
        keep_new_card();
    }
    fram_read(SLOT(LOG), card, 1024);
    while (repairs < 256 && card[repairs * 4 + 3] == 1) repairs++;
    fram_was = fram_real();                    /* "hello" can call it real from now on, so the laptop must hear when it goes */
}
int main(void) {
    static char line[480];
    int again = 0, warned = 0;
    uint32_t last = 0;
    board_init();
    uart_init();
    start();
    put("{\"r\":\"boot\"}\n");
    for (;;) {
        int how;
        if (news) { news = 0; show(); }
        if (!again && millis() >= 1000) { again = 1; screen(small, large); }   /* a screen may wake up later than we do */
        if (uart_line(line, sizeof line)) {
            uint32_t before = uart_interrupts;
            run(line);
            put("~irq "); num(before); put("\n");
            uart_interrupts -= before;
        } else if ((how = button())) pressed(how == 2);
        else {
            board_idle();
            /* The F-RAM's supply was too high. The laptop's next question can come too late: the black button makes us forget
               it. So we say it at once, and again every second until that button. Only here, between two commands, so it's
               never inside an answer. Without a typed voltage nobody uses the F-RAM, and the compiler leaves this out. */
            if (FRAM_HAND_MV > 0 && rail_max() > RAIL_MAX && (!warned || millis() - last >= 1000)) {
                warned = 1;
                last = millis();
                put("~high "); num(rail_max()); put("\n");
            }
        }
    }
}
