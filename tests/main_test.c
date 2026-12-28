/* What happens in main.c when somebody pulls the cable or presses the blue button?
   The real main.c runs here on a laptop. The board around it is made of memory, and
   the power can fail after any single byte that goes to the F-RAM.

   gcc -std=c11 -g -O1 -Wall -Wextra -Werror -Ifirmware tests/main_test.c -o main_test
   It needs firmware/cards.h: run build.sh once. */
#include <setjmp.h>
#include <stdio.h>
#include <string.h>
#define CPUID 0x410FC241u
static unsigned typed_mv;             /* what a person has typed at the build. Here the tests can change it */
#define FRAM_HAND_MV typed_mv
#define main firmware
#include "../firmware/main.c"
#undef main

static long checks, failed;
#define CHECK(x) do { checks++; if (!(x) && failed++ < 10) printf("line %d: %s\n", __LINE__, #x); } while (0)

/* ---- the board ---- */
enum { SIZE = 16 * 1024, FOREVER = 1 << 30 };
static uint8_t fram[SIZE], good[SIZE], old[SIZE];
static long power, written;           /* bytes until the power fails; bytes that arrived */
static int held, idle;
static uint32_t lies;                 /* bit n: the n-th read after power-up arrives with one wrong bit */
static int reads, bad_line, gone;     /* bad_line: a 0 after three 1s always arrives as a 1. gone: fram.c noticed, and uses normal memory */
static const char *lines[8];          /* what the laptop sends. "...": a pause, in which the first two letters of the next line arrive */
static int presses[8], next_line, next_press;
static char said[1 << 16], top[32], big[32];
static uint32_t said_n, light, mv, most, now;     /* most: the highest voltage that somebody has measured since the start */
static uint32_t begin, nap = 600, early;          /* what the clock says at power-up; how long one board_idle() takes, in ms; letters that came in the pause */
static int naps = 12, high_nap;       /* so many times board_idle(), then the test is over; in this one it measures 2,600 mV, and later all is well again */
static jmp_buf off;
volatile uint32_t uart_interrupts;

void board_init(void) { }
const char *board_real(void) { return "[]"; }
uint32_t fram_id(void) { return 0; }
static int plugged_in = 1;            /* is there a real F-RAM at all? */
static int goes_line;                 /* the F-RAM drops out while nobody uses it, just before the laptop's n-th line */
static int goes_start;                /* or already in the start, before its first read */
static long looks;                    /* how often somebody looked after its supply */
int fram_real(void) { return plugged_in && !gone; }
static int high_line;                 /* while the laptop's n-th line is answered, fram_idle() measures 2,600 mV, and later all is well again */
void fram_idle(void) { looks++; if (high_line && next_line == high_line) most = 2600; }
void fram_read(uint32_t at, uint8_t *to, uint32_t n) { if (goes_start) gone = 1; memcpy(to, fram + at, n); if (reads < 32 && lies >> reads++ & 1) to[0] ^= 4; }
static uint8_t arrives(uint8_t b) { for (int i = 4; bad_line && i >= 0; i--) if ((b >> i & 15) == 14) b |= (uint8_t)(1 << i); return b; }
static int goes_at;                   /* the F-RAM drops out at this write, counted from the start: 1 is the first. 0: never */
static int writes;
void fram_write(uint32_t at, const uint8_t *data, uint32_t n) {
    int wrong = 0;
    if (++writes == goes_at) gone = 1;
    if (gone) return;
    while (n--) { if (!power) longjmp(off, 1); power--; written++; fram[at] = arrives(*data); wrong |= fram[at++] != *data++; }
    gone = wrong;                                                         /* fram.c reads everything back */
}
void lights(uint32_t mask) { light = mask; }
uint32_t millis(void) { return now; }
int button(void) { return next_press < 8 ? presses[next_press++] : 0; }
int button_held(void) { return held; }
static uint32_t rises;                /* the supply climbs: each measurement shows so many mV more */
uint32_t rail_mv(void) { mv += rises; if (mv > most) most = mv; return mv; }
uint32_t rail_max(void) { return most; }
void screen(const char *a, const char *b) { snprintf(top, sizeof top, "%s", a); snprintf(big, sizeof big, "%s", b); }
void board_idle(void) { now += nap; if (++idle > naps) longjmp(off, 2); if (idle == high_nap) most = 2600; }
void board_test(void) { }
void uart_init(void) { }
void uart_put(char c) { if (said_n < sizeof said - 1) said[said_n++] = c; said[said_n] = 0; }
int uart_line(char *to, int cap) {
    if (next_line == 8 || !lines[next_line]) return 0;
    if (!strcmp(lines[next_line], "...")) { next_line++; uart_interrupts += early = 2; return 0; }
    snprintf(to, (size_t)cap, "%s", lines[next_line++]);
    uart_interrupts += (uint32_t)strlen(to) + 1 - early; early = 0;       /* one for each letter, and one for the line end */
    if (next_line == goes_line) gone = 1;
    return 1;
}

