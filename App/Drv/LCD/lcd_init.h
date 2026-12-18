#ifndef __LCD_INIT_H
#define __LCD_INIT_H

#include <stdint.h>
#include "main.h"

/*==============================================================================
 * ST7789 SPI display low-level driver (bus / commands / address window /
 * initialisation / controller features).
 *
 * Hardware: STM32F429 + SPI5 (PF9 = MOSI, PH6 = SCK, 21 Mbit/s, write only),
 *           PH7 = DC, PH13 = RES.  Panel: 240x240 IPS, ST7789V controller,
 *           240 columns x 320 lines of on-chip GRAM.
 *
 * Ported from ECG-IoT User/Drv/LCD/lcd_init.h (GCC).
 * Changes for ECG-Gen (ARMCC 5):
 *   - Comments translated to English.
 *   - Pin macros use the CubeMX GPIO labels from Core/Inc/main.h
 *     (LCD_RST / LCD_DC) instead of hard-coded PH13 / PH7, and main.h is
 *     included for them.  Behaviour is unchanged.
 *
 * Coordinates (whole library): x / y are logical screen coordinates, origin
 * top-left, x right, y down, 0..LCD_W-1 / 0..LCD_H-1.  Out-of-range
 * coordinates are clipped.  Pixels are RGB565 uint16_t; the driver sends the
 * high byte first.
 *============================================================================*/

/* ---------------------------- Panel parameters ---------------------------- */
#define LCD_W              240   /* panel width in pixels  */
#define LCD_H              240   /* panel height in pixels */
#define LCD_GRAM_LINES     320   /* GRAM lines; the panel shows lines 0..239 */

/* ---------------------------- Display pins ---------------------------- */
/* CubeMX generates the GPIO configuration of PH13 (RES) and PH7 (DC) in
 * Core/Src/gpio.c; the labels come from Core/Inc/main.h. */
#define LCD_RES_Clr()  HAL_GPIO_WritePin(LCD_RST_GPIO_Port, LCD_RST_Pin, GPIO_PIN_RESET)  /* RES low: reset */
#define LCD_RES_Set()  HAL_GPIO_WritePin(LCD_RST_GPIO_Port, LCD_RST_Pin, GPIO_PIN_SET)    /* RES high: run  */

#define LCD_DC_Clr()   HAL_GPIO_WritePin(LCD_DC_GPIO_Port, LCD_DC_Pin, GPIO_PIN_RESET)    /* DC low: command  */
#define LCD_DC_Set()   HAL_GPIO_WritePin(LCD_DC_GPIO_Port, LCD_DC_Pin, GPIO_PIN_SET)      /* DC high: data    */

/* Backlight is not connected to the MCU (it is always on); kept for the
 * example-code call sites. */
#define LCD_BLK_Clr()
#define LCD_BLK_Set()

/* ---------------------------- Bus and commands ---------------------------- */
void LCD_Writ_Bus(uint8_t dat);                                  /* single byte (legacy; slow) */
void LCD_WriteBytes(const uint8_t *buf, uint32_t len);           /* send an arbitrary byte block */
void LCD_WriteCmd(uint8_t cmd, const uint8_t *par, uint8_t n);   /* command + n parameters (n may be 0) */
void LCD_WR_DATA8(uint8_t dat);                                  /* send 1 data byte */
void LCD_WR_DATA(uint16_t dat);                                  /* send 2 data bytes, high byte first */
void LCD_WR_REG(uint8_t dat);                                    /* send 1 command byte (legacy) */

uint8_t LCD_Address_Set(uint16_t x1, uint16_t y1, uint16_t x2, uint16_t y2);  /* address window, inclusive; 0 = fully off screen */
void LCD_WritePixels(const uint16_t *px, uint32_t n);            /* write n RGB565 pixels into the window */
void LCD_WriteColor(uint16_t color, uint32_t n);                 /* fill n pixels with one colour */

void LCD_Init(void);                                             /* reset + init sequence */

/* ---------------------------- Display orientation ---------------------------- */

/* 0 = portrait (default), 1 = portrait rotated 180 degrees, 2 / 3 = the two
 * landscape orientations.  The table lives in lcd_init.c.  Redraw the whole
 * screen after changing the orientation. */
void LCD_SetRotation(uint8_t rot);
uint8_t LCD_GetRotation(void);

/* ---------------------------- Controller features ---------------------------- */

/* Hardware scrolling (ST7789 VSCRDEF 33h + VSCSAD 37h): GRAM stays put,
 * only the scan start line changes.  c1 / c2 are along the GRAM line axis
 * (logical y in portrait, logical x in landscape). */
void LCD_ScrollArea(int16_t c1, int16_t c2);
void LCD_ScrollStart(uint16_t offset);
void LCD_ScrollOff(void);
uint16_t LCD_ScrollMap(int16_t visual);

void LCD_DisplayOnOff(uint8_t on);       /* 28h/29h: display off (GRAM kept) / on */
void LCD_Sleep(uint8_t in);              /* 10h/11h: sleep in / out */
void LCD_Invert(uint8_t on);             /* 20h/21h: inversion off / on */
void LCD_Idle(uint8_t on);               /* 38h/39h: idle mode (8 colours) */
void LCD_SetPartialArea(int16_t c1, int16_t c2);  /* 30h+12h: partial display mode */
void LCD_PartialOff(void);               /* 13h: leave partial mode */

#endif
