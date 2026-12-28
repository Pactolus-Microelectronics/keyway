/* The small screen: an SSD1306 with 128 x 64 dots on I2C. No register here;
   tests/oled_test.c runs it on a laptop against a small model of the chip.

   oled_draw() only draws into memory. oled_step() then sends the picture in 67
   pieces. At 100 kHz a piece takes at most 1.7 ms and the whole picture 0.11 s, so call it
   whenever there is nothing else to do. Call both from main.c's side, never from an
   interrupt: they share the picture, and I2C1 also belongs to the played stick.

   Source: SSD1306 datasheet Rev 1.1 (April 2008) with its application note Rev 0.4
   (January 2009): section 8.1.5 (I2C), table 9-1 (commands), figure 2 of the note
   (the order at the start) and section 2.1 of the note (charge pump). */
#ifndef OLED_H
#define OLED_H
#include <stdint.h>

/* A small line and a large line, each as large as its length allows. small: up to 10
   letters are 14 dots high, more are narrow. big: up to 3 letters are 42 dots high and 6
   dots thick, 4 letters 5 dots thick, 5 letters 4 dots, 6 or 7 letters 3 dots. After 21
   letters a line is cut. Drawing takes a few ms (up to 54,000 instructions).

   From three metres? On a 0.96-inch screen a dot is 0.17 mm (24.4 mm / 143 dots along the
   diagonal). Good eyes need strokes of about 0.9 mm at 3 m (one minute of arc). So
   large lines of up to 4 letters are just readable, longer ones and the small line
   only from closer. */
void oled_draw(const char *small, const char *big);

/* Sends the next piece. 1: call me again. 0: all is sent, or no screen answers. In that
   case it tries again only after the next oled_draw() or oled_again(). So a missing screen costs two
   short attempts each time: 0.2 ms, or 4 ms if something holds the bus.
   A screen that lost its power in between, or whose very first transfer failed, stays dark until
   the next picture or the next oled_again(). If it lost its power in the middle of a picture, it can
   also be lit until then, with a wrong picture. */
int oled_step(void);

/* The last picture goes out once more, with the whole setup, and nothing is drawn. The screen forgets everything when a
   contact is loose for a moment, and afterwards it still acknowledges every byte, so we don't notice. A picture that is on its way is sent to its end first. */
void oled_again(void);

/* The board gives us this: START, address, n bytes, STOP. 0 = the screen
   acknowledged every byte. It must give up after 2 ms, also when the bus hangs. */
int oled_send(uint8_t address, const uint8_t *bytes, uint32_t n);
#endif