/* ---- the Rust core, as simple as the test needs it ---- */
static uint8_t whole[1024];           /* the healthy card that heal brings back */
static uint32_t no_twin;              /* blocks that have no other format to heal from */
static const uint16_t block[4][2] = { { 640, 64 }, { 704, 64 }, { 768, 64 }, { 832, 128 } };
uint32_t kw_check(const uint8_t *c, uint16_t out[8]) {
    uint32_t ok = 0;
    for (int i = 0; i < 4; i++) {
        uint16_t crc = 0;
        int end = block[i][0] + block[i][1] - 2;
        for (int j = block[i][0]; j < end; j++) {
            crc ^= (uint16_t)(c[j] << 8);
            for (int b = 0; b < 8; b++) crc = (uint16_t)(crc & 0x8000 ? crc << 1 ^ 0x1021 : crc << 1);
        }
        out[2 * i] = crc; out[2 * i + 1] = (uint16_t)(c[end] | c[end + 1] << 8);
        ok |= (uint32_t)(out[2 * i] == out[2 * i + 1]) << i;
    }
    return ok;
}
uint32_t kw_heal(uint8_t *c) {
    uint16_t k[8];
    uint32_t broken = ~kw_check(c, k) & 15, left = broken & no_twin;
    for (int i = 0; i < 4; i++) if ((broken & ~left) >> i & 1) memcpy(c + block[i][0], whole + block[i][0], block[i][1]);
    return broken | (broken & ~left) << 4 | left << 8;
}
static const char *typed = "speed = 1";   /* the name of the card's first profile. 0: it has none */
static const char *fast = "speed = 6000\n";
size_t kw_file(const uint8_t *c, uint8_t *out, size_t cap) {
    char name[40] = "";
    (void)c;
    if (typed) snprintf(name, sizeof name, "name = \"%s\"\n", typed);
    return (size_t)snprintf((char *)out, cap, "ofp = \"0.1\"\n\n[[profile]]\n%s%scl = 38\n", name, fast);
}
size_t kw_read(const uint8_t *c, uint8_t *out, size_t cap) { (void)c; (void)out; (void)cap; return 0; }
static uint32_t refuse;               /* the answer of the core to a file that it doesn't like */
uint32_t kw_write(uint8_t *c, const char *t, size_t n, uint8_t from_[320]) { (void)t; (void)n; if (refuse) return refuse; memset(from_, 1, 320); c[100] = 77; return 0; }
uint32_t kw_unbrand(uint8_t *c, const uint8_t *name, size_t n) { memset(c + 521, 0, 30); memcpy(c + 521, name, n); return 0; }

