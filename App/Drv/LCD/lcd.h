#ifndef __LCD_H
#define __LCD_H

#include <stddef.h>
#include <stdint.h>
#include "lcd_init.h"    /* low level: pins, address window, pixel writes, hardware scroll, ... */

/*==============================================================================
 * ST7789 drawing layer: clear / fill / lines / rectangles / circles /
 * characters / numbers / pictures.
 *
 * Coordinates are logical, origin top-left; out-of-range coordinates are
 * clipped.  Two rectangle conventions:
 *   LCD_FillRect(x1, y1, x2, y2)  inclusive: (x1,y1) and (x2,y2) both drawn;
 *   LCD_Fill(x1, y1, x2, y2)      half-open [x1,x2) x [y1,y2);
 *                                 LCD_Fill(0, 0, LCD_W, LCD_H, c) clears the screen.
 * Colours are RGB565 uint16_t, see the palette and LCD_RGB565(r, g, b) below.
 *
 * Ported from ECG-IoT User/Drv/LCD/lcd.h (GCC).
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English.
 *   - CJK text output (W25Q128 external font store) removed: LCD_ShowGBK and
 *     the LCD_ShowChinese* wrappers are gone with lcd_font_store.c.  Text is
 *     built-in ASCII 8x16 / 16x32 only (lcdfont.c).
 *============================================================================*/

/* ---------------- Display mode (mode argument of character / bitmap calls) ---------------- */
#define LCD_MODE_OPAQUE   0u   /* opaque: background drawn too, covers previous content */
#define LCD_MODE_TRANS    1u   /* transparent: only foreground pixels drawn             */

/* ---------------- Basic graphics ---------------- */
void LCD_Clear(uint16_t color);                                        /* clear the whole screen to one colour */
void LCD_FillRect(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);   /* solid rectangle, inclusive */
void LCD_Fill(uint16_t xsta, uint16_t ysta, uint16_t xend, uint16_t yend, uint16_t color);  /* half-open, legacy */

void LCD_DrawPoint(int16_t x, int16_t y, uint16_t color);              /* one pixel */
void LCD_DrawHLine(int16_t x1, int16_t x2, int16_t y, uint16_t color); /* horizontal line, x1 may exceed x2 */
void LCD_DrawVLine(int16_t x, int16_t y1, int16_t y2, uint16_t color); /* vertical line */
void LCD_DrawLine(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);    /* any line (Bresenham, endpoints inclusive) */
void LCD_DrawRectangle(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);  /* outline, inclusive */
void LCD_FillRectangle(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color);  /* solid, inclusive */
void LCD_DrawCircle(int16_t x0, int16_t y0, int16_t r, uint16_t color);  /* circle, r up to about 200 */
void LCD_FillCircle(int16_t x0, int16_t y0, int16_t r, uint16_t color);  /* solid circle */
void Draw_Circle(int16_t x0, int16_t y0, int16_t r, uint16_t color);     /* legacy name for LCD_DrawCircle */

/* ---------------- Monochrome bitmaps ---------------- */
/* Draw a w x h monochrome bitmap at (x,y): bits has w/8 bytes per row, rows
 * in order, bit 0 is the leftmost pixel.  1-bits are drawn in fc; 0-bits in
 * bc for OPAQUE mode and left untouched for TRANS mode. */
void LCD_DrawBitmap(int16_t x, int16_t y, uint8_t w, uint8_t h, const uint8_t *bits,
                    uint16_t fc, uint16_t bc, uint8_t mode);

/* ---------------- Text ---------------- */
/* ASCII only: built-in 8x16 and 16x32 glyphs.  Characters outside
 * 0x20..0x7E are skipped. */
#define LCD_FONT_8x16    16u
#define LCD_FONT_16x32   32u
#define LCD_FONT_W(sizey)  ((uint8_t)((sizey) >> 1))                    /* character width of that font */

void     LCD_ShowChar(int16_t x, int16_t y, char ch, uint16_t fc, uint16_t bc, uint8_t sizey, uint8_t mode);
int16_t  LCD_ShowString(int16_t x, int16_t y, const char *p, uint16_t fc, uint16_t bc, uint8_t sizey, uint8_t mode);  /* returns the end x */
uint16_t LCD_StringWidth(const char *p, uint8_t sizey);                /* pixel width of a string */

void LCD_ShowIntNum(int16_t x, int16_t y, int32_t num, uint8_t len, uint16_t fc, uint16_t bc, uint8_t sizey);
  /* integer in len character cells, right aligned, leading spaces; the minus sign uses one cell; shows len '-' if it does not fit */
void LCD_ShowFloatNum(int16_t x, int16_t y, float num, uint8_t int_len, uint8_t dec_len,
                      uint16_t fc, uint16_t bc, uint8_t sizey);
  /* fixed point: int_len integer digits (zero padded, sign uses one) + '.' + dec_len decimals, rounded */
void LCD_ShowFloatNum1(int16_t x, int16_t y, float num, uint8_t len, uint16_t fc, uint16_t bc, uint8_t sizey);
  /* legacy: len-2 integer digits + two decimals */
void LCD_Printf(int16_t x, int16_t y, uint16_t fc, uint16_t bc, uint8_t sizey, const char *fmt, ...);
  /* formatted text, up to LCD_PRINTF_MAX-1 characters.  Supports %d %i %u
   * %x %X %c %s %%, l/h prefixes, flags 0 - space +, width and precision
   * (also *); no floating point (%f is printed as-is). */
#define LCD_PRINTF_MAX   40u

/* ---------------- Pictures ---------------- */
void LCD_ShowPicture(int16_t x, int16_t y, int16_t w, int16_t h, const uint8_t *pic);
  /* RGB565 picture, row by row, 2 bytes per pixel high byte first, w pixels
   * wide and h pixels high. */

/* ---------------- Palette (RGB565) ---------------- */
#define LCD_RGB565(r, g, b)   ((uint16_t)((((r) & 0xF8) << 8) | (((g) & 0xFC) << 3) | ((b) >> 3)))

#define WHITE          0xFFFF
#define BLACK          0x0000
#define BLUE           0x001F
#define BRED           0xF81F   /* blue + red = magenta */
#define GRED           0xFFE0   /* green + red = yellow */
#define GBLUE          0x07FF   /* green + blue = cyan */
#define RED            0xF800
#define GREEN          0x07E0
#define CYAN           0x07FF
#define MAGENTA        0xF81F
#define YELLOW         0xFFE0
#define BROWN          0xBC40
#define BRRED          0xFC07   /* orange */
#define GRAY           0x8430
#define DARKBLUE       0x01CF
#define LIGHTBLUE      0x7D7C
#define GRAYBLUE       0x5458
#define LIGHTGREEN     0x841F
#define LGRAY          0xC618
#define LGRAYBLUE      0xA651
#define LBBLUE         0x2B12

/* A few extra colours */
#define ORANGE         0xFD20
#define DGREEN         0x0400
#define NAVY           0x000F
#define OLIVE          0x8400

#endif
