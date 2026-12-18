/* PC backend for board.h: renders the UI into a 240x240 RGB565 canvas.
 *
 * Linked into the native test DLLs together with App/Src/ui.c and the real
 * LCD font table (App/Drv/LCD/lcdfont.c), so glyph shapes, clipping and
 * colours match what board.c sends to the ST7789.  Besides drawing it keeps
 * statistics of every draw call (pixels, bytes, maximum single call, bytes
 * per EcgUi_Task() call) and a simulated millisecond clock for the
 * auto-repeat and long-press tests.
 */
#include "board.h"
#include "ui.h"
#include "lcdfont.h"

#include <stdint.h>
#include <string.h>

#ifdef _WIN32
#define PCB_EXPORT __declspec(dllexport)
#else
#define PCB_EXPORT
#endif

#define PCB_W BOARD_SCREEN_W
#define PCB_H BOARD_SCREEN_H

/* ops at least this large count as a full-area redraw (waveform area size) */
#define PCB_FULL_AREA_PX (240u * 96u)

static uint16_t s_canvas[PCB_H * PCB_W];
static uint32_t s_time_ms;

/* simulated inputs */
static uint16_t s_seg_value = BOARD_SEG_BLANK;
static uint32_t s_seg_updates;

/* draw statistics */
static uint32_t s_op_calls;
static uint32_t s_op_px;
static uint32_t s_op_text_calls;
static uint32_t s_op_rect_calls;
static uint32_t s_max_op_px;
static uint32_t s_full_ops;
static uint32_t s_task_calls;
static uint32_t s_task_px_total;
static uint32_t s_max_task_px;
static uint32_t s_max_task_ops;
static uint32_t s_task_calls_with_draw;

static void record_op(uint32_t px, int is_text)
{
    s_op_calls++;
    s_op_px += px;
    if (is_text) s_op_text_calls++;
    else s_op_rect_calls++;
    if (px > s_max_op_px) s_max_op_px = px;
    if (px >= PCB_FULL_AREA_PX) s_full_ops++;
}

static void put_px(int32_t x, int32_t y, uint16_t color)
{
    if (x < 0 || x >= PCB_W || y < 0 || y >= PCB_H) return;
    s_canvas[(uint32_t)y * PCB_W + (uint32_t)x] = color;
}

static void fill_rect_raw(int32_t x1, int32_t y1, int32_t x2, int32_t y2, uint16_t color)
{
    int32_t x, y;
    if (x1 < 0) x1 = 0;
    if (y1 < 0) y1 = 0;
    if (x2 > PCB_W - 1) x2 = PCB_W - 1;
    if (y2 > PCB_H - 1) y2 = PCB_H - 1;
    if (x1 > x2 || y1 > y2) return;
    for (y = y1; y <= y2; y++) {
        uint16_t *row = &s_canvas[(uint32_t)y * PCB_W];
        for (x = x1; x <= x2; x++) row[x] = color;
    }
    record_op((uint32_t)(x2 - x1 + 1) * (uint32_t)(y2 - y1 + 1), 0);
}

/* ------------------------------------------------------------------ board.h */
void Board_Init(void) { }

uint32_t Board_Millis(void)
{
    return s_time_ms;
}

uint8_t Board_Key_Get(void)
{
    return BOARD_KEY_NONE;      /* tests inject keys through EcgUi_InjectKey */
}

void Board_Seg_Show(uint16_t value)
{
    s_seg_value = value;
    s_seg_updates++;
}

void Board_FillRect(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    fill_rect_raw(x1, y1, x2, y2, color);
}

void Board_HLine(int16_t x1, int16_t x2, int16_t y, uint16_t color)
{
    if (x1 > x2) { int16_t t = x1; x1 = x2; x2 = t; }
    fill_rect_raw(x1, y, x2, y, color);
}

void Board_VLine(int16_t x, int16_t y1, int16_t y2, uint16_t color)
{
    if (y1 > y2) { int16_t t = y1; y1 = y2; y2 = t; }
    fill_rect_raw(x, y1, x, y2, color);
}