/* Power on. Runs until the power fails (1) or until there is nothing left to do (2). */
static int start_up(long bytes) {
    power = bytes; written = 0; reads = gone = writes = 0; looks = 0; idle = 0; now = begin; uart_interrupts = early = 0; next_line = next_press = 0; said_n = 0; said[0] = 0; top[0] = big[0] = 0; most = 0;
    repairs = 0; file_len = 0; plugged = 1; news = 1; anew = fram_was = 0;                     /* the RAM of a chip that just got power */
    int how = setjmp(off);
    if (!how) firmware();
    return how;
}
static void laptop(const char *a, const char *b, const char *c) { memset(lines, 0, sizeof lines); lines[0] = a; lines[1] = a ? b : 0; lines[2] = b ? c : 0; }
static void press_on(int a, int b, int c) { memset(presses, 0, sizeof presses); presses[0] = a; presses[1] = b; presses[2] = c; }
static void noise(uint32_t seed) { for (int i = 0; i < SIZE; i++) { seed = seed * 1103515245 + 12345; fram[i] = (uint8_t)(seed >> 16); } }
static int times(const char *what) { int n = 0; for (const char *p = said; (p = strstr(p, what)); p++) n++; return n; }
/* Every line ~high stands between two commands: right behind the boot line, the end of an answer, the button's work or another ~high. */
static int high_outside(void) {
    const char *before = "";
    for (char *p = said; *p; before = p, p = strchr(p, '\n') + 1)
        if (!strncmp(p, "~high ", 6) && strncmp(before, "{\"r\":\"boot\"}", 12) && strncmp(before, "~irq ", 5) && strncmp(before, "~high ", 6) && strncmp(before, "{\"r\":\"check\"", 12)) return 0;
    return 1;
}

