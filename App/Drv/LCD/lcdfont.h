/* Built-in ASCII bitmap fonts, stored row by row, bit 0 is the left pixel.
 *
 * Ported from ECG-IoT User/Drv/LCD/lcdfont.h (GCC).
 * Changes for ECG-Gen (ARMCC 5): header comment translated to English;
 * the glyph data is unchanged.  Only ASCII 0x20..0x7E is built in; the
 * external W25Q128 CJK fonts of ECG-IoT are not present on this board. */
#ifndef __LCDFONT_H
#define __LCDFONT_H

#include <stdint.h>

#define LCD_ASCII_FIRST  0x20   /* first printable character covered: ' ' */
#define LCD_ASCII_COUNT  95     /* 0x20 ' ' .. 0x7E '~'                   */

/* ---------------- ASCII ---------------- */
extern const uint8_t ascii_1608[LCD_ASCII_COUNT][16];   /* 8 x 16 */
extern const uint8_t ascii_3216[LCD_ASCII_COUNT][64];   /* 16 x 32 */

#endif
