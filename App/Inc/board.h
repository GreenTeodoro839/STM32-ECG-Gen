/**
 * board.h - hardware abstraction the on-board UI (ui.c) is written against.
 *
 * The target implementation is App/Src/board.c (ST7789 on SPI5 via the
 * ported LCD driver, CH455 keypad + 7-segment driver, KEY1 button).
 * The native UI tests (tests/ui/) provide the same functions in
 * tests/ui/pcboard.c, rendering into a 240x240 RGB565 canvas.  ui.c only
 * includes this header and ecg_engine.h; it contains no HAL calls.
 */
#ifndef BOARD_H
#define BOARD_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define BOARD_SCREEN_W    240
#define BOARD_SCREEN_H    240

/* Text sizes understood by Board_Text(). */
#define BOARD_TEXT_8x16   16u    /* 8 px wide, 16 px high (ASCII 0x20..0x7E) */
#define BOARD_TEXT_16x32  32u    /* 16 px wide, 32 px high (ASCII 0x20..0x7E) */

/* Keypad events returned by Board_Key_Get(). */
#define BOARD_KEY_NONE    0u
#define BOARD_KEY_RELEASE 0x80u  /* OR-ed with the key number that was released */

/* Value for Board_Seg_Show() that blanks all four 7-segment digits. */
#define BOARD_SEG_BLANK   0xFFFFu

/* One-time hardware bring-up: I2C bus + CH455 (display and keypad on, INT
 * latch cleared) and ST7789 reset/init.  Blocks for about 1 s (panel reset
 * and power-up timings); call once from main() before EcgUi_Init(). */
void Board_Init(void);

/* Milliseconds since boot (HAL tick on target, simulated clock on PC). */
uint32_t Board_Millis(void);

/* Poll the keypad.  Returns 0 when there is no new event, 1..16 (keypad
 * label, row-major) when that key has just been pressed, or
 * (BOARD_KEY_RELEASE | key) when a held key has been released.  Cheap to
 * call from the main loop; an I2C read only happens on an interrupt or
 * every few ms while a key is held. */
uint8_t Board_Key_Get(void);

/* KEY1 (PG6, active low, 20 ms debounce).  Returns 1 once per debounced
 * press (on the press edge), 0 otherwise.  KEY2 is unused. */
uint8_t Board_Key1Pressed(void);

/* 7-segment display: show value (0..999) right-aligned in the three
 * right-hand digits with leading zeros blank (the leftmost digit is always
 * blank); BOARD_SEG_BLANK blanks the display.  The board layer skips
 * redundant updates. */
void Board_Seg_Show(uint16_t value);

/* ---- draw API (blocking, short SPI transfers; colours are RGB565) ---- */

/* Filled rectangle, inclusive coordinates. */
void Board_FillRect(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);
/* Horizontal line from (x1,y) to (x2,y), inclusive. */
void Board_HLine(int16_t x1, int16_t x2, int16_t y, uint16_t color);
/* Vertical line from (x,y1) to (x,y2), inclusive. */
void Board_VLine(int16_t x, int16_t y1, int16_t y2, uint16_t color);
/* Arbitrary line, endpoints inclusive. */
void Board_Line(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);
/* Opaque text at (x, y) top-left: size is BOARD_TEXT_8x16 or
 * BOARD_TEXT_16x32, fg on bg.  Printable ASCII only. */
void Board_Text(int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
                const char *str);

#ifdef __cplusplus
}
#endif

#endif /* BOARD_H */