void Board_Line(int16_t x1, int16_t y1, int16_t x2, int16_t y2, uint16_t color)
{
    int32_t dx = x2 - x1, dy = y2 - y1;
    int32_t sx = (dx >= 0) ? 1 : -1, sy = (dy >= 0) ? 1 : -1;
    int32_t adx = (dx >= 0) ? dx : -dx, ady = (dy >= 0) ? dy : -dy;
    int32_t err = adx - ady, x = x1, y = y1;
    uint32_t n = 0u;
    for (;;) {
        put_px(x, y, color);
        n++;
        if (x == x2 && y == y2) break;
        if (2 * err >= -ady) { err -= ady; x += sx; }
        if (2 * err <= adx)  { err += adx; y += sy; }
    }
    record_op(n, 0);
}

void Board_Text(int16_t x, int16_t y, uint8_t size, uint16_t fg, uint16_t bg,
                const char *str)
{
    uint8_t cw, ch;
    if (str == 0) return;
    if (size != BOARD_TEXT_8x16 && size != BOARD_TEXT_16x32) return;
    cw = (uint8_t)(size >> 1);
    ch = size;
    while (*str != '\0') {
        uint8_t c = (uint8_t)*str;
        if (c >= LCD_ASCII_FIRST && c < LCD_ASCII_FIRST + LCD_ASCII_COUNT) {
            uint8_t idx = (uint8_t)(c - LCD_ASCII_FIRST);
            uint32_t px = 0u;
            uint8_t r, b;
            for (r = 0u; r < ch; r++) {
                for (b = 0u; b < cw; b++) {
                    uint8_t bit;
                    if (size == BOARD_TEXT_8x16) {
                        bit = (uint8_t)((ascii_1608[idx][r] >> (b & 7u)) & 1u);
                    } else {
                        bit = (uint8_t)((ascii_3216[idx][r * 2u + (b >> 3)] >> (b & 7u)) & 1u);
                    }
                    if ((int32_t)x + b < PCB_W && (int32_t)y + r < PCB_H) {
                        put_px((int32_t)x + b, (int32_t)y + r, bit ? fg : bg);
                        px++;
                    }
                }
            }
            record_op(px, 1);
        }
        x = (int16_t)(x + cw);
        str++;
    }
}

void Board_Glyph16(int16_t x, int16_t y, uint16_t fg, uint16_t bg,
                   const uint8_t *bits32)
{
    uint32_t px = 0u;
    uint8_t r, b;
    if (bits32 == 0) return;
    for (r = 0u; r < 16u; r++) {
        for (b = 0u; b < 16u; b++) {
            uint8_t bit = (uint8_t)((bits32[r * 2u + (b >> 3)] >> (b & 7u)) & 1u);
            if ((int32_t)x + b < PCB_W && (int32_t)y + r < PCB_H) {
                put_px((int32_t)x + b, (int32_t)y + r, bit ? fg : bg);
                px++;
            }
        }
    }
    record_op(px, 1);
}

/* ------------------------------------------------------------------ control API */
PCB_EXPORT void pc_ui_init(void)
{
    memset(s_canvas, 0, sizeof(s_canvas));
    s_time_ms = 0u;
    s_seg_value = BOARD_SEG_BLANK;
    s_seg_updates = 0u;
    s_op_calls = s_op_px = s_op_text_calls = s_op_rect_calls = 0u;
    s_max_op_px = s_full_ops = 0u;
    s_task_calls = s_task_px_total = s_max_task_px = s_max_task_ops = 0u;
    s_task_calls_with_draw = 0u;
    EcgUi_Init();
}

