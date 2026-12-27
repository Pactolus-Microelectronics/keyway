/* Keyway: the C interface of the Rust core. All cards are 1,024 bytes. */
#ifndef KEYWAY_H
#define KEYWAY_H
#include <stddef.h>
#include <stdint.h>

/* Blocks, as bits: 1 XMP header, 2 profile 1, 4 profile 2, 8 EXPO. */

/* Decode the XMP and EXPO part into text lines. Returns the length. */
size_t kw_read(const uint8_t *card, uint8_t *out, size_t cap);

/* Recalculate the four checksums. out gets 4 pairs: calculated, stored.
   Returns the mask of healthy blocks; 15 means that every key fits. */
uint32_t kw_check(const uint8_t *card, uint16_t out[8]);

/* Rebuild damaged blocks from their healthy twins.
   Returns broken | healed << 4 | still broken << 8 | names lost << 12. */
uint32_t kw_heal(uint8_t *card);

/* Write an Open Fast Profile file into both formats, XMP and EXPO. from gets
   the origin of each of the 320 bytes: 0 empty, 1 the file, 2 the card's public
   half, 3 a rule, 4 a marker, 5 unexplained, 6 a checksum.
   Returns 0, or reason | line << 8. A refused file changes nothing. */
uint32_t kw_write(uint8_t *card, const char *text, size_t len, uint8_t from[320]);

/* Turn the card into an Open Fast Profile file. Returns its length, or 0. */
size_t kw_file(const uint8_t *card, uint8_t *out, size_t cap);

/* Clear maker, date and serial number, and set a new model name. */
uint32_t kw_unbrand(uint8_t *card, const uint8_t *name, size_t len);
#endif
