/**
 * board.c - target glue between the UI (ui.c) and the board drivers.
 *
 * LCD    ST7789 240x240 on SPI5 (App/Drv/LCD, ported from ECG-IoT)
 * keypad 4x4 matrix on the CH455 (App/Drv/CH455 + App/Drv/IIC, ported)
 * keys   KEY1 = PG6 (right, KEY17 on the silkscreen, '+') -> BOARD_KEY_PLUS (18)
 *        KEY2 = PG7 (left,  KEY18 on the silkscreen, '-') -> BOARD_KEY_MINUS (17)
 *        both active low with internal pull-up (see Core/Src/gpio.c)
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
 *
 * Matrix and independent key events are pushed into a small ring buffer in
 * the order they are detected; Board_Key_Get() returns one event per call
 * (0 when there is none), so a release followed by a new press is never
 * lost.  The independent keys are debounced for 20 ms each.
 */
#include "board.h"

#include "main.h"
#include "ch455.h"
#include "delay.h"
#include "lcd.h"
#include "myiic.h"

#define BOARD_KEY_POLL_MS       5u      /* held-key re-read period          */
#define BOARD_IND_DEBOUNCE_MS   20u     /* independent key debounce time    */
#define BOARD_KEY_QUEUE_LEN     8u

/* ---- event queue (main-loop context only) ------------------------------- */
static uint8_t s_evq[BOARD_KEY_QUEUE_LEN];
static uint8_t s_evq_head;              /* next event to return             */
static uint8_t s_evq_count;             /* number of queued events          */

static void evq_reset(void)
{
    s_evq_head = 0u;
    s_evq_count = 0u;
}

static void evq_push(uint8_t ev)
{
    uint8_t tail;

    if (s_evq_count >= BOARD_KEY_QUEUE_LEN) return;     /* full: drop newest */
    tail = (uint8_t)((s_evq_head + s_evq_count) % BOARD_KEY_QUEUE_LEN);
    s_evq[tail] = ev;
    s_evq_count++;
}

static uint8_t evq_pop(void)
{
    uint8_t ev;

    if (s_evq_count == 0u) return BOARD_KEY_NONE;
    ev = s_evq[s_evq_head];
    s_evq_head = (uint8_t)((s_evq_head + 1u) % BOARD_KEY_QUEUE_LEN);
    s_evq_count--;
    return ev;
}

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

static void keypad_poll(uint32_t now)
{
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
                 * first, then the new press. */
                evq_push((uint8_t)(BOARD_KEY_RELEASE | s_held_key));
            }
            s_held_key = k;
            s_held_poll_ms = now;
            evq_push(k);
            return;
        }
        if (s_held_key != 0u) {
            evq_push((uint8_t)(BOARD_KEY_RELEASE | s_held_key));
            s_held_key = 0u;
        }
        return;                         /* stale INT or release code only */
    }

    /* Release detection: poll the key code while a key is held.  A read
     * that differs from the held key (0 = release code, bit 6 clear; also
     * covers a bus error) ends the press. */
    if (s_held_key != 0u && (uint32_t)(now - s_held_poll_ms) >= BOARD_KEY_POLL_MS) {
        uint8_t k;
        s_held_poll_ms = now;
        k = CH455_Key_Read();
        if (k != s_held_key) {
            evq_push((uint8_t)(BOARD_KEY_RELEASE | s_held_key));
            if (k >= 1u && k <= 16u) {
                /* A different key is down now: report its press as well. */
                s_held_key = k;
                evq_push(k);
            } else {
                s_held_key = 0u;
            }
        }
    }
}

/* ---- independent keys (KEY1 = PG6, KEY2 = PG7, active low) -------------- */
typedef struct {
    GPIO_TypeDef *port;
    uint16_t pin;
    uint8_t  key;                       /* event key number (17 / 18)       */
    uint8_t  raw;                       /* last raw sample (1 = down)       */
    uint32_t raw_ms;                    /* time the raw sample last changed */
    uint8_t  stable;                    /* debounced state (1 = down)       */
} board_ind_key_t;

static board_ind_key_t s_ind_keys[2];

static void ind_key_reset(board_ind_key_t *k, GPIO_TypeDef *port, uint16_t pin,
                          uint8_t key)
{
    k->port = port;
    k->pin = pin;
    k->key = key;
    k->raw = 0u;
    k->raw_ms = 0u;
    k->stable = 0u;
}

static void ind_key_poll(board_ind_key_t *k, uint32_t now)
{
    uint8_t level = (HAL_GPIO_ReadPin(k->port, k->pin) == GPIO_PIN_RESET) ? 1u : 0u;

    if (level != k->raw) {
        k->raw = level;
        k->raw_ms = now;
    }
    if (level != k->stable &&
        (uint32_t)(now - k->raw_ms) >= BOARD_IND_DEBOUNCE_MS) {
        k->stable = level;
        if (level) {
            evq_push(k->key);           /* debounced press edge */
        } else {
            evq_push((uint8_t)(BOARD_KEY_RELEASE | k->key));
        }
    }
}

uint8_t Board_Key_Get(void)
{
    uint32_t now = HAL_GetTick();
    uint8_t i;

    keypad_poll(now);
    for (i = 0u; i < 2u; i++) {
        ind_key_poll(&s_ind_keys[i], now);
    }
    return evq_pop();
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
    evq_reset();
    s_key_irq = 0u;
    s_held_key = 0u;
    s_held_poll_ms = 0u;
    ind_key_reset(&s_ind_keys[0], KEY2_GPIO_Port, KEY2_Pin, BOARD_KEY_MINUS);
    ind_key_reset(&s_ind_keys[1], KEY1_GPIO_Port, KEY1_Pin, BOARD_KEY_PLUS);

    delay_ms(100u);                     /* CH455 power-up settling (ECG-IoT) */
    IIC_Init();                         /* PC14 = SCL, PC15 = SDA */
    CH455_init();                       /* blank digits, display + key scan on */
    (void)CH455_Key_Read();             /* clear a latched INT# from power-up */
    s_seg_shown = BOARD_SEG_BLANK;
    s_key_irq = 0u;

    LCD_Init();                         /* reset pulse + init sequence (~0.9 s) */
    LCD_Clear(0x0000u);                 /* remove power-up snow / noise */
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

void Board_Glyph16(int16_t x, int16_t y, uint16_t fg, uint16_t bg,
                   const uint8_t *bits32)
{
    if (bits32 == 0) return;
    LCD_DrawBitmap(x, y, 16u, 16u, bits32, fg, bg, LCD_MODE_OPAQUE);
}
