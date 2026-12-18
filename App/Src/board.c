/**
 * board.c - target glue between the UI (ui.c) and the board drivers.
 *
 * LCD    ST7789 240x240 on SPI5 (App/Drv/LCD, ported from ECG-IoT)
 * keypad 4x4 matrix on the CH455 (App/Drv/CH455 + App/Drv/IIC, ported)
 * keys   KEY1 = PG6 (active low), KEY2 = PG7 (unused)
 *
 * CH455 key handling: the chip raises INT# (PC13, falling edge, EXTI15_10)
 * only when a key is *pressed*; it latches the key code until the key code
 * is read.  A release does not generate an interrupt - the code must be
 * re-read and shows bit 6 clear (CH455_Key_Read() returns 0 for it).  So the
 * ISR only sets a flag, Board_Key_Get() reads the code on the flag and turns
 * it into a press event, and while a key is held it re-reads the code every
 * BOARD_KEY_POLL_MS milliseconds to detect the release.  All I2C traffic
 * happens in main-loop context (Board_Key_Get / Board_Seg_Show), never in
 * the EXTI handler.
 */
#include "board.h"

#include "main.h"
#include "ch455.h"
#include "delay.h"
#include "lcd.h"
#include "myiic.h"

#define BOARD_KEY_POLL_MS   5u      /* held-key re-read period */
#define BOARD_KEY1_DEBOUNCE_MS 20u

/* ---- keypad ------------------------------------------------------------ */
static volatile uint8_t s_key_irq;      /* set by EXTI: INT# went low       */
static uint8_t  s_held_key;             /* key currently down (0 = none)    */
static uint32_t s_held_poll_ms;         /* time of the last release poll    */

/* Override of the weak HAL handler (stm32f4xx_it.c -> EXTI15_10_IRQHandler).
 * Only records the notification; I2C is never touched here. */
void HAL_GPIO_EXTI_Callback(uint16_t gpio_pin)
{
    if (gpio_pin == CH455_INT_Pin) {
        s_key_irq = 1u;
    }
}

uint8_t Board_Key_Get(void)
{
    uint32_t now = HAL_GetTick();

    if (s_key_irq) {
        uint8_t k;
        uint32_t primask = __get_PRIMASK();
        __disable_irq();
        s_key_irq = 0u;
        __set_PRIMASK(primask);

        k = CH455_Key_Read();
        if (k >= 1u && k <= 16u) {
            if (s_held_key != 0u && s_held_key != k) {
                /* Should not happen with one finger: report the old release
                 * first, the new press is picked up on the next call. */
                uint8_t rel = (uint8_t)(BOARD_KEY_RELEASE | s_held_key);
                s_held_key = k;
                s_held_poll_ms = now;
                s_key_irq = 1u;
                return rel;
            }
            s_held_key = k;
            s_held_poll_ms = now;
            return k;
        }
        if (s_held_key != 0u) {
            uint8_t rel = (uint8_t)(BOARD_KEY_RELEASE | s_held_key);
            s_held_key = 0u;
            return rel;
        }
        return BOARD_KEY_NONE;          /* stale INT or release code only */
    }

    /* Release detection: poll the key code while a key is held.  A read
     * that differs from the held key (0 = release code, bit 6 clear; also
     * covers a bus error) ends the press. */
    if (s_held_key != 0u && (uint32_t)(now - s_held_poll_ms) >= BOARD_KEY_POLL_MS) {
        uint8_t k;
        s_held_poll_ms = now;
        k = CH455_Key_Read();
        if (k != s_held_key) {
            uint8_t rel = (uint8_t)(BOARD_KEY_RELEASE | s_held_key);
            s_held_key = 0u;
            return rel;
        }
    }
    return BOARD_KEY_NONE;
}

/* ---- KEY1 button ------------------------------------------------------- */
static uint8_t  s_k1_level;             /* last raw sample (1 = down)       */
static uint32_t s_k1_level_ms;          /* time the raw sample last changed */
static uint8_t  s_k1_stable;            /* debounced state                  */

uint8_t Board_Key1Pressed(void)
{
    uint32_t now = HAL_GetTick();
    uint8_t level = (HAL_GPIO_ReadPin(KEY1_GPIO_Port, KEY1_Pin) == GPIO_PIN_RESET) ? 1u : 0u;

    if (level != s_k1_level) {
        s_k1_level = level;
        s_k1_level_ms = now;
    }
    if (level != s_k1_stable &&
        (uint32_t)(now - s_k1_level_ms) >= BOARD_KEY1_DEBOUNCE_MS) {
        s_k1_stable = level;
        if (level) {
            return 1u;                  /* debounced press edge */
        }
    }
    return 0u;
}

/* ---- 7-segment display -------------------------------------------------- */
static uint16_t s_seg_shown = BOARD_SEG_BLANK;

void Board_Seg_Show(uint16_t value)
{
    uint8_t h, t, u;

    if (value != BOARD_SEG_BLANK && value > 999u) value = 999u;
    if (value == s_seg_shown) return;
    s_seg_shown = value;

    if (value == BOARD_SEG_BLANK) {
        CH455_ClearDisplay();
        return;
    }

    h = (uint8_t)((value / 100u) % 10u);
    t = (uint8_t)((value / 10u) % 10u);
    u = (uint8_t)(value % 10u);

    CH450_buf_index(2u, 0u);            /* digit 1 (leftmost) always blank */
    if (value >= 100u) CH455_Display(2u, h); else CH450_buf_index(3u, 0u);
    if (value >= 10u)  CH455_Display(3u, t); else CH450_buf_index(4u, 0u);
    CH455_Display(4u, u);
}

/* ---- bring-up ----------------------------------------------------------- */
void Board_Init(void)
{
    s_key_irq = 0u;
    s_held_key = 0u;
    s_k1_level = 0u;
    s_k1_stable = 0u;

    delay_ms(100u);                     /* CH455 power-up settling (ECG-IoT) */
    IIC_Init();                         /* PC14 = SCL, PC15 = SDA */
    CH455_init();                       /* blank digits, display + key scan on */
    (void)CH455_Key_Read();             /* clear a latched INT# from power-up */
    s_seg_shown = BOARD_SEG_BLANK;
    s_key_irq = 0u;

    LCD_Init();                         /* reset pulse + init sequence (~0.9 s) */
}

uint32_t Board_Millis(void)
{
    return HAL_GetTick();
}

/* ---- draw API ----------------------------------------------------------- */
void Board_FillRect(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    LCD_FillRect(x1, y1, x2, y2, color);
}

void Board_HLine(int16_t x1, int16_t x2, int16_t y, uint16_t color)
{
    LCD_DrawHLine(x1, x2, y, color);
}

void Board_VLine(int16_t x, int16_t y1, int16_t y2, uint16_t color)
{
    LCD_DrawVLine(x, y1, y2, color);
}

void Board_Line(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    LCD_DrawLine(x1, y1, x2, y2, color);
}

void Board_Text(int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
                const char *str)
{
    if (str == 0) return;
    if (size != BOARD_TEXT_8x16 && size != BOARD_TEXT_16x32) return;
    while (*str != '\0') {
        LCD_ShowChar(x, y, *str, fg, bg, size, LCD_MODE_OPAQUE);
        x = (int16_t)(x + (int16_t)(size >> 1));
        str++;
    }
}
