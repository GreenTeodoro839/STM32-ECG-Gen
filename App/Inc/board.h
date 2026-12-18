/**
 * board.h - hardware abstraction the on-board UI (ui.c) is written against.
 *
 * The target implementation is App/Src/board.c:
 *   LCD     ST7789 240x240 on SPI5 via the ported LCD driver
 *   keypad  4x4 matrix + 4-digit 7-segment display on the CH455
 *   keys    two independent keys, active low with internal pull-up as
 *           configured in Core/Src/gpio.c:
 *             left silkscreen KEY18 = PG7 (main.h KEY2_Pin/KEY2_GPIO_Port)
 *               -> '-' -> BOARD_KEY_MINUS (17)
 *             right silkscreen KEY17 = PG6 (main.h KEY1_Pin/KEY1_GPIO_Port)
 *               -> '+' -> BOARD_KEY_PLUS (18)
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

/* Key events returned by Board_Key_Get().  1..16 are the CH455 matrix keys
 * (row-major); 17 and 18 are the two independent keys. */
#define BOARD_KEY_NONE    0u
#define BOARD_KEY_RELEASE 0x80u  /* OR-ed with the key number that was released */
#define BOARD_KEY_MINUS   17u    /* left KEY18, PG7 (KEY2_Pin)                */
#define BOARD_KEY_PLUS    18u    /* right KEY17, PG6 (KEY1_Pin)               */

/* Value for Board_Seg_Show() that blanks all four 7-segment digits. */
#define BOARD_SEG_BLANK   0xFFFFu

/* One-time hardware bring-up: I2C bus + CH455 (display and keypad on, INT
 * latch cleared), ST7789 reset/init, then clear the panel to black.  Blocks
 * for about 1 s (panel reset and power-up timings); call once from main()
 * before EcgUi_Init(). */
void Board_Init(void);

/* Milliseconds since boot (HAL tick on target, simulated clock on PC). */
uint32_t Board_Millis(void);

/* Poll keys and return one event.  Returns:
 *   0                      when there is no new event,
 *   1..16                  a CH455 matrix key has just been pressed,
 *   17..18                 an independent key has just been pressed
 *                          (BOARD_KEY_MINUS / BOARD_KEY_PLUS),
 *   (BOARD_KEY_RELEASE | key)  key (1..18) has been released.
 * Cheap to poll every main-loop pass; an I2C read only happens on an
 * interrupt or every few ms while a matrix key is held.  Matrix and
 * independent key events are queued so none are lost. */
uint8_t Board_Key_Get(void);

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
/* Opaque 16x16 monochrome glyph at (x, y) top-left, fg/bg, bg covers what
 * was there.  bits32 is 32 bytes, row-major, 2 bytes per row, bit 0 is the
 * leftmost pixel: pixel(row, col) = (bits32[row*2 + (col>>3)] >> (col&7)) & 1. */
void Board_Glyph16(int16_t x, int16_t y, uint16_t fg, uint16_t bg,
                   const uint8_t *bits32);

#ifdef __cplusplus
}
#endif

#endif /* BOARD_H */