PCB_EXPORT void pc_ui_task(void)
{
    uint32_t calls0 = s_op_calls;
    uint32_t px0 = s_op_px;
    uint32_t dpx, dcalls;

    EcgUi_Task();

    dcalls = s_op_calls - calls0;
    dpx = s_op_px - px0;
    s_task_calls++;
    s_task_px_total += dpx;
    if (dcalls > 0u) s_task_calls_with_draw++;
    if (dpx > s_max_task_px) s_max_task_px = dpx;
    if (dcalls > s_max_task_ops) s_max_task_ops = dcalls;
}

/* Key injection pass-through: works for matrix keys 1..16 and independent
 * keys BOARD_KEY_MINUS (17) / BOARD_KEY_PLUS (18). */
PCB_EXPORT void pc_inject_key(uint8_t key) { EcgUi_InjectKey(key); }
PCB_EXPORT void pc_inject_release(uint8_t key) { EcgUi_InjectRelease(key); }

PCB_EXPORT void pc_get_state(uint8_t *page, uint8_t *sel, uint8_t *editing)
{
    ecg_ui_state_t st;
    EcgUi_GetState(&st);
    if (page) *page = st.page;
    if (sel) *sel = st.sel;
    if (editing) *editing = st.editing;
}

PCB_EXPORT uint8_t pc_busy(void) { return EcgUi_IsBusy(); }
PCB_EXPORT uint8_t pc_clipping(void) { return EcgUi_IsClipping(); }
PCB_EXPORT uint32_t pc_budget_bytes(void) { return EcgUi_DrawBudgetBytes(); }
PCB_EXPORT uint32_t pc_max_call_bytes(void) { return EcgUi_MaxDrawCallBytes(); }

PCB_EXPORT uint8_t pc_peek_row(uint8_t row, uint32_t *out30)
{
    return EcgUi_PeekRow(row, out30);
}

PCB_EXPORT void pc_set_time(uint32_t ms) { s_time_ms = ms; }
PCB_EXPORT uint32_t pc_get_time(void) { return s_time_ms; }
PCB_EXPORT uint16_t pc_seg_value(void) { return s_seg_value; }
PCB_EXPORT uint32_t pc_seg_updates(void) { return s_seg_updates; }

PCB_EXPORT uint16_t *pc_canvas(void) { return s_canvas; }
PCB_EXPORT uint32_t pc_canvas_pixels(void) { return (uint32_t)(PCB_W * PCB_H); }

PCB_EXPORT void pc_stats_reset(void)
{
    s_op_calls = s_op_px = s_op_text_calls = s_op_rect_calls = 0u;
    s_max_op_px = s_full_ops = 0u;
    s_task_calls = s_task_px_total = s_max_task_px = s_max_task_ops = 0u;
    s_task_calls_with_draw = 0u;
}

PCB_EXPORT uint32_t pc_stat_op_calls(void) { return s_op_calls; }
PCB_EXPORT uint32_t pc_stat_op_px(void) { return s_op_px; }
PCB_EXPORT uint32_t pc_stat_op_bytes(void) { return s_op_px * 2u; }
PCB_EXPORT uint32_t pc_stat_text_calls(void) { return s_op_text_calls; }
PCB_EXPORT uint32_t pc_stat_rect_calls(void) { return s_op_rect_calls; }
PCB_EXPORT uint32_t pc_stat_max_op_px(void) { return s_max_op_px; }
PCB_EXPORT uint32_t pc_stat_max_op_bytes(void) { return s_max_op_px * 2u; }
PCB_EXPORT uint32_t pc_stat_full_ops(void) { return s_full_ops; }
PCB_EXPORT uint32_t pc_stat_task_calls(void) { return s_task_calls; }
PCB_EXPORT uint32_t pc_stat_task_bytes(void) { return s_task_px_total * 2u; }
PCB_EXPORT uint32_t pc_stat_max_task_bytes(void) { return s_max_task_px * 2u; }
PCB_EXPORT uint32_t pc_stat_max_task_ops(void) { return s_max_task_ops; }
PCB_EXPORT uint32_t pc_stat_task_calls_with_draw(void) { return s_task_calls_with_draw; }