int main(void) {
    CHECK(anew == 0);                                             /* like the start code of the board, start_up() sets it to 0 */
    /* What the F-RAM holds after the first start: the mark, the cards, the first one on the stick, and nothing else. */
    memcpy(good, "KEYWAY1", 7); good[7] = CARDS;
    memcpy(good + 1024, cards, sizeof cards);
    memcpy(good + SLOT(STICK), cards[0], 1024);
    enum { USED = 10 * 1024, BEFORE = 256 + 8 };                  /* the test pattern and the second mark come before the first one */

    for (int was = 0; was < 3; was++) {                           /* a new F-RAM can hold anything */
        if (was < 2) memset(fram, was ? 0xFF : 0, SIZE); else noise(7);
        CHECK(start_up(FOREVER) == 2);
        CHECK(!memcmp(fram, good, USED) && !memcmp(fram + SLOT(SECOND), good, 8));
    }

    /* A second start changes nothing, and writes nothing. */
    CHECK(start_up(FOREVER) == 2 && written == 0 && !memcmp(fram, good, USED));

    /* A card made on stage survives, and so does the list of repairs. */
    laptop("make", 0, 0); CHECK(start_up(FOREVER) == 2);
    CHECK(!strcmp((char *)fram + SLOT(MADE) + 521, "KEYWAY-DEMO") && fram[SLOT(STICK) + 100] == 77);
    memcpy(whole, fram + SLOT(STICK), 1024);
    laptop("poke 850 00", "heal", 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "\"repairs\":1}"));
    memcpy(old, fram, SIZE);
    laptop(0, 0, 0); CHECK(start_up(FOREVER) == 2 && written == 0 && !memcmp(fram, old, SIZE));
    laptop("poke 850 00", "heal", 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "\"repairs\":2}"));
    CHECK(fram[SLOT(LOG) + 3] == 1 && fram[SLOT(LOG) + 7] == 1 && fram[SLOT(LOG) + 11] == 0);

    /* The button held at power-up brings the first cards back. So does a firmware with another number of cards. */
    laptop(0, 0, 0);
    held = 1; CHECK(start_up(FOREVER) == 2 && !memcmp(fram, good, USED)); held = 0;
    fram[7]++; fram[SLOT(SECOND) + 7]++; fram[2000]++; CHECK(start_up(FOREVER) == 2 && !memcmp(fram, good, USED));

    /* A loose wire while the mark is read must not cost a card. fram.c reads twice, but a wire that is loose for
       0.1 ms spoils both. So: any one or two of the first reads are wrong. */
    memcpy(old, fram, SIZE); memset(old + SLOT(MADE), 0xA5, 1024);
    for (int a = 0; a < 6; a++) for (int b = a; b < 6; b++) {
        memcpy(fram, old, SIZE); lies = 1u << a | 1u << b;
        CHECK(start_up(FOREVER) == 2 && written == 0 && !memcmp(fram, old, SIZE));
    }
    lies = 0;
    /* One wrong address bit writes a card over place 0, where the mark is. The second mark still says that the cards are there. */
    memcpy(fram, old, SIZE); memcpy(fram, cards[0], 1024);
    CHECK(start_up(FOREVER) == 2 && !memcmp(fram + 1024, old + 1024, USED - 1024));
    /* A line that always spoils the same bits: the mark can't be read, and it must not be erased either. */
    memcpy(fram, old, SIZE); lies = ~0u; bad_line = 1; start_up(FOREVER); lies = 0; bad_line = 0;
    CHECK(!memcmp(fram, old, USED));
    CHECK(start_up(FOREVER) == 2 && written == 0 && !memcmp(fram, old, USED));
    memset(fram, 0, SIZE); CHECK(start_up(FOREVER) == 2 && !memcmp(fram, good, USED));

    /* The cable is pulled after any single byte of the start. The next start must put it right. */
    long all = written;
    CHECK(all > 9 * 1024);
    for (long n = 0; n < all; n++) {
        noise((uint32_t)n);
        CHECK(start_up(n) == 1);
        CHECK(start_up(FOREVER) == 2 && !memcmp(fram, good, USED));
    }
    /* The same while the button is held, over cards that were used. */
    memcpy(old, good, SIZE); memset(old + SLOT(MADE), 0xA5, 1024); old[SLOT(LOG) + 3] = 1;
    for (long n = 0; n < all; n++) {
        memcpy(fram, old, SIZE);
        held = 1; CHECK(start_up(n) == 1); held = 0;
        CHECK(start_up(FOREVER) == 2);
        CHECK(!memcmp(fram, n <= BEFORE ? old : good, USED));     /* all of the old ones, or all of the new ones */
    }
    /* The cable is pulled while a card goes on the stick: all other places stay as they were. */
    for (long n = 0; n < 1024; n++) {
        memcpy(fram, good, SIZE);
        laptop("plug 2", 0, 0); CHECK(start_up(n) == 1);
        laptop(0, 0, 0); CHECK(start_up(FOREVER) == 2 && written == 0 && !memcmp(fram, good, SLOT(STICK)));
    }

    /* make says if the new card is safe: 1 only when the F-RAM has all of it. And the first access that finds the F-RAM
       gone says so, once. */
    memcpy(fram, good, SIZE); laptop("make", "map", "dump 7");
    CHECK(start_up(FOREVER) == 2 && strstr(said, "{\"r\":\"make\",\"err\":0,\"line\":0,\"stays\":1,\"from\":\"1") && !strstr(said, "lost"));
    int all_writes = writes;
    CHECK(all_writes > 1);
    for (int n = 1; n <= all_writes; n++) {
        memcpy(fram, good, SIZE); goes_at = n;
        CHECK(start_up(FOREVER) == 2 && strstr(said, "\"stays\":0,") && !strstr(said, "\"stays\":1") && times("~fram lost\n") == 1);
        CHECK(strstr(said, "~fram lost\n") < strstr(said, "{\"r\":\"make\""));
    }
    goes_at = 0;
    /* The supply goes away between the start and the first access that the laptop hears of. "hello" has just called the
       F-RAM real, so the page must hear the news too. */
    for (goes_line = 1; goes_line <= 3; goes_line++) {
        memcpy(fram, good, SIZE); laptop("hello", "map", "dump 1");
        CHECK(start_up(FOREVER) == 2 && times("~fram lost\n") == 1 && strstr(said, "\"r\":\"boot\"") < strstr(said, "~fram lost\n"));
        CHECK(strstr(said, "~fram lost\n~fram r 000400 1024\n"));
    }
    goes_line = 0;
    /* Lost before the start has ended: then "hello" never called it real, and there is no news. */
    memcpy(fram, good, SIZE); goes_start = 1; CHECK(start_up(FOREVER) == 2 && !strstr(said, "lost")); goes_start = 0;
    laptop("make", "map", "dump 7");
    plugged_in = 0; memcpy(fram, good, SIZE);
    CHECK(start_up(FOREVER) == 2 && strstr(said, "\"stays\":0,") && !strstr(said, "lost"));      /* it was never there */
    plugged_in = 1;
    /* A file that the core refuses: nothing was written, so nothing stays. */
    refuse = 6 | 5 << 8; memcpy(fram, good, SIZE);
    CHECK(start_up(FOREVER) == 2 && strstr(said, "\"err\":6,\"line\":5,\"stays\":0,\"from\":\"\"") && !memcmp(fram, good, SIZE));
    refuse = 0;

    /* The cable is pulled after any single byte of make. Place 7 then holds the whole old card or the whole new one,
       and all other places but the stick are as they were. */
    memcpy(old, good, SIZE); memset(old + SLOT(MADE), 0xA5, 1024); memcpy(old + SLOT(MADE) + 521, "OLD", 4);
    memcpy(fram, old, SIZE); laptop("make", 0, 0); CHECK(start_up(FOREVER) == 2);
    long make = written; int olds = 0, news_ = 0, half = 0;
    static uint8_t new[1024], cut[SIZE];
    memcpy(new, fram + SLOT(MADE), 1024);
    CHECK(make >= 2048 && !memcmp(new, fram + SLOT(STICK), 1024));
    for (long n = 0; n < make; n++) {
        memcpy(fram, old, SIZE);
        laptop("make", 0, 0); CHECK(start_up(n) == 1);
        memcpy(cut, fram, SIZE);
        laptop(0, 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "\"boot\""));
        int is_old = !memcmp(fram + SLOT(MADE), old + SLOT(MADE), 1024), is_new = !memcmp(fram + SLOT(MADE), new, 1024);
        CHECK(is_old || is_new); olds += is_old; news_ += is_new;
        CHECK(!memcmp(fram, old, SLOT(MADE)) && !memcmp(fram + SLOT(LOG), old + SLOT(LOG), SIZE - SLOT(LOG)));
        long repair = written; half += repair > 0;
        for (long k = n % 97; k < repair; k += 97) {              /* and once more, in the middle of the repair */
            memcpy(fram, cut, SIZE); CHECK(start_up(k) == 1);
            CHECK(start_up(FOREVER) == 2 && !memcmp(fram + SLOT(MADE), new, 1024));
        }
    }
    CHECK(olds >= 1024 && news_ >= 1024 && half >= 1024);
    CHECK(start_up(FOREVER) == 2 && written == 0);                /* a whole card isn't written again */

    /* hello says if everything was written anew at this start. Then the card that somebody made is gone, and so is the
       repair log: a firmware with another number of cards does that. */
    memcpy(fram, old, SIZE); laptop("hello", 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, ",\"new\":0,\"real\":"));
    fram[7]++; fram[SLOT(SECOND) + 7]++; CHECK(start_up(FOREVER) == 2 && strstr(said, ",\"new\":1,\"real\":") && !fram[SLOT(MADE) + 521]);
    CHECK(start_up(FOREVER) == 2 && strstr(said, ",\"new\":0,"));

    /* hello says what the board measures now, and right behind it the highest voltage since the start. Between two questions
       only fram_idle() measures, so the third answer must tell what happened during the second one. */
    laptop("hello", 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "\"fram\":\"00000000\",\"mv\":0,\"max\":0,\"typed\":0,\"new\":0,\"real\":[]}\n"));
    laptop("hello", "map", "hello"); mv = 1800; high_line = 2;
    CHECK(start_up(FOREVER) == 2 && strstr(said, "\"mv\":1800,\"max\":1800,\"typed\":") && times("\"mv\":1800,\"max\":2600,\"typed\":") == 1);
    laptop("map", "hello", "hello"); high_line = 1;                                              /* saying it doesn't end it */
    CHECK(start_up(FOREVER) == 2 && times("\"mv\":1800,\"max\":2600,") == 2);
    high_line = 0; rises = 1; laptop("hello", 0, 0);                                             /* max knows the measurement of this very answer */
    CHECK(start_up(FOREVER) == 2 && strstr(said, "\"mv\":1802,\"max\":1802,"));                  /* the first one was for the screen */
    mv = rises = 0;

    /* The board says a voltage that is too high by itself, because the laptop's next question can come too late: somebody
       presses the black button first, and then nobody ever hears of it. Only a firmware with a typed voltage does. */
    laptop(0, 0, 0); mv = 2600; CHECK(start_up(FOREVER) == 2 && !strstr(said, "~high"));
    typed_mv = 1800; nap = 10; naps = 1000;                       /* 10 seconds */
    static const uint32_t good_mv[] = { 0, 1409, 1800, 1890 }, high_mv[] = { 1891, 2600, 3600 }, clocks[] = { 0, 0xFFFFFFFFu - 4995, 0xFFFFFFFFu - 5 };
    for (int i = 0; i < 4; i++) { mv = good_mv[i]; CHECK(start_up(FOREVER) == 2 && !strstr(said, "~high")); }
    for (int i = 0; i < 3; i++) for (int k = 0; k < 3; k++) {     /* at once, and then every second. The clock starts again after 49 days */
        char line_[20]; snprintf(line_, sizeof line_, "}\n~high %u\n", (unsigned)high_mv[i]);
        mv = high_mv[i]; begin = clocks[k];
        naps = 1; CHECK(start_up(FOREVER) == 2 && times("~high ") == 1 && strstr(said, line_) && high_outside());
        naps = 95; CHECK(start_up(FOREVER) == 2 && times("~high ") == 1);
        naps = 1000; CHECK(start_up(FOREVER) == 2 && times("~high ") >= 9 && times("~high ") <= 11 && times(line_ + 2) == times("~high "));
    }
    /* It rises for one measurement, long after the start and whatever the clock says, and later all is well again. */
    mv = 1800; high_nap = 500;
    for (int k = 0; k < 3; k++) {
        begin = clocks[k];
        naps = 499; CHECK(start_up(FOREVER) == 2 && !strstr(said, "~high"));
        naps = 500; CHECK(start_up(FOREVER) == 2 && times("~high 2600\n") == 1);   /* in the same moment */
        naps = 3000; CHECK(start_up(FOREVER) == 2 && times("~high 2600\n") >= 24 && times("~high 2600\n") <= 26);
    }
    /* Never inside an answer, and the number behind ~irq stays the number of letters of the command. */
    begin = 0; high_nap = 0; high_line = 1; naps = 400;
    laptop("dump 1", "...", "hello");
    CHECK(start_up(FOREVER) == 2 && strstr(said, "\"}\n~irq 7\n~high 2600\n{\"r\":\"hello\"") && strstr(said, "}\n~irq 6\n") && high_outside());
    CHECK(times("~high ") >= 4);
    laptop("dump 1", "check", "hello"); press_on(1, 2, 2);        /* nobody has time for it before the last answer, and the button's work */
    CHECK(start_up(FOREVER) == 2 && strstr(said, "~irq 7\n") && strstr(said, "~irq 6\n") && high_outside() && times("~high ") >= 3);
    high_line = 0; begin = 0; nap = 600; naps = 12; typed_mv = mv = 0; press_on(0, 0, 0);

    /* A long answer takes 0.2 s. In that time too, somebody looks after the F-RAM's supply. */
    laptop("dump 1", 0, 0); CHECK(start_up(FOREVER) == 2 && looks >= 2048);

    /* The blue button. Short: the next card, and after the last one the first. */
    memcpy(fram, good, SIZE); memcpy(whole, cards[0], 1024);
    press_on(1, 0, 0); CHECK(start_up(FOREVER) == 2);
    CHECK(!memcmp(fram + SLOT(STICK), cards[CARDS > 1], 1024));
    CHECK(strstr(said, CARDS > 1 ? "~press plug 2\n" : "~press plug 1\n") && strstr(said, "~press check\n"));
    char last[] = "plug 0"; last[5] = (char)('0' + CARDS);
    laptop(last, 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "~press plug 1\n") && !memcmp(fram + SLOT(STICK), cards[0], 1024));
    laptop("plug 7", 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, "~press plug 1\n"));   /* from a place that isn't a card */

    /* Long: break it. Long again: heal it. */
    laptop(0, 0, 0);
    press_on(2, 0, 0); CHECK(start_up(FOREVER) == 2 && times("~press poke 717 ") == 1 && times("~press check\n") == 1 && light == 13);
    CHECK(memcmp(fram + SLOT(STICK), cards[0], 1024));
    CHECK(start_up(FOREVER) == 2 && times("~press heal\n") == 1 && times("~press check\n") == 1 && light == 15);
    CHECK(!memcmp(fram + SLOT(STICK), cards[0], 1024));
    no_twin = 1 | 2 | 4;                                          /* only XMP is there: damage EXPO, because that can be healed */
    CHECK(start_up(FOREVER) == 2 && times("~press poke 848 ") == 1 && light == 7);
    CHECK(start_up(FOREVER) == 2 && !memcmp(fram + SLOT(STICK), cards[0], 1024));
    no_twin = 0;

    /* The laptop must be able to tell the answers apart: each command of the button has its ~press line, and only the
       laptop's own commands end with ~irq. */
    laptop("check", "plug 1", 0); press_on(1, 2, 2); CHECK(start_up(FOREVER) == 2);
    CHECK(times("~irq ") == 2 && times("~press ") == 6 && times("\n{\"r\":") == 2 + 6);   /* boot is the very first line */

    /* Whatever a card has for a name, the answer to map stays one line of JSON. sim.js gives the same text. */
    memcpy(fram, good, SIZE); memset(fram + SLOT(2) + 521, ' ', 30); memcpy(fram + SLOT(2) + 521, "A  \"B\\\xFF\x01 \x7F", 10);
    laptop("map", 0, 0); press_on(0, 0, 0); CHECK(start_up(FOREVER) == 2 && strstr(said, ",[2,\"A  ?B??? ?\"]"));

    /* The screen: the speed of a healthy card, the name of a broken block, or the supply when it is wrong. */
    memcpy(fram, good, SIZE); laptop(0, 0, 0); press_on(0, 0, 0);
    CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000") && !strcmp(top, "UD5-6000"));       /* on the card, spaces stand behind it */
    press_on(2, 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(top, "BROKEN") && !strcmp(big, "P1"));
    press_on(2, 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000"));
    laptop("poke 850 00", 0, 0); press_on(0, 0, 0);
    CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000"));                     /* a poke alone doesn't give it away: that is what check is for */
    laptop("poke 850 00", "check", 0); CHECK(start_up(FOREVER) == 2 && !strcmp(big, "EXPO"));
    laptop(0, 0, 0);
    mv = 1709; CHECK(start_up(FOREVER) == 2 && !strcmp(top, "SUPPLY mV") && !strcmp(big, "1709"));
    mv = 1891; CHECK(start_up(FOREVER) == 2 && !strcmp(big, "1891"));
    mv = 1800; CHECK(start_up(FOREVER) == 2 && strcmp(top, "SUPPLY mV"));
    /* When a person has typed a voltage, an F-RAM is there. Then the screen says what to do, because a number alone can come
       from a bad contact: 2,600 mV can look like 1,409. */
    typed_mv = 1800; memcpy(fram, good, SIZE); laptop("hello", 0, 0);
    CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000") && strstr(said, "\"mv\":1800,\"max\":1800,\"typed\":1800,"));
    static const uint32_t low[] = { 0, 300, 1409, 1709 }, right[] = { 1710, 1890 }, high[] = { 1891, 2600, 3600 };
    for (int i = 0; i < 4; i++) { mv = low[i]; CHECK(start_up(FOREVER) == 2 && !strcmp(top, "SUPPLY?") && !strcmp(big, "MEASURE")); }
    for (int i = 0; i < 2; i++) { mv = right[i]; CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000")); }
    for (int i = 0; i < 3; i++) { mv = high[i]; CHECK(start_up(FOREVER) == 2 && !strcmp(top, "SWITCH OFF") && !strcmp(big, "1.8 V")); }
    typed_mv = mv = 0; CHECK(start_up(FOREVER) == 2 && !strcmp(big, "6000"));     /* the bare board on the stage shows its card */
    /* The model name of a library card: up to 16 letters of the 30, and never the spaces or zeros behind it. */
    static const char *const model[][2] = { { "ABCDEFGHIJKLMNOP", "ABCDEFGHIJKLMNOP" }, { "ABCDEFGHIJKLMNOPQRST", "ABCDEFGHIJKLMNOP" }, { "ABCDEFGHIJKLMNO P", "ABCDEFGHIJKLMNO" },
                                            { "A  B", "A  B" }, { "KEYWAY-DEM", "KEYWAY-DEM" }, { "", "" } };
    for (int i = 0; i < 12; i++) {
        memset(fram + SLOT(STICK) + 521, i % 2 ? ' ' : 0, 30); memcpy(fram + SLOT(STICK) + 521, model[i / 2][0], strlen(model[i / 2][0]));
        CHECK(start_up(FOREVER) == 2 && !strcmp(top, model[i / 2][1]) && !strcmp(big, "6000"));
    }
    /* Every card from make has the same model name. So the typed name stands there, large, also after a restart. */
    static const char *const names[] = { "HOCAM", "speed = 1", "name = ", "A", "A  B ", "ABCDEFGHIJKLMNOP" };
    for (int i = 0; i < 6; i++) {
        typed = names[i]; memcpy(fram, good, SIZE); laptop("make", 0, 0);
        CHECK(start_up(FOREVER) == 2 && !strcmp(top, "DDR5-6000") && !strcmp(big, names[i]));
        laptop(0, 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(top, "DDR5-6000") && !strcmp(big, names[i]));
        laptop("poke 850 00", "check", "heal"); memcpy(whole, fram + SLOT(STICK), 1024); CHECK(start_up(FOREVER) == 2 && !strcmp(big, names[i]));
        laptop("plug 1", 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(top, "UD5-6000") && !strcmp(big, "6000"));
    }
    typed = "ABCDEFGHIJKLMNOPQRST"; laptop("make", 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(big, "ABCDEFGHIJKLMNOP"));     /* never more than 16, whatever the core says */
    typed = 0; laptop("make", 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(top, "DDR5-6000") && !strcmp(big, "6000"));   /* no name: the speed stays */
    fast = "speed = 12800\n"; laptop(0, 0, 0); CHECK(start_up(FOREVER) == 2 && !strcmp(top, "DDR5-12800") && !strcmp(big, "12800"));
    fast = ""; CHECK(start_up(FOREVER) == 2 && !strcmp(top, "KEYWAY-DEMO") && !strcmp(big, "OK"));      /* no speed in the text */

    printf("main: %ld checks, %ld failed\n", checks, failed);
    return failed != 0;
}
