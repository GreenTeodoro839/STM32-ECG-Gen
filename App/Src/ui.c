/**
 * ui.c - on-board user interface logic (hardware independent).
 *
 * Talks to the engine only through ecg_engine.h and to the hardware only
 * through board.h.  See ui.h for the key map and the page description.
 *
 * Rendering model
 * ---------------
 * The main page text is a grid of 15 rows x 30 half-width cells of 8x16 px.
 * ASCII characters take one cell (8x16); CJK characters are 16x16 glyphs from
 * ui_zh_font.h taking two cells: the left cell holds the Unicode codepoint,
 * the right cell holds UI_CP_WIDE_CONT.  All Chinese text comes from the
 * UI_STR_* UTF-8 macros of ui_zh_font.h; this source file is pure ASCII and
 * decodes UTF-8 into codepoints at runtime.
 *
 * Every EcgUi_Task() rebuilds the desired grid ("want") when something
 * changed (key event, engine setting, long-press progress) and draws only
 * the glyphs that differ from what is on the glass ("shown").  Each narrow
 * glyph is one Board_Text() call (128 px), each wide glyph one
 * Board_Glyph16() call (256 px).
 *
 * Rows 1..7 (y 16..127) are the waveform area.  x=0..25 is a fixed voltage
 * scale column; x=26..239 is a static, complete-cycle preview of the current
 * signal (like a benchtop function generator): an adaptive time window shows
 * at least one full rhythm pattern, the waveform is evaluated from the real
 * ecg_templates[] samples and current engine settings (amp/bias/hum/CI/
 * sequence/running) with 8 sub-samples per pixel column, and is painted once
 * over several EcgUi_Task() calls within the byte budget.  When the preview is
 * complete (WAVE_ST_DONE) no further waveform SPI traffic happens until an
 * engine parameter changes or the user returns from the help page, which
 * resets it to WAVE_ST_SCALE_CLEAR.  The engine display tap is left alone
 * (its ring drops new samples when full, harmlessly).
 *
 * A 6x6 heartbeat indicator in the header (x=122..127, y=5..10) blinks at the
 * effective heart rate while the output is running: bright for the first
 * 160 ms of each period, dim otherwise; a dark red dot when output is off.
 * It only draws when its state changes.
 *
 * The help page is painted by a separate incremental painter (background
 * chunks, box borders, then UTF-8 text items drawn one glyph at a time).
 *
 * Every board draw call is charged against a byte budget in EcgUi_Task():
 * px * 2 + 96 bytes per call.  When the budget is used up the painter
 * returns and resumes on the next call.
 */
#include "ui.h"
#include "board.h"
#include "ecg_engine.h"
#include "ecg_templates.h"
#include "ui_zh_font.h"

#include <stdio.h>
#include <string.h>

/* ------------------------------------------------------------------ layout */
#define UI_COLS              30u      /* 240 px / 8 px half-width cells     */
#define UI_ROWS              15u      /* 240 px / 16 px rows                */
#define UI_CHAR_W            8
#define UI_CHAR_H            16
#define UI_CHAR_PX           ((uint32_t)(UI_CHAR_W * UI_CHAR_H))

#define UI_WAVE_Y0           16       /* rows 1..7: y 16..127               */
#define UI_WAVE_H            112
#define UI_WAVE_X0           26       /* first waveform column (scale 0..25)*/
#define UI_WAVE_COLS         214      /* x = 26..239                        */
#define UI_WAVE_HGRID        5u
#define UI_WAVE_SUBSAMPLES   8u       /* sub-samples evaluated per column   */
#define UI_WAVE_MAX_BEATS    96u      /* beat schedule capacity             */
#define UI_TPL_DUR_MS        (1000.0f * (float)ECG_TPL_LEN / 360.0f) /* 800 ms */
#define UI_AFIB_START_IDX    8u       /* afib RR phase for a visibly irregular window */
#define UI_HB_X0             122
#define UI_HB_Y0             5
#define UI_HB_SIZE           6
#define UI_HB_ON_MS          160u

#define UI_REPEAT_DELAY_MS   400u
#define UI_REPEAT_PERIOD_MS  100u
#define UI_REPEAT_MAX_CATCHUP 64u
#define UI_LONG16_MS         2000u

/* Help page layout. */
#define UI_HELP_W            240
#define UI_HELP_BG_CHUNKS    60u      /* 15 rows x 4 chunks of 60 px        */
#define UI_HELP_BOXES        16u
#define UI_HELP_TEXT_ITEMS   36u

/* ------------------------------------------------------------ draw budget */
/* Charge model: 2 bytes per pixel + 96 bytes per board call for command /
 * address-window overhead. */
#define UI_OP_OVERHEAD_BYTES 96u
#define UI_DRAW_BUDGET_BYTES 7200u    /* per EcgUi_Task() call              */
#define UI_MAX_DRAW_CALL_BYTES 2400u  /* largest single board draw call     */
#define UI_COST_GLYPH        352u     /* 8x16 ASCII glyph: 128*2 + 96       */
#define UI_COST_WIDE         608u     /* 16x16 CJK glyph: 256*2 + 96        */

/* ------------------------------------------------------------------ colours */
#define UI_RGB565(r, g, b) ((uint16_t)((((uint16_t)(r) & 0xF8u) << 8) | \
                                       (((uint16_t)(g) & 0xFCu) << 3) | \
                                       ((uint16_t)(b) >> 3)))

#define COL_BG          UI_RGB565(0, 0, 0)
#define COL_TEXT        UI_RGB565(255, 255, 255)
#define COL_LABEL       UI_RGB565(148, 198, 232)
#define COL_HDR_BG      UI_RGB565(0, 44, 92)
#define COL_ON          UI_RGB565(96, 255, 128)
#define COL_OFF         UI_RGB565(255, 104, 72)
#define COL_CLIP_BG     UI_RGB565(255, 204, 0)
#define COL_CLIP_FG     UI_RGB565(0, 0, 0)
#define COL_SEL_BG      UI_RGB565(255, 255, 255)
#define COL_SEL_FG      UI_RGB565(0, 0, 0)
#define COL_INPUT_BG    UI_RGB565(255, 196, 0)
#define COL_INPUT_FG    UI_RGB565(0, 0, 0)
#define COL_AMBER       UI_RGB565(255, 196, 0)
#define COL_MUTED       UI_RGB565(130, 138, 146)
#define COL_HINT        UI_RGB565(150, 168, 176)
#define COL_FOOT_BG     UI_RGB565(20, 28, 36)
#define COL_FOOT_FG     UI_RGB565(190, 220, 228)
#define COL_WAVE        UI_RGB565(96, 255, 128)
#define COL_GRID        UI_RGB565(0, 104, 112)
#define COL_SCALE       UI_RGB565(0, 176, 184)
#define COL_AXIS        UI_RGB565(96, 104, 112)
#define COL_BORDER      UI_RGB565(96, 116, 124)
#define COL_HELP_KEY    UI_RGB565(120, 224, 232)
#define COL_HELP_FG     UI_RGB565(255, 255, 255)
#define COL_HB_DIM      UI_RGB565(20, 72, 48)
#define COL_HB_OFF      UI_RGB565(64, 28, 28)

/* ------------------------------------------------------------- text model */
typedef struct {
    uint32_t cp;
    uint16_t fg;
    uint16_t bg;
    uint8_t  valid;
} ui_cell_t;

static ui_cell_t s_want[UI_ROWS][UI_COLS];    /* desired content            */
static ui_cell_t s_shown[UI_ROWS][UI_COLS];   /* content currently on glass */

/* -------------------------------------------------------------- UI state */
static uint8_t s_page;        /* ecg_ui_page_t */
static uint8_t s_sel;         /* main page row 0..4 */
static uint8_t s_editing;     /* 1 while a numeric draft is active */
static char    s_edit_buf[8]; /* numeric draft, NUL terminated */
static uint8_t s_edit_len;
static uint8_t s_text_dirty;

/* Snapshot of the engine getters, only used to notice external (USB)
 * changes; the screen content is always rebuilt from the getters. */
typedef struct {
    float    amp;
    float    bias;
    float    hum;
    float    hr;
    float    ci;
    uint8_t  rhythm;
    uint8_t  running;
    uint8_t  seqlen;
    uint8_t  tpl[ECG_SEQ_MAX];
    float    rr[ECG_SEQ_MAX];
} ui_snapshot_t;

static ui_snapshot_t s_snap;
static uint8_t s_snap_valid;

/* ----------------------------------------------------------------- key queue */
#define UI_KEYQ_SIZE 32u
static uint8_t s_keyq[UI_KEYQ_SIZE];
static uint8_t s_keyq_head;
static uint8_t s_keyq_tail;

/* ----------------------------------------------------------------- hold state */
static uint8_t  s_rep_key;       /* key auto-repeating (0 = none) */
static uint32_t s_rep_next_ms;
static uint8_t  s_lp16_active;   /* 16 is down */
static uint8_t  s_lp16_fired;    /* long press already restored defaults */
static uint32_t s_lp16_t0_ms;

/* ----------------------------------------------------------------- waveform */
#define WAVE_ST_SCALE_CLEAR  0u
#define WAVE_ST_SCALE_TEXT   1u
#define WAVE_ST_PREVIEW      2u
#define WAVE_ST_DONE         3u

typedef struct {
    float   t_ms;                 /* beat start time relative to window start */
    uint8_t tpl;                  /* ecg_tpl_id_t                              */
} ui_beat_t;

static uint8_t  s_wave_state;
static uint8_t  s_wave_prepared;  /* model + schedule built for this redraw */
static uint8_t  s_scale_col;      /* SCALE_CLEAR: next column 0..25 */
static uint8_t  s_axis_done;      /* SCALE_CLEAR: axis x=25 drawn */
static uint8_t  s_scale_text_idx; /* SCALE_TEXT: next label 0..2 */
static uint8_t  s_col_rel;        /* PREVIEW: next relative column 0..213 */
static uint8_t  s_have_prev;      /* previous column endpoint valid */
static int16_t  s_prev_y;         /* endpoint of the previous column */

/* Static preview model, rebuilt in wave_prepare() whenever the preview is
 * reset (engine parameter change or return from the help page). */
static ui_beat_t s_beats[UI_WAVE_MAX_BEATS];
static uint8_t   s_beat_count;
static float     s_wave_twin_ms;
static float     s_wave_mid_q;
static float     s_wave_span_q;
static uint8_t   s_wave_running;
static float     s_wave_amp;
static float     s_wave_bias;
static float     s_wave_hum;
static ecg_rhythm_t s_wave_rhythm;
static float     s_preview_rr_nom;
static uint8_t   s_pat_len_cur;
static uint8_t   s_pat_tpl_cur[ECG_SEQ_MAX];
static float     s_pat_iv_cur[ECG_SEQ_MAX];

/* Header heartbeat indicator state: 0xFF forces the next draw. */
static uint8_t s_hb_drawn = 0xFFu;

/* ----------------------------------------------------------------- help page */
#define HELP_PHASE_BG    0u
#define HELP_PHASE_BOX   1u
#define HELP_PHASE_TEXT  2u
#define HELP_PHASE_DONE  3u

typedef struct {
    const char *text;
    int16_t     x;
    int16_t     y;
    uint16_t    fg;
    uint16_t    bg;
} ui_help_item_t;

static ui_help_item_t s_help_items[UI_HELP_TEXT_ITEMS];
static uint8_t s_help_item_count;
static char    s_help_kbuf[16][6];
static char    s_help_digit_buf[10][12];

static uint8_t  s_help_phase;
static uint8_t  s_help_chunk;     /* BG: 0..59 */
static uint8_t  s_help_box;       /* BOX: 0..15 */
static uint8_t  s_help_item;      /* TEXT: current item */
static uint16_t s_help_byte;      /* TEXT: byte index in current item */
static int16_t  s_help_x;         /* TEXT: current pen x */
static int16_t  s_help_y;         /* TEXT: current pen y */
static uint16_t s_help_fg;
static uint16_t s_help_bg;

/* ----------------------------------------------------------------- budget */
static uint32_t s_budget;         /* byte units left in this EcgUi_Task call */

static uint32_t ui_cost_px(uint32_t px)
{
    return px * 2u + UI_OP_OVERHEAD_BYTES;
}

/* Forward declarations for functions used across sections. */
static void wave_reset(void);
static void help_init(void);
static void ui_action(uint8_t key);
static uint32_t ui_calc_twin_ms(void);
static uint8_t ui_hb_want(uint32_t now);

static void ui_keyq_push(uint8_t ev)
{
    uint8_t next = (uint8_t)((s_keyq_head + 1u) % UI_KEYQ_SIZE);
    if (next == s_keyq_tail) return;        /* full: drop newest event */
    s_keyq[s_keyq_head] = ev;
    s_keyq_head = next;
}

static uint8_t ui_keyq_pop(void)
{
    uint8_t ev;
    if (s_keyq_tail == s_keyq_head) return 0u;
    ev = s_keyq[s_keyq_tail];
    s_keyq_tail = (uint8_t)((s_keyq_tail + 1u) % UI_KEYQ_SIZE);
    return ev;
}

/* ------------------------------------------------------------- UTF-8 helpers */
/* Decode the next UTF-8 sequence at s; returns its byte length (1..4) and
 * writes the Unicode codepoint.  Invalid bytes decode as themselves. */
static uint8_t ui_utf8_decode(const char *s, uint32_t *out_cp)
{
    const uint8_t *p = (const uint8_t *)s;
    uint8_t b0 = p[0];

    if (b0 < 0x80u) {
        *out_cp = (uint32_t)b0;
        return 1u;
    }
    if ((b0 & 0xE0u) == 0xC0u && (p[1] & 0xC0u) == 0x80u) {
        *out_cp = (((uint32_t)(b0 & 0x1Fu)) << 6) |
                  (uint32_t)(p[1] & 0x3Fu);
        return 2u;
    }
    if ((b0 & 0xF0u) == 0xE0u && (p[1] & 0xC0u) == 0x80u &&
        (p[2] & 0xC0u) == 0x80u) {
        *out_cp = (((uint32_t)(b0 & 0x0Fu)) << 12) |
                  (((uint32_t)(p[1] & 0x3Fu)) << 6) |
                  (uint32_t)(p[2] & 0x3Fu);
        return 3u;
    }
    if ((b0 & 0xF8u) == 0xF0u && (p[1] & 0xC0u) == 0x80u &&
        (p[2] & 0xC0u) == 0x80u && (p[3] & 0xC0u) == 0x80u) {
        *out_cp = (((uint32_t)(b0 & 0x07u)) << 18) |
                  (((uint32_t)(p[1] & 0x3Fu)) << 12) |
                  (((uint32_t)(p[2] & 0x3Fu)) << 6) |
                  (uint32_t)(p[3] & 0x3Fu);
        return 4u;
    }
    *out_cp = (uint32_t)b0;
    return 1u;
}

/* Display width in half-width columns: ASCII 1, non-ASCII (wide) 2. */
static uint16_t ui_utf8_width(const char *s)
{
    uint16_t w = 0u;
    uint32_t cp;
    uint8_t n;

    while (*s != '\0') {
        n = ui_utf8_decode(s, &cp);
        w = (uint16_t)(w + ((cp >= 0x80u) ? 2u : 1u));
        s += n;
    }
    return w;
}

/* ----------------------------------------------------------------- text helpers */
static void want_fill_row(uint8_t r, uint16_t fg, uint16_t bg)
{
    uint8_t c;
    for (c = 0u; c < UI_COLS; c++) {
        s_want[r][c].cp = (uint32_t)' ';
        s_want[r][c].fg = fg;
        s_want[r][c].bg = bg;
        s_want[r][c].valid = 1u;
    }
}

/* Place a string at half-column position col.  Non-ASCII codepoints occupy
 * two cells: the codepoint and UI_CP_WIDE_CONT. */
static void want_utf8_at(uint8_t r, int16_t col, const char *s,
                         uint16_t fg, uint16_t bg)
{
    uint32_t cp;
    uint8_t n;

    while (*s != '\0') {
        n = ui_utf8_decode(s, &cp);
        if (cp >= 0x80u) {
            if (col >= 0 && col + 1 < (int16_t)UI_COLS) {
                s_want[r][(uint8_t)col].cp = cp;
                s_want[r][(uint8_t)col].fg = fg;
                s_want[r][(uint8_t)col].bg = bg;
                s_want[r][(uint8_t)col].valid = 1u;
                s_want[r][(uint8_t)(col + 1)].cp = UI_CP_WIDE_CONT;
                s_want[r][(uint8_t)(col + 1)].fg = fg;
                s_want[r][(uint8_t)(col + 1)].bg = bg;
                s_want[r][(uint8_t)(col + 1)].valid = 1u;
            }
            col = (int16_t)(col + 2);
        } else {
            if (col >= 0 && col < (int16_t)UI_COLS) {
                s_want[r][(uint8_t)col].cp = cp;
                s_want[r][(uint8_t)col].fg = fg;
                s_want[r][(uint8_t)col].bg = bg;
                s_want[r][(uint8_t)col].valid = 1u;
            }
            col = (int16_t)(col + 1);
        }
        s += n;
    }
}

/* Right-align a string so it ends at column 29 exclusive (last cell 28). */
static void want_utf8_right(uint8_t r, const char *s, uint16_t fg, uint16_t bg)
{
    uint16_t w = ui_utf8_width(s);
    int16_t col = (int16_t)(29 - (int16_t)w);
    if (col < 0) col = 0;
    want_utf8_at(r, col, s, fg, bg);
}

/* ----------------------------------------------------------------- formatting */
/* Mean bpm of the custom sequence, computed like the 7-segment display. */
static uint32_t ui_custom_mean_bpm(void)
{
    uint8_t len = EcgEngine_GetSeqLen();
    uint32_t sum = 0u;
    uint32_t mean = 0u;
    uint8_t i;

    if (len < 1u) len = 1u;
    if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
    for (i = 0u; i < len; i++) {
        ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
        float rr = 0.0f;
        int ms;
        EcgEngine_GetSeqSlot(i, &tpl, &rr);
        ms = (int)(rr + 0.5f);
        if (ms < 1) ms = 1;
        sum += (uint32_t)ms;
    }
    if (sum > 0u) {
        mean = (60000u * (uint32_t)len + sum / 2u) / sum;
    }
    if (mean > 999u) mean = 999u;
    return mean;
}

/* Format volts as "<x.xx> <unit>" using integer centi-volts. */
static void ui_fmt_volts(char *out, size_t n, float v, const char *unit)
{
    int cv = (int)(v * 100.0f + 0.5f);
    if (cv < 0) cv = 0;
    (void)snprintf(out, n, "%d.%02d %s", cv / 100, cv % 100, unit);
}

static const char *const s_rhythm_names[9] = {
    UI_STR_RHYTHM_1, UI_STR_RHYTHM_2, UI_STR_RHYTHM_3,
    UI_STR_RHYTHM_4, UI_STR_RHYTHM_5, UI_STR_RHYTHM_6,
    UI_STR_RHYTHM_7, UI_STR_RHYTHM_8, UI_STR_RHYTHM_9
};

/* ----------------------------------------------------------------- desired rows */
static void ui_build_main(uint32_t now)
{
    char buf[96];
    char ebuf[64];
    char bar[5];
    char wbuf[12];
    uint32_t twin;
    uint32_t tenths;
    uint16_t lw;
    uint16_t ww;
    int16_t left_col;
    int16_t right_col;
    const char *line;
    const char *label_str;
    const char *unit;
    const char *range;
    uint16_t val_fg;
    uint16_t hint_fg;
    uint8_t i;
    uint8_t r;
    uint8_t k;
    uint8_t running;
    uint8_t clip;
    uint8_t rhythm_idx;
    uint8_t is_custom;
    uint32_t elapsed;
    uint32_t filled;
    ecg_rhythm_t rhythm;

    running = EcgEngine_IsRunning();
    clip = EcgUi_IsClipping();
    rhythm = EcgEngine_GetRhythm();
    is_custom = (uint8_t)(rhythm == ECG_RHYTHM_CUSTOM);
    rhythm_idx = (uint8_t)rhythm;
    if (rhythm_idx >= (uint8_t)ECG_RHYTHM_COUNT) rhythm_idx = 0u;

    for (r = 0u; r < UI_ROWS; r++) {
        want_fill_row(r, COL_TEXT, COL_BG);
    }

    /* Header row 0: title, output state, rail-clip marker. */
    want_fill_row(0u, COL_TEXT, COL_HDR_BG);
    want_utf8_at(0u, 0, UI_STR_TITLE, COL_TEXT, COL_HDR_BG);
    if (running) {
        want_utf8_at(0u, 17, UI_STR_OUT_ON, COL_ON, COL_HDR_BG);
    } else {
        want_utf8_at(0u, 17, UI_STR_OUT_OFF, COL_OFF, COL_HDR_BG);
    }
    if (clip) {
        want_utf8_at(0u, 26, UI_STR_CLIP, COL_CLIP_FG, COL_CLIP_BG);
    }

    /* Parameter rows 8..12 (sel 0..4). */
    for (i = 0u; i < 5u; i++) {
        r = (uint8_t)(8u + i);
        label_str = UI_STR_LABEL_HUM;
        val_fg = COL_TEXT;
        buf[0] = '\0';

        switch (i) {
        case 0u:
            label_str = UI_STR_LABEL_RHYTHM;
            (void)snprintf(buf, sizeof(buf), "%u %s",
                           (unsigned)(rhythm_idx + 1u),
                           s_rhythm_names[rhythm_idx]);
            break;
        case 1u:
            label_str = UI_STR_LABEL_HR;
            if (is_custom) {
                (void)snprintf(buf, sizeof(buf), "%s %u",
                               UI_STR_SEQ_MEAN,
                               (unsigned)ui_custom_mean_bpm());
                val_fg = COL_MUTED;
            } else {
                (void)snprintf(buf, sizeof(buf), "%d %s",
                               (int)(EcgEngine_GetHeartRate() + 0.5f),
                               UI_STR_UNIT_BPM);
            }
            break;
        case 2u:
            label_str = UI_STR_LABEL_AMP;
            ui_fmt_volts(buf, sizeof(buf), EcgEngine_GetAmplitude(), "Vpp");
            break;
        case 3u:
            label_str = UI_STR_LABEL_BIAS;
            ui_fmt_volts(buf, sizeof(buf), EcgEngine_GetBias(), "V");
            break;
        default:
            label_str = UI_STR_LABEL_HUM;
            ui_fmt_volts(buf, sizeof(buf), EcgEngine_GetHum(), "Vpp");
            break;
        }

        if (s_sel == i) {
            want_fill_row(r, COL_SEL_FG, COL_SEL_BG);
            want_utf8_at(r, 1, label_str, COL_SEL_FG, COL_SEL_BG);
            if (s_editing) {
                if (i == 1u) unit = UI_STR_UNIT_BPM;
                else if (i == 3u) unit = "V";
                else unit = "Vpp";
                (void)snprintf(ebuf, sizeof(ebuf), " %s_ %s", s_edit_buf, unit);
                want_utf8_right(r, ebuf, COL_INPUT_FG, COL_INPUT_BG);
            } else {
                /* A muted value (the custom-rhythm HR mean, derived from the
                 * sequence) stays muted on the selected row as well. */
                want_utf8_right(r, buf,
                                (val_fg == COL_MUTED) ? COL_MUTED : COL_SEL_FG,
                                COL_SEL_BG);
            }
        } else {
            want_utf8_at(r, 1, label_str, COL_LABEL, COL_BG);
            want_utf8_right(r, buf, val_fg, COL_BG);
        }
    }

    /* Row 13: long-press progress, editing range or idle hint. */
    line = UI_STR_HINT_NUM;
    hint_fg = COL_HINT;
    buf[0] = '\0';
    if (s_lp16_active && s_page == ECG_UI_PAGE_MAIN) {
        elapsed = now - s_lp16_t0_ms;
        if (s_lp16_fired) {
            filled = 4u;
        } else {
            filled = elapsed / 500u;
            if (filled > 4u) filled = 4u;
        }
        for (k = 0u; k < 4u; k++) {
            bar[k] = (k < filled) ? '#' : ' ';
        }
        bar[4] = '\0';
        (void)snprintf(buf, sizeof(buf), "%s [%s]", UI_STR_HOLD_RESET, bar);
        line = buf;
        hint_fg = COL_AMBER;
    } else if (s_editing) {
        range = "0-3.3";
        switch (s_sel) {
        case 1u: range = "30-200";   break;
        case 2u: range = "0.1-3.3";  break;
        case 3u: range = "0-3.3";    break;
        case 4u: range = "0-3.3";    break;
        default: break;
        }
        (void)snprintf(buf, sizeof(buf), "%s %s", UI_STR_INPUT_HINT, range);
        line = buf;
        hint_fg = COL_AMBER;
    } else {
        if (s_sel == 0u) {
            line = UI_STR_HINT_RHYTHM;
        } else if (s_sel == 1u && is_custom) {
            line = UI_STR_HINT_CUSTOM_HR;
        } else {
            line = UI_STR_HINT_NUM;
        }
        hint_fg = COL_HINT;
    }
    /* Row 13: left prompt/hint, right-aligned preview window width.
     * Indent the prompt by one column like rows 8..12; if the longest prompt
     * (custom-HR hint) plus the window label does not fit, start at column 0
     * and finally abbreviate the window label to whole seconds. */
    twin = ui_calc_twin_ms();
    tenths = (twin + 50u) / 100u;
    (void)snprintf(wbuf, sizeof(wbuf), "%u.%us",
                   (unsigned)(tenths / 10u), (unsigned)(tenths % 10u));
    lw = ui_utf8_width(line);
    ww = ui_utf8_width(wbuf);
    left_col = 1;
    if ((uint16_t)left_col + lw + ww > (uint16_t)UI_COLS) {
        left_col = 0;
    }
    if (lw + ww > (uint16_t)UI_COLS) {
        uint32_t secs = (twin + 500u) / 1000u;
        (void)snprintf(wbuf, sizeof(wbuf), "%us", (unsigned)secs);
        ww = ui_utf8_width(wbuf);
        left_col = 0;
    }
    right_col = (int16_t)((uint16_t)UI_COLS - ww);
    want_fill_row(13u, hint_fg, COL_BG);
    want_utf8_at(13u, left_col, line, hint_fg, COL_BG);
    if (ww > 0u && (int16_t)(left_col + (int16_t)lw) <= right_col) {
        want_utf8_at(13u, right_col, wbuf, COL_HINT, COL_BG);
    }

    /* Row 14: fixed footer. */
    want_fill_row(14u, COL_FOOT_FG, COL_FOOT_BG);
    want_utf8_at(14u, 0, UI_STR_FOOTER_MAIN, COL_FOOT_FG, COL_FOOT_BG);
}

/* ----------------------------------------------------------------- engine snapshot */
static void ui_read_snapshot(ui_snapshot_t *s)
{
    uint8_t i, len;

    memset(s, 0, sizeof(*s));
    s->amp = EcgEngine_GetAmplitude();
    s->bias = EcgEngine_GetBias();
    s->hum = EcgEngine_GetHum();
    s->hr = EcgEngine_GetHeartRate();
    s->ci = EcgEngine_GetCouplingMs();
    s->rhythm = (uint8_t)EcgEngine_GetRhythm();
    s->running = EcgEngine_IsRunning();
    len = EcgEngine_GetSeqLen();
    s->seqlen = len;
    if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
    for (i = 0u; i < len; i++) {
        ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
        float rr = 0.0f;
        EcgEngine_GetSeqSlot(i, &tpl, &rr);
        s->tpl[i] = (uint8_t)tpl;
        s->rr[i] = rr;
    }
}

/* ----------------------------------------------------------------- editing */
static void ui_cancel_edit(void)
{
    s_editing = 0u;
    s_edit_len = 0u;
    s_edit_buf[0] = '\0';
    s_text_dirty = 1u;
}

static void ui_input_char(char ch)
{
    uint8_t i;
    int8_t dotpos;
    uint8_t frac;

    if (s_sel < 1u || s_sel > 4u) return;
    if (s_sel == 1u && EcgEngine_GetRhythm() == ECG_RHYTHM_CUSTOM) return;

    if (s_sel == 1u) {
        /* HR: digits only, max 3 digits. */
        if (ch < '0' || ch > '9') return;
        if (s_edit_len >= 3u) return;
        s_edit_buf[s_edit_len] = ch;
        s_edit_len++;
        s_edit_buf[s_edit_len] = '\0';
        s_editing = 1u;
        s_text_dirty = 1u;
        return;
    }

    /* AMP / BIAS / HUM: digits and '.', max 5 chars, max 2 decimals. */
    if (!((ch >= '0' && ch <= '9') || ch == '.')) return;
    if (s_edit_len >= 5u) return;

    if (ch == '.') {
        if (s_edit_len == 0u) {
            s_edit_buf[0] = '0';
            s_edit_buf[1] = '.';
            s_edit_len = 2u;
            s_edit_buf[2] = '\0';
            s_editing = 1u;
            s_text_dirty = 1u;
            return;
        }
        for (i = 0u; i < s_edit_len; i++) {
            if (s_edit_buf[i] == '.') return;       /* duplicate '.' */
        }
        s_edit_buf[s_edit_len] = '.';
        s_edit_len++;
        s_edit_buf[s_edit_len] = '\0';
        s_editing = 1u;
        s_text_dirty = 1u;
        return;
    }

    dotpos = -1;
    for (i = 0u; i < s_edit_len; i++) {
        if (s_edit_buf[i] == '.') dotpos = (int8_t)i;
    }
    if (dotpos >= 0) {
        frac = (uint8_t)(s_edit_len - (uint8_t)dotpos - 1u);
        if (frac >= 2u) return;                     /* max 2 decimals */
    }
    s_edit_buf[s_edit_len] = ch;
    s_edit_len++;
    s_edit_buf[s_edit_len] = '\0';
    s_editing = 1u;
    s_text_dirty = 1u;
}

static void ui_backspace(void)
{
    if (!s_editing) return;
    if (s_edit_len > 0u) {
        s_edit_len--;
        s_edit_buf[s_edit_len] = '\0';
    }
    if (s_edit_len == 0u) {
        s_editing = 0u;
    }
    s_text_dirty = 1u;
}

static int ui_parse_int(const char *s)
{
    int v = 0;
    while (*s != '\0') {
        if (*s >= '0' && *s <= '9') {
            v = v * 10 + (int)(*s - '0');
        }
        s++;
    }
    return v;
}

/* Parse a decimal like "1.5" into hundredths: "1.5" -> 150. */
static int ui_parse_centi(const char *s)
{
    int ip = 0;
    int frac = 0;
    int seen_dot = 0;
    int frac_digits = 0;

    while (*s != '\0') {
        if (*s == '.') {
            if (!seen_dot) seen_dot = 1;
        } else if (*s >= '0' && *s <= '9') {
            if (!seen_dot) {
                ip = ip * 10 + (int)(*s - '0');
            } else if (frac_digits == 0) {
                frac = (int)(*s - '0') * 10;
                frac_digits = 1;
            } else if (frac_digits == 1) {
                frac += (int)(*s - '0');
                frac_digits = 2;
            }
        }
        s++;
    }
    return ip * 100 + frac;
}

static void ui_confirm_edit(void)
{
    if (!s_editing) return;
    if (s_edit_len == 0u || (s_edit_len == 1u && s_edit_buf[0] == '.')) {
        ui_cancel_edit();
        return;
    }
    if (s_sel == 1u) {
        if (EcgEngine_GetRhythm() != ECG_RHYTHM_CUSTOM) {
            int bpm = ui_parse_int(s_edit_buf);
            EcgEngine_SetHeartRate((float)bpm);
        }
    } else {
        int centi = ui_parse_centi(s_edit_buf);
        float v = (float)centi / 100.0f;
        switch (s_sel) {
        case 2u: EcgEngine_SetAmplitude(v); break;
        case 3u: EcgEngine_SetBias(v); break;
        case 4u: EcgEngine_SetHum(v); break;
        default: break;
        }
    }
    ui_cancel_edit();
}

static void ui_step_volts(float cur, int delta_centi, int lo, int hi,
                          void (*setter)(float))
{
    int c = (int)(cur * 100.0f + 0.5f) + delta_centi;
    if (c < lo) c = lo;
    if (c > hi) c = hi;
    setter((float)c / 100.0f);
}

static void ui_step_key(int dir)
{
    if (s_sel == 0u) {
        int r = (int)EcgEngine_GetRhythm();
        r += dir;
        if (r < 0) r = (int)ECG_RHYTHM_COUNT - 1;
        if (r >= (int)ECG_RHYTHM_COUNT) r = 0;
        EcgEngine_SetRhythm((ecg_rhythm_t)r);
        s_text_dirty = 1u;
        return;
    }
    if (s_editing) ui_cancel_edit();

    if (s_sel == 1u) {
        int bpm;
        if (EcgEngine_GetRhythm() == ECG_RHYTHM_CUSTOM) return;
        bpm = (int)(EcgEngine_GetHeartRate() + 0.5f) + dir;
        if (bpm < (int)ECG_HR_MIN_BPM) bpm = (int)ECG_HR_MIN_BPM;
        if (bpm > (int)ECG_HR_MAX_BPM) bpm = (int)ECG_HR_MAX_BPM;
        EcgEngine_SetHeartRate((float)bpm);
        s_text_dirty = 1u;
        return;
    }
    switch (s_sel) {
    case 2u:
        ui_step_volts(EcgEngine_GetAmplitude(), dir * 5, 10, 330,
                      EcgEngine_SetAmplitude);
        break;
    case 3u:
        ui_step_volts(EcgEngine_GetBias(), dir * 5, 0, 330,
                      EcgEngine_SetBias);
        break;
    case 4u:
        ui_step_volts(EcgEngine_GetHum(), dir * 5, 0, 330,
                      EcgEngine_SetHum);
        break;
    default:
        break;
    }
    s_text_dirty = 1u;
}

static int ui_key_digit(uint8_t key)
{
    switch (key) {
    case 1u:  return 1;
    case 2u:  return 2;
    case 3u:  return 3;
    case 5u:  return 4;
    case 6u:  return 5;
    case 7u:  return 6;
    case 9u:  return 7;
    case 10u: return 8;
    case 11u: return 9;
    case 14u: return 0;
    default:  return -1;
    }
}

/* ----------------------------------------------------------------- pages */
static void ui_invalidate_all_text(void)
{
    uint8_t r, c;
    for (r = 0u; r < UI_ROWS; r++) {
        for (c = 0u; c < UI_COLS; c++) {
            s_shown[r][c].valid = 0u;
        }
    }
}

static void ui_open_help(void)
{
    s_page = ECG_UI_PAGE_HELP;
    s_rep_key = 0u;
    s_lp16_active = 0u;
    s_lp16_fired = 0u;
    s_editing = 0u;
    s_edit_len = 0u;
    s_edit_buf[0] = '\0';
    wave_reset();
    help_init();
}

static void ui_close_help(void)
{
    s_page = ECG_UI_PAGE_MAIN;
    ui_invalidate_all_text();
    wave_reset();
    s_hb_drawn = 0xFFu;         /* help paint covered the header dot */
    s_text_dirty = 1u;
    s_rep_key = 0u;
    s_lp16_active = 0u;
    s_lp16_fired = 0u;
}

static void ui_action(uint8_t key)
{
    int d;

    switch (key) {
    case 4u:
        if (s_editing) ui_cancel_edit();
        s_sel = (uint8_t)((s_sel + 4u) % 5u);
        s_text_dirty = 1u;
        break;
    case 8u:
        if (s_editing) ui_cancel_edit();
        s_sel = (uint8_t)((s_sel + 1u) % 5u);
        s_text_dirty = 1u;
        break;
    case 17u:
        ui_step_key(-1);
        break;
    case 18u:
        ui_step_key(1);
        break;
    case 12u:
        if (s_editing) {
            ui_backspace();
        } else {
            ui_open_help();
        }
        break;
    case 15u:
        if (s_editing) ui_confirm_edit();
        break;
    case 13u:
        if (s_sel >= 1u && s_sel <= 4u) {
            ui_input_char('.');
        }
        break;
    default:
        d = ui_key_digit(key);
        if (d >= 0) {
            if (s_sel == 0u) {
                if (d >= 1 && d <= 9) {
                    EcgEngine_SetRhythm((ecg_rhythm_t)(d - 1));
                    s_text_dirty = 1u;
                }
            } else {
                ui_input_char((char)('0' + d));
            }
        }
        break;
    }
}

static void ui_restore_defaults(void)
{
    uint8_t i;

    /* Same values EcgEngine_Init() installs as power-on defaults. */
    EcgEngine_SetAmplitude(ECG_AMP_DEFAULT_VPP);
    EcgEngine_SetBias(ECG_BIAS_DEFAULT_V);
    EcgEngine_SetHum(0.0f);
    EcgEngine_SetHeartRate(ECG_HR_DEFAULT_BPM);
    EcgEngine_SetCouplingMs(ECG_CI_DEFAULT_MS);
    EcgEngine_SetRhythm(ECG_RHYTHM_NORMAL);
    for (i = 0u; i < (uint8_t)ECG_SEQ_MAX; i++) {
        EcgEngine_SetSeqSlot(i, ECG_TPL_NORMAL, 800.0f);
    }
    EcgEngine_SetSeqSlot(2u, ECG_TPL_PVC, 400.0f);
    EcgEngine_SetSeqSlot(3u, ECG_TPL_NORMAL, 1250.0f);
    EcgEngine_SetSeqLen(4u);
    EcgEngine_SetRunning(1u);
    EcgEngine_SetStreaming(1u);

    s_editing = 0u;
    s_edit_len = 0u;
    s_edit_buf[0] = '\0';
    s_text_dirty = 1u;
}

/* ----------------------------------------------------------------- key events */
static void ui_handle_event(uint8_t ev, uint32_t now)
{
    uint8_t key;

    if ((ev & BOARD_KEY_RELEASE) != 0u) {
        key = (uint8_t)(ev & 0x7Fu);
        if (key == 0u) {
            /* Legacy release 0: clear repeat and long-press tracking. */
            if (s_lp16_active) s_text_dirty = 1u;
            s_rep_key = 0u;
            s_lp16_active = 0u;
            s_lp16_fired = 0u;
            return;
        }
        if (s_rep_key != 0u && key == s_rep_key) {
            s_rep_key = 0u;
        }
        if (key == 16u && s_lp16_active) {
            uint8_t fired = s_lp16_fired;
            s_lp16_active = 0u;
            s_lp16_fired = 0u;
            if (!fired && s_page == ECG_UI_PAGE_MAIN) {
                EcgEngine_SetRunning((uint8_t)!EcgEngine_IsRunning());
            }
            s_text_dirty = 1u;
        }
        return;
    }

    key = ev;
    if (key < 1u || key > 18u) return;

    /* Any new press cancels the previous repeat tracking. */
    s_rep_key = 0u;

    if (s_page == ECG_UI_PAGE_HELP) {
        /* Any key press returns to the main page with no other action. */
        ui_close_help();
        return;
    }

    if (key == 16u) {
        s_lp16_active = 1u;
        s_lp16_fired = 0u;
        s_lp16_t0_ms = now;
        s_text_dirty = 1u;
        return;
    }

    /* Another key while 16 is down cancels the pending long press. */
    if (s_lp16_active) {
        s_lp16_active = 0u;
        s_lp16_fired = 0u;
        s_text_dirty = 1u;
    }

    ui_action(key);

    if (key == 4u || key == 8u || key == 17u || key == 18u) {
        s_rep_key = key;
        s_rep_next_ms = now + UI_REPEAT_DELAY_MS;
    }
}

/* ----------------------------------------------------------------- help page */
static const char *help_func_string(uint8_t idx)
{
    switch (idx) {
    case 0u:  return s_help_digit_buf[1];   /* K1  */
    case 1u:  return s_help_digit_buf[2];   /* K2  */
    case 2u:  return s_help_digit_buf[3];   /* K3  */
    case 3u:  return UI_STR_HELP_UP;        /* K4  */
    case 4u:  return s_help_digit_buf[4];   /* K5  */
    case 5u:  return s_help_digit_buf[5];   /* K6  */
    case 6u:  return s_help_digit_buf[6];   /* K7  */
    case 7u:  return UI_STR_HELP_DOWN;      /* K8  */
    case 8u:  return s_help_digit_buf[7];   /* K9  */
    case 9u:  return s_help_digit_buf[8];   /* K10 */
    case 10u: return s_help_digit_buf[9];   /* K11 */
    case 11u: return UI_STR_HELP_BACK;      /* K12 */
    case 12u: return UI_STR_HELP_DOT;       /* K13 */
    case 13u: return s_help_digit_buf[0];   /* K14 */
    case 14u: return UI_STR_HELP_CONFIRM;   /* K15 */
    default:  return UI_STR_HELP_RUN;       /* K16 */
    }
}

static void help_add_item(const char *text, int16_t x, int16_t y,
                          uint16_t fg, uint16_t bg)
{
    if (s_help_item_count >= (uint8_t)UI_HELP_TEXT_ITEMS) return;
    s_help_items[s_help_item_count].text = text;
    s_help_items[s_help_item_count].x = x;
    s_help_items[s_help_item_count].y = y;
    s_help_items[s_help_item_count].fg = fg;
    s_help_items[s_help_item_count].bg = bg;
    s_help_item_count++;
}

static void help_build_items(void)
{
    uint8_t i;
    int wpx;
    int16_t x0;
    int16_t y0;
    const char *s;

    s_help_item_count = 0u;
    for (i = 0u; i < 16u; i++) {
        (void)snprintf(s_help_kbuf[i], sizeof(s_help_kbuf[i]),
                       "K%u", (unsigned)(i + 1u));
    }
    for (i = 0u; i < 10u; i++) {
        (void)snprintf(s_help_digit_buf[i], sizeof(s_help_digit_buf[i]),
                       "%s%u", UI_STR_HELP_DIGIT, (unsigned)i);
    }

    /* Header title, centered in the 240 px width. */
    s = UI_STR_HELP_TITLE;
    wpx = (int)ui_utf8_width(s) * 8;
    help_add_item(s, (int16_t)((UI_HELP_W - wpx) / 2), 0,
                  COL_TEXT, COL_HDR_BG);

    /* Footer, centered. */
    s = UI_STR_HELP_FOOTER;
    wpx = (int)ui_utf8_width(s) * 8;
    help_add_item(s, (int16_t)((UI_HELP_W - wpx) / 2), 224,
                  COL_FOOT_FG, COL_FOOT_BG);

    /* 4x4 key boxes: "K<n>" label and function caption, both centered. */
    for (i = 0u; i < 16u; i++) {
        x0 = (int16_t)((i % 4u) * 60u);
        y0 = (int16_t)(18u + (i / 4u) * 42u);

        s = s_help_kbuf[i];
        wpx = (int)ui_utf8_width(s) * 8;
        help_add_item(s, (int16_t)(x0 + (60 - wpx) / 2),
                      (int16_t)(y0 + 3), COL_HELP_KEY, COL_BG);

        s = help_func_string(i);
        wpx = (int)ui_utf8_width(s) * 8;
        help_add_item(s, (int16_t)(x0 + (60 - wpx) / 2),
                      (int16_t)(y0 + 22), COL_HELP_FG, COL_BG);
    }

    /* Lower text rows 12-13. */
    s = UI_STR_HELP_INDEP;
    wpx = (int)ui_utf8_width(s) * 8;
    help_add_item(s, (int16_t)((UI_HELP_W - wpx) / 2), 192,
                  COL_FOOT_FG, COL_BG);

    s = UI_STR_HELP_LONG;
    wpx = (int)ui_utf8_width(s) * 8;
    help_add_item(s, (int16_t)((UI_HELP_W - wpx) / 2), 208,
                  COL_FOOT_FG, COL_BG);
}

static void help_init(void)
{
    s_help_phase = HELP_PHASE_BG;
    s_help_chunk = 0u;
    s_help_box = 0u;
    s_help_item = 0u;
    s_help_byte = 0u;
    s_help_x = 0;
    s_help_y = 0;
    s_help_fg = COL_BG;
    s_help_bg = COL_BG;
    help_build_items();
}

static void help_draw_bg_chunk(uint8_t chunk)
{
    uint8_t row = (uint8_t)(chunk / 4u);
    uint8_t cc = (uint8_t)(chunk % 4u);
    int16_t x0 = (int16_t)((uint16_t)cc * 60u);
    int16_t y0 = (int16_t)((uint16_t)row * 16u);
    uint16_t color;

    if (row == 0u) {
        color = COL_HDR_BG;
    } else if (row == 14u) {
        color = COL_FOOT_BG;
    } else {
        color = COL_BG;
    }
    Board_FillRect(x0, y0, (int16_t)(x0 + 59), (int16_t)(y0 + 15), color);
}

static void help_draw_box(uint8_t idx)
{
    int16_t x0 = (int16_t)((uint16_t)(idx % 4u) * 60u);
    int16_t y0 = (int16_t)(18u + (uint16_t)(idx / 4u) * 42u);
    int16_t x1 = (int16_t)(x0 + 59);
    int16_t y1 = (int16_t)(y0 + 41);

    Board_HLine(x0, x1, y0, COL_BORDER);
    Board_HLine(x0, x1, y1, COL_BORDER);
    Board_VLine(x0, y0, y1, COL_BORDER);
    Board_VLine(x1, y0, y1, COL_BORDER);
}

static void help_text_start_item(void)
{
    const ui_help_item_t *it;

    if (s_help_item >= s_help_item_count) {
        s_help_phase = HELP_PHASE_DONE;
        return;
    }
    it = &s_help_items[s_help_item];
    s_help_byte = 0u;
    s_help_x = it->x;
    s_help_y = it->y;
    s_help_fg = it->fg;
    s_help_bg = it->bg;
}

/* Draw one glyph per iteration while the budget allows. */
static void help_text_step(void)
{
    for (;;) {
        const char *s;
        uint32_t cp;
        uint8_t n;
        uint32_t cost;

        if (s_help_item >= s_help_item_count) {
            s_help_phase = HELP_PHASE_DONE;
            return;
        }
        s = s_help_items[s_help_item].text;
        if (s[s_help_byte] == '\0') {
            s_help_item++;
            if (s_help_item >= s_help_item_count) {
                s_help_phase = HELP_PHASE_DONE;
                return;
            }
            help_text_start_item();
            continue;
        }
        n = ui_utf8_decode(s + s_help_byte, &cp);
        cost = (cp >= 0x80u) ? UI_COST_WIDE : UI_COST_GLYPH;
        if (s_budget < cost) return;

        if (cp >= 0x80u) {
            const uint8_t *bits = UiZhFont_Find(cp);
            if (bits != 0) {
                Board_Glyph16(s_help_x, s_help_y, s_help_fg, s_help_bg, bits);
            }
            s_help_x = (int16_t)(s_help_x + 16);
        } else {
            char ch[2];
            ch[0] = (char)cp;
            ch[1] = '\0';
            Board_Text(s_help_x, s_help_y, BOARD_TEXT_8x16,
                       s_help_fg, s_help_bg, ch);
            s_help_x = (int16_t)(s_help_x + 8);
        }
        s_budget -= cost;
        s_help_byte = (uint16_t)(s_help_byte + (uint16_t)n);
    }
}

static void help_task(void)
{
    uint32_t cost_bg;
    uint32_t cost_box;

    for (;;) {
        if (s_help_phase == HELP_PHASE_BG) {
            if (s_help_chunk >= (uint8_t)UI_HELP_BG_CHUNKS) {
                s_help_phase = HELP_PHASE_BOX;
                s_help_box = 0u;
                continue;
            }
            cost_bg = ui_cost_px(60u * 16u);
            if (s_budget < cost_bg) return;
            help_draw_bg_chunk(s_help_chunk);
            s_budget -= cost_bg;
            s_help_chunk++;
            continue;
        }
        if (s_help_phase == HELP_PHASE_BOX) {
            if (s_help_box >= (uint8_t)UI_HELP_BOXES) {
                s_help_phase = HELP_PHASE_TEXT;
                s_help_item = 0u;
                help_text_start_item();
                continue;
            }
            cost_box = 2u * ui_cost_px(60u) + 2u * ui_cost_px(42u);
            if (s_budget < cost_box) return;
            help_draw_box(s_help_box);
            s_budget -= cost_box;
            s_help_box++;
            continue;
        }
        if (s_help_phase == HELP_PHASE_TEXT) {
            help_text_step();
            return;
        }
        return;     /* HELP_PHASE_DONE */
    }
}

/* ----------------------------------------------------------------- waveform */
/* Vertical pixel for a 12-bit DAC code: 3.3 V at the top row, 0 V at the
 * bottom row of the waveform area. */
static int16_t wave_y_of_code(uint16_t code)
{
    uint32_t span = (uint32_t)(UI_WAVE_H - 1);
    uint32_t dy = ((uint32_t)code * span + 2047u) / 4095u;
    return (int16_t)(UI_WAVE_Y0 + (UI_WAVE_H - 1) - (int16_t)dy);
}

/* Vertical pixel for a voltage in volts (hard-clamped to the DAC range). */
static int16_t wave_y_of_volts(float v)
{
    float codef;
    int32_t code;

    if (v < 0.0f) v = 0.0f;
    if (v > ECG_DAC_FULL_SCALE_V) v = ECG_DAC_FULL_SCALE_V;
    codef = v * (4095.0f / ECG_DAC_FULL_SCALE_V) + 0.5f;
    code = (int32_t)codef;
    if (code < 0) code = 0;
    if (code > 4095) code = 4095;
    return wave_y_of_code((uint16_t)code);
}

/* Grid line rows (offsets inside the waveform area). */
static const uint8_t s_hgrid_dy[UI_WAVE_HGRID] = { 0u, 28u, 56u, 83u, 111u };
static const char *const s_scale_text[3] = { "3.3", "1.6", "0.0" };
static const uint8_t s_scale_text_y[3] = { 16u, 64u, 112u };

/* 50 Hz sine, 40 steps per cycle, Q15 (same table as the engine's hum). */
static const int16_t s_preview_sin40[40] = {
    0, 5126, 10126, 14876, 19260, 23170, 26509, 29196, 31163, 32364,
    32767, 32364, 31163, 29196, 26509, 23170, 19260, 14876, 10126, 5126,
    0, -5126, -10126, -14876, -19260, -23170, -26509, -29196, -31163, -32364,
    -32767, -32364, -31163, -29196, -26509, -23170, -19260, -14876, -10126, -5126
};

/* Built-in rhythm patterns: templates and interval terms (rr_mul * RR +
 * ci_mul * CI_eff), mirroring ecg_engine.c.  Indexed by ecg_rhythm_t 0..7;
 * AFIB and CUSTOM are handled separately. */
static const uint8_t s_pat_len_tbl[8] = { 1u, 2u, 3u, 4u, 1u, 1u, 1u, 1u };
static const uint8_t s_pat_seq_tbl[8][4] = {
    { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_NORMAL },
    { ECG_TPL_NORMAL, ECG_TPL_PVC,    ECG_TPL_NORMAL, ECG_TPL_NORMAL },
    { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_PVC,    ECG_TPL_NORMAL },
    { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_PVC,    ECG_TPL_PVC    },
    { ECG_TPL_PVC,    ECG_TPL_PVC,    ECG_TPL_PVC,    ECG_TPL_PVC    },
    { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_NORMAL },
    { ECG_TPL_LBBB,   ECG_TPL_LBBB,   ECG_TPL_LBBB,   ECG_TPL_LBBB   },
    { ECG_TPL_RBBB,   ECG_TPL_RBBB,   ECG_TPL_RBBB,   ECG_TPL_RBBB   }
};
static const int8_t s_pat_rr_tbl[8][4] = {
    { 1, 0, 0, 0 },
    { 0, 2, 0, 0 },
    { 1, 0, 2, 0 },
    { 1, 0, 0, 3 },
    { 1, 0, 0, 0 },
    { 1, 0, 0, 0 },
    { 1, 0, 0, 0 },
    { 1, 0, 0, 0 }
};
static const int8_t s_pat_ci_tbl[8][4] = {
    { 0, 0, 0, 0 },
    { 1, -1, 0, 0 },
    { 0, 1, -1, 0 },
    { 0, 1, 1, -2 },
    { 0, 0, 0, 0 },
    { 0, 0, 0, 0 },
    { 0, 0, 0, 0 },
    { 0, 0, 0, 0 }
};

#define WAVE_STATIC_MAX_COST (ui_cost_px(UI_WAVE_H) + 5u * ui_cost_px(1u))
#define WAVE_SEG_MAX_COST    (ui_cost_px(UI_WAVE_H))
#define WAVE_COL_MAX_COST    (WAVE_STATIC_MAX_COST + WAVE_SEG_MAX_COST)

static float ui_clampf(float v, float lo, float hi)
{
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static int ui_mod_int(int a, int n)
{
    int r;
    if (n <= 0) return 0;
    r = a % n;
    if (r < 0) r += n;
    return r;
}

/* Adaptive preview window in ms: at least one full rhythm pattern cycle. */
static uint32_t ui_calc_twin_ms(void)
{
    ecg_rhythm_t r = EcgEngine_GetRhythm();
    float hr = EcgEngine_GetHeartRate();
    float rr;
    float t;

    if (hr < 1.0f) hr = 1.0f;
    rr = 60000.0f / hr;

    switch (r) {
    case ECG_RHYTHM_BIGEMINY:
        t = 2.0f * rr;
        if (t < 2400.0f) t = 2400.0f;
        t = ui_clampf(t, 2000.0f, 4800.0f);
        break;
    case ECG_RHYTHM_TRIGEMINY:
        t = 3.0f * rr;
        if (t < 2600.0f) t = 2600.0f;
        t = ui_clampf(t, 2400.0f, 6000.0f);
        break;
    case ECG_RHYTHM_COUPLET:
        t = 4.0f * rr;
        if (t < 3200.0f) t = 3200.0f;
        t = ui_clampf(t, 2800.0f, 7200.0f);
        break;
    case ECG_RHYTHM_AFIB:
        t = 4.0f * rr;
        if (t < 3200.0f) t = 3200.0f;
        t = ui_clampf(t, 2800.0f, 6000.0f);
        break;
    case ECG_RHYTHM_CUSTOM: {
        uint8_t len = EcgEngine_GetSeqLen();
        uint8_t i;
        float sum = 0.0f;
        if (len < 1u) len = 1u;
        if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
        for (i = 0u; i < len; i++) {
            ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
            float irr = 0.0f;
            EcgEngine_GetSeqSlot(i, &tpl, &irr);
            if (irr > 0.0f) sum += irr;
        }
        t = (sum < 1600.0f) ? (2.0f * sum) : sum;
        t = ui_clampf(t, 1000.0f, 12000.0f);
        break;
    }
    case ECG_RHYTHM_NORMAL:
    case ECG_RHYTHM_VT:
    case ECG_RHYTHM_LBBB:
    case ECG_RHYTHM_RBBB:
    default:
        t = 2.0f * rr;
        if (t < 2400.0f) t = 2400.0f;
        t = ui_clampf(t, 2000.0f, 4500.0f);
        break;
    }
    if (t < 0.0f) t = 0.0f;
    return (uint32_t)(t + 0.5f);
}

/* Template and interval (to the next beat) of beat ordinal n; n may be
 * negative (predecessor beats before the window start). */
static void preview_beat_info(int n, uint8_t *tpl_out, float *iv_out)
{
    if (s_wave_rhythm == ECG_RHYTHM_AFIB) {
        int idx = ui_mod_int(n + (int)UI_AFIB_START_IDX,
                             (int)ECG_AFIB_RR_COUNT);
        float v = (float)ecg_afib_rr_ms[idx] * s_preview_rr_nom /
                  (float)ecg_afib_rr_mean_ms;
        if (v < 250.0f) v = 250.0f;
        *tpl_out = (uint8_t)ECG_TPL_NORMAL;
        *iv_out = v;
    } else {
        uint8_t len = s_pat_len_cur;
        int idx;
        if (len < 1u) len = 1u;
        idx = ui_mod_int(n, (int)len);
        *tpl_out = s_pat_tpl_cur[idx];
        *iv_out = s_pat_iv_cur[idx];
    }
}

static void preview_sched_add(float t_ms, uint8_t tpl)
{
    if (s_beat_count >= (uint8_t)UI_WAVE_MAX_BEATS) return;
    if ((unsigned)tpl >= (unsigned)ECG_TPL_COUNT) tpl = (uint8_t)ECG_TPL_NORMAL;
    s_beats[s_beat_count].t_ms = t_ms;
    s_beats[s_beat_count].tpl = tpl;
    s_beat_count++;
}

static void wave_prepare(void)
{
    float hr = EcgEngine_GetHeartRate();
    float ci;
    float rr_nom;
    int16_t mn = 32767;
    int16_t mx = -32768;
    uint8_t i;

    s_wave_running = EcgEngine_IsRunning();
    s_wave_amp = EcgEngine_GetAmplitude();
    s_wave_bias = EcgEngine_GetBias();
    s_wave_hum = EcgEngine_GetHum();
    s_wave_rhythm = EcgEngine_GetRhythm();
    if ((unsigned)s_wave_rhythm >= (unsigned)ECG_RHYTHM_COUNT) {
        s_wave_rhythm = ECG_RHYTHM_NORMAL;
    }
    if (hr < 1.0f) hr = 1.0f;
    rr_nom = 60000.0f / hr;
    s_preview_rr_nom = rr_nom;

    /* Effective PVC coupling interval, as in the engine. */
    ci = EcgEngine_GetCouplingMs();
    if (ci < ECG_CI_MIN_MS) ci = ECG_CI_MIN_MS;
    if (ci > 0.8f * rr_nom) ci = 0.8f * rr_nom;
    if (ci < ECG_CI_MIN_MS) ci = ECG_CI_MIN_MS;

    s_wave_twin_ms = (float)ui_calc_twin_ms();
    s_pat_len_cur = 0u;

    if (s_wave_rhythm == ECG_RHYTHM_CUSTOM) {
        uint8_t len = EcgEngine_GetSeqLen();
        if (len < 1u) len = 1u;
        if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
        s_pat_len_cur = len;
        for (i = 0u; i < len; i++) {
            ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
            float rr = 800.0f;
            EcgEngine_GetSeqSlot(i, &tpl, &rr);
            if ((unsigned)tpl >= (unsigned)ECG_TPL_COUNT) tpl = ECG_TPL_NORMAL;
            if (rr < 1.0f) rr = 1.0f;
            s_pat_tpl_cur[i] = (uint8_t)tpl;
            s_pat_iv_cur[i] = rr;
            if (ecg_templates[tpl].min_q < mn) mn = ecg_templates[tpl].min_q;
            if (ecg_templates[tpl].max_q > mx) mx = ecg_templates[tpl].max_q;
        }
    } else if (s_wave_rhythm == ECG_RHYTHM_AFIB) {
        mn = ecg_templates[ECG_TPL_NORMAL].min_q;
        mx = ecg_templates[ECG_TPL_NORMAL].max_q;
    } else {
        uint8_t r = (uint8_t)s_wave_rhythm;
        uint8_t len;
        if (r >= 8u) {
            r = 0u;
            s_wave_rhythm = ECG_RHYTHM_NORMAL;
        }
        len = s_pat_len_tbl[r];
        s_pat_len_cur = len;
        for (i = 0u; i < len; i++) {
            uint8_t tpl = s_pat_seq_tbl[r][i];
            float iv = (float)s_pat_rr_tbl[r][i] * rr_nom +
                       (float)s_pat_ci_tbl[r][i] * ci;
            if (iv < 1.0f) iv = 1.0f;
            s_pat_tpl_cur[i] = tpl;
            s_pat_iv_cur[i] = iv;
            if (ecg_templates[tpl].min_q < mn) mn = ecg_templates[tpl].min_q;
            if (ecg_templates[tpl].max_q > mx) mx = ecg_templates[tpl].max_q;
        }
    }
    if (mn > mx) { mn = 0; mx = 0; }
    s_wave_mid_q = 0.5f * ((float)mn + (float)mx);
    s_wave_span_q = (float)((int32_t)mx - (int32_t)mn);
    if (s_wave_span_q < 1.0f) s_wave_span_q = 1.0f;

    /* Deterministic beat schedule: predecessors before t=0, then the
     * anchor beat at t=0 and all beats up to the window end. */
    s_beat_count = 0u;
    {
        float t = 0.0f;
        int n = -1;
        uint8_t guard = 0u;
        for (;;) {
            uint8_t tpl;
            float iv;
            preview_beat_info(n, &tpl, &iv);
            if (iv < 1.0f) iv = 1.0f;
            t -= iv;
            preview_sched_add(t, tpl);
            if (t <= -UI_TPL_DUR_MS) break;
            n--;
            guard++;
            if (guard >= 32u) break;
        }
    }
    {
        uint8_t tpl0;
        float iv0;
        preview_beat_info(0, &tpl0, &iv0);
        preview_sched_add(0.0f, tpl0);
    }
    {
        float tf = 0.0f;
        int nf = 0;
        uint8_t guard = 0u;
        for (;;) {
            uint8_t tpl_next;
            float iv;
            float dummy;
            preview_beat_info(nf, &tpl_next, &iv);
            if (iv < 1.0f) iv = 1.0f;
            tf += iv;
            if (tf > s_wave_twin_ms + 0.001f) break;
            preview_beat_info(nf + 1, &tpl_next, &dummy);
            preview_sched_add(tf, tpl_next);
            nf++;
            guard++;
            if (guard >= 90u) break;
        }
    }
    s_wave_prepared = 1u;
}

/* Additive 50 Hz power-line term at time t_ms (linear interpolation of the
 * 40-step Q15 sine table). */
static float preview_hum_v(float t_ms)
{
    float cyc = t_ms * 0.05f;
    int32_t whole = (int32_t)cyc;
    float frac_c = cyc - (float)whole;
    float idxf = frac_c * 40.0f;
    uint32_t i0 = (uint32_t)idxf;
    float frac;
    int16_t s0;
    int16_t s1;

    if (i0 >= 40u) i0 = 0u;
    frac = idxf - (float)i0;
    s0 = s_preview_sin40[i0];
    s1 = s_preview_sin40[(i0 + 1u) % 40u];
    return (((float)s0 + ((float)s1 - (float)s0) * frac) * (1.0f / 32768.0f)) *
           (s_wave_hum * 0.5f);
}

/* Instantaneous output voltage at t_ms. */
static float preview_volts(float t_ms)
{
    float sum = 0.0f;
    float v;
    uint8_t i;

    if (!s_wave_running) {
        return ui_clampf(s_wave_bias, ECG_BIAS_MIN_V, ECG_DAC_FULL_SCALE_V);
    }
    for (i = 0u; i < s_beat_count; i++) {
        float dt = t_ms - s_beats[i].t_ms;
        float phase;
        float frac;
        uint32_t idx;
        const int16_t *smp;
        float a;
        float b;

        if (dt < 0.0f || dt >= UI_TPL_DUR_MS) continue;
        phase = dt * 0.36f;                 /* 360 Hz template sampling */
        idx = (uint32_t)phase;
        if (idx >= (uint32_t)ECG_TPL_LEN) continue;
        frac = phase - (float)idx;
        smp = ecg_templates[s_beats[i].tpl].samples;
        a = (float)smp[idx];
        b = (idx + 1u < (uint32_t)ECG_TPL_LEN) ? (float)smp[idx + 1u] : a;
        sum += a + (b - a) * frac;
    }
    v = s_wave_bias + ((sum - s_wave_mid_q) / s_wave_span_q) * s_wave_amp;
    if (s_wave_hum != 0.0f) v += preview_hum_v(t_ms);
    return ui_clampf(v, 0.0f, ECG_DAC_FULL_SCALE_V);
}

static void wave_reset(void)
{
    s_wave_state = WAVE_ST_SCALE_CLEAR;
    s_wave_prepared = 0u;
    s_scale_col = 0u;
    s_axis_done = 0u;
    s_scale_text_idx = 0u;
    s_col_rel = 0u;
    s_have_prev = 0u;
    s_prev_y = 0;
}

/* Refill one waveform column (relative index rel) with the background and
 * put its static grid pixels back. */
static uint32_t wave_static_col(uint8_t rel)
{
    int16_t x = (int16_t)(UI_WAVE_X0 + rel);
    uint16_t y1 = (uint16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1);
    uint32_t cost;
    uint8_t i;

    Board_FillRect(x, UI_WAVE_Y0, x, (int16_t)y1, COL_BG);
    cost = ui_cost_px((uint32_t)UI_WAVE_H);
    if ((rel % 24u) == 0u) {
        /* Vertical grid line every 24 columns: whole column. */
        Board_FillRect(x, UI_WAVE_Y0, x, (int16_t)y1, COL_GRID);
        cost += ui_cost_px((uint32_t)UI_WAVE_H);
    } else {
        for (i = 0u; i < UI_WAVE_HGRID; i++) {
            int16_t yy = (int16_t)(UI_WAVE_Y0 + s_hgrid_dy[i]);
            Board_FillRect(x, yy, x, yy, COL_GRID);
            cost += ui_cost_px(1u);
        }
    }
    return cost;
}

/* Draw one preview column: refill its grid, evaluate the waveform at 8
 * sub-samples and draw the vertical envelope connected to the previous
 * column endpoint.  Caller has reserved WAVE_COL_MAX_COST bytes. */
static void wave_draw_preview_col(uint8_t rel)
{
    int16_t x = (int16_t)(UI_WAVE_X0 + rel);
    int16_t ymin = 32767;
    int16_t ymax = -32768;
    int16_t y_last = (int16_t)UI_WAVE_Y0;
    int16_t top;
    int16_t bot;
    float col_span;
    uint8_t j;
    uint32_t cost;

    s_budget -= wave_static_col(rel);

    col_span = s_wave_twin_ms / (float)UI_WAVE_COLS;
    for (j = 0u; j < (uint8_t)UI_WAVE_SUBSAMPLES; j++) {
        float t = ((float)rel + (float)j / (float)UI_WAVE_SUBSAMPLES) * col_span;
        int16_t y = wave_y_of_volts(preview_volts(t));
        if (y < ymin) ymin = y;
        if (y > ymax) ymax = y;
        y_last = y;
    }
    top = ymin;
    bot = ymax;
    if (s_have_prev) {
        if (s_prev_y < top) top = s_prev_y;
        if (s_prev_y > bot) bot = s_prev_y;
    }
    if (top < (int16_t)UI_WAVE_Y0) top = (int16_t)UI_WAVE_Y0;
    if (bot > (int16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1)) {
        bot = (int16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1);
    }
    if (bot < top) bot = top;

    Board_FillRect(x, top, x, bot, COL_WAVE);
    cost = ui_cost_px((uint32_t)(uint16_t)(bot - top + 1));
    s_budget -= cost;
    s_prev_y = y_last;
    s_have_prev = 1u;
}

static void wave_task(void)
{
    uint32_t cost;

    if (!s_wave_prepared) wave_prepare();

    if (s_wave_state == WAVE_ST_SCALE_CLEAR) {
        /* (a) clear the fixed voltage scale columns x=0..25 to black */
        while (s_scale_col < (uint8_t)UI_WAVE_X0) {
            cost = ui_cost_px((uint32_t)UI_WAVE_H);
            if (s_budget < cost) return;
            Board_FillRect((int16_t)s_scale_col, UI_WAVE_Y0,
                           (int16_t)s_scale_col,
                           (int16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1), COL_BG);
            s_budget -= cost;
            s_scale_col++;
        }
        if (!s_axis_done) {
            cost = ui_cost_px((uint32_t)UI_WAVE_H);
            if (s_budget < cost) return;
            Board_VLine((int16_t)(UI_WAVE_X0 - 1), UI_WAVE_Y0,
                        (int16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1), COL_AXIS);
            s_budget -= cost;
            s_axis_done = 1u;
        }
        s_wave_state = WAVE_ST_SCALE_TEXT;
        s_scale_text_idx = 0u;
    }

    if (s_wave_state == WAVE_ST_SCALE_TEXT) {
        /* (b) three 3-character scale labels at x=0 */
        while (s_scale_text_idx < 3u) {
            cost = ui_cost_px(3u * UI_CHAR_PX);
            if (s_budget < cost) return;
            Board_Text(0, (int16_t)s_scale_text_y[s_scale_text_idx],
                       BOARD_TEXT_8x16, COL_SCALE, COL_BG,
                       s_scale_text[s_scale_text_idx]);
            s_budget -= cost;
            s_scale_text_idx++;
        }
        s_wave_state = WAVE_ST_PREVIEW;
        s_col_rel = 0u;
        s_have_prev = 0u;
    }

    if (s_wave_state == WAVE_ST_PREVIEW) {
        /* (c) paint the complete static preview, one column at a time */
        while (s_col_rel < (uint8_t)UI_WAVE_COLS) {
            if (s_budget < WAVE_COL_MAX_COST) return;
            wave_draw_preview_col(s_col_rel);
            s_col_rel++;
        }
        s_wave_state = WAVE_ST_DONE;
        s_col_rel = 0u;
        s_have_prev = 0u;
    }
}

/* ----------------------------------------------------------------- heartbeat */
static uint8_t ui_hb_want(uint32_t now)
{
    uint32_t period;
    float bpm;

    if (!EcgEngine_IsRunning()) return 0u;
    if (EcgEngine_GetRhythm() == ECG_RHYTHM_CUSTOM) {
        bpm = (float)ui_custom_mean_bpm();
    } else {
        bpm = EcgEngine_GetHeartRate();
    }
    if (bpm < 1.0f) bpm = 1.0f;
    period = (uint32_t)(60000.0f / bpm + 0.5f);
    if (period < 1u) period = 1u;
    return (uint8_t)(((now % period) < UI_HB_ON_MS) ? 1u : 2u);
}

/* Heartbeat dot in the header: draw only when its state changes. */
static void hb_task(uint32_t now)
{
    uint8_t want = ui_hb_want(now);
    uint32_t cost = ui_cost_px((uint32_t)(UI_HB_SIZE * UI_HB_SIZE));
    uint16_t color;

    if (want == s_hb_drawn) return;
    if (s_budget < cost) return;
    if (want == 0u) color = COL_HB_OFF;
    else if (want == 1u) color = COL_ON;
    else color = COL_HB_DIM;
    Board_FillRect((int16_t)UI_HB_X0, (int16_t)UI_HB_Y0,
                   (int16_t)(UI_HB_X0 + UI_HB_SIZE - 1),
                   (int16_t)(UI_HB_Y0 + UI_HB_SIZE - 1), color);
    s_budget -= cost;
    s_hb_drawn = want;
}

/* ----------------------------------------------------------------- 7-segment */
static void ui_update_seg(void)
{
    uint16_t want = BOARD_SEG_BLANK;

    if (EcgEngine_IsRunning()) {
        ecg_rhythm_t r = EcgEngine_GetRhythm();
        if (r == ECG_RHYTHM_CUSTOM) {
            want = (uint16_t)ui_custom_mean_bpm();
        } else {
            int v = (int)(EcgEngine_GetHeartRate() + 0.5f);
            if (v < 0) v = 0;
            if (v > 999) v = 999;
            want = (uint16_t)v;
        }
    }
    Board_Seg_Show(want);
}

/* ----------------------------------------------------------------- renderer */
static uint8_t ui_row_is_text(uint8_t r)
{
    return (uint8_t)(r == 0u || r >= 8u);   /* rows 1..7 are the waveform */
}

static void ui_render_text(void)
{
    uint8_t r;
    uint8_t c;

    for (r = 0u; r < UI_ROWS; r++) {
        if (!ui_row_is_text(r)) continue;
        c = 0u;
        while (c < UI_COLS) {
            const ui_cell_t *w = &s_want[r][c];
            ui_cell_t *sh = &s_shown[r][c];

            if (w->cp != UI_CP_WIDE_CONT && w->cp >= 0x80u) {
                uint8_t ok;
                if ((uint8_t)(c + 1u) >= UI_COLS) {
                    c++;
                    continue;
                }
                ok = (uint8_t)(sh->valid && sh->cp == w->cp &&
                               sh->fg == w->fg && sh->bg == w->bg);
                if (ok) {
                    const ui_cell_t *w2 = &s_want[r][c + 1u];
                    const ui_cell_t *s2 = &s_shown[r][c + 1u];
                    ok = (uint8_t)(s2->valid && s2->cp == w2->cp &&
                                   s2->fg == w2->fg && s2->bg == w2->bg);
                }
                if (!ok) {
                    uint32_t cost = UI_COST_WIDE;
                    if (s_budget < cost) return;
                    {
                        const uint8_t *bits = UiZhFont_Find(w->cp);
                        int16_t x = (int16_t)(c * UI_CHAR_W);
                        int16_t y = (int16_t)(r * UI_CHAR_H);
                        if (bits != 0) {
                            Board_Glyph16(x, y, w->fg, w->bg, bits);
                        } else {
                            Board_FillRect(x, y, (int16_t)(x + 15),
                                           (int16_t)(y + 15), w->bg);
                        }
                    }
                    s_budget -= cost;
                    s_shown[r][c] = *w;
                    s_shown[r][c].valid = 1u;
                    s_shown[r][c + 1u] = s_want[r][c + 1u];
                    s_shown[r][c + 1u].valid = 1u;
                }
                c = (uint8_t)(c + 2u);
                continue;
            }
            if (w->cp == UI_CP_WIDE_CONT) {
                *sh = *w;
                sh->valid = 1u;
                c++;
                continue;
            }
            if (!(sh->valid && sh->cp == w->cp &&
                  sh->fg == w->fg && sh->bg == w->bg)) {
                uint32_t cost = UI_COST_GLYPH;
                char ch[2];
                if (s_budget < cost) return;
                ch[0] = (w->cp < 0x80u) ? (char)w->cp : ' ';
                ch[1] = '\0';
                Board_Text((int16_t)(c * UI_CHAR_W),
                           (int16_t)(r * UI_CHAR_H),
                           BOARD_TEXT_8x16, w->fg, w->bg, ch);
                s_budget -= cost;
                *sh = *w;
                sh->valid = 1u;
            }
            c++;
        }
    }
}

/* ----------------------------------------------------------------- public API */
void EcgUi_Init(void)
{
    uint8_t r, c;

    s_page = ECG_UI_PAGE_MAIN;
    s_sel = 0u;
    s_editing = 0u;
    s_edit_len = 0u;
    s_edit_buf[0] = '\0';
    s_text_dirty = 1u;
    s_snap_valid = 0u;
    memset(&s_snap, 0, sizeof(s_snap));

    s_keyq_head = 0u;
    s_keyq_tail = 0u;
    s_rep_key = 0u;
    s_rep_next_ms = 0u;
    s_lp16_active = 0u;
    s_lp16_fired = 0u;
    s_lp16_t0_ms = 0u;

    for (r = 0u; r < UI_ROWS; r++) {
        for (c = 0u; c < UI_COLS; c++) {
            s_shown[r][c].cp = (uint32_t)' ';
            s_shown[r][c].fg = COL_BG;
            s_shown[r][c].bg = COL_BG;
            s_shown[r][c].valid = 0u;
            s_want[r][c].cp = (uint32_t)' ';
            s_want[r][c].fg = COL_BG;
            s_want[r][c].bg = COL_BG;
            s_want[r][c].valid = 0u;
        }
    }

    wave_reset();
    s_hb_drawn = 0xFFu;
    s_help_phase = HELP_PHASE_DONE;
    s_help_chunk = 0u;
    s_help_box = 0u;
    s_help_item = 0u;
    s_help_item_count = 0u;
    s_help_byte = 0u;
    s_budget = 0u;
}

void EcgUi_InjectKey(uint8_t key)
{
    if (key >= 1u && key <= 18u) {
        ui_keyq_push(key);
    }
}

void EcgUi_InjectRelease(uint8_t key)
{
    if (key <= 18u) {
        ui_keyq_push((uint8_t)(BOARD_KEY_RELEASE | key));
    }
}

void EcgUi_GetState(ecg_ui_state_t *state)
{
    if (state == 0) return;
    state->page = s_page;
    state->sel = s_sel;
    state->editing = s_editing;
}

uint8_t EcgUi_IsClipping(void)
{
    float bias = EcgEngine_GetBias();
    float amp = EcgEngine_GetAmplitude();
    float hum = EcgEngine_GetHum();
    float d = bias - ECG_DAC_MID_V;
    if (d < 0.0f) d = -d;
    return (uint8_t)((d + amp * 0.5f + hum * 0.5f) > ECG_DAC_MID_V);
}

uint32_t EcgUi_DrawBudgetBytes(void)
{
    return UI_DRAW_BUDGET_BYTES;
}

uint32_t EcgUi_MaxDrawCallBytes(void)
{
    return UI_MAX_DRAW_CALL_BYTES;
}

uint8_t EcgUi_IsBusy(void)
{
    uint8_t r, c;

    if (s_page == ECG_UI_PAGE_HELP) {
        return (uint8_t)(s_help_phase != HELP_PHASE_DONE);
    }
    if (s_text_dirty) return 1u;
    if (s_wave_state != WAVE_ST_DONE) return 1u;
    if (s_hb_drawn != ui_hb_want(Board_Millis())) return 1u;
    for (r = 0u; r < UI_ROWS; r++) {
        if (!ui_row_is_text(r)) continue;
        for (c = 0u; c < UI_COLS; c++) {
            const ui_cell_t *w = &s_want[r][c];
            const ui_cell_t *sh = &s_shown[r][c];
            if (!sh->valid || sh->cp != w->cp ||
                sh->fg != w->fg || sh->bg != w->bg) {
                return 1u;
            }
        }
    }
    return 0u;
}

uint8_t EcgUi_PeekRow(uint8_t row, uint32_t out_cols[30])
{
    uint8_t c;
    if (row >= UI_ROWS || out_cols == 0) return 0u;
    for (c = 0u; c < UI_COLS; c++) {
        out_cols[c] = s_want[row][c].cp;
    }
    return 1u;
}

void EcgUi_Task(void)
{
    uint32_t now;
    uint8_t ev;
    ui_snapshot_t cur;

    now = Board_Millis();
    s_budget = UI_DRAW_BUDGET_BYTES;

    /* 1. Hardware events: keypad matrix and the two independent keys. */
    while ((ev = Board_Key_Get()) != BOARD_KEY_NONE) {
        ui_keyq_push(ev);
    }

    /* 2. Queued key events (hardware queue or test injection). */
    while ((ev = ui_keyq_pop()) != 0u) {
        ui_handle_event(ev, now);
    }

    /* 3. Auto-repeat of the held key (4, 8, 17, 18): 400 ms, then 100 ms. */
    if (s_rep_key != 0u && s_page == ECG_UI_PAGE_MAIN) {
        uint8_t guard = 0u;
        while ((int32_t)(now - s_rep_next_ms) >= 0) {
            ui_action(s_rep_key);
            s_rep_next_ms += UI_REPEAT_PERIOD_MS;
            guard++;
            if (guard >= (uint8_t)UI_REPEAT_MAX_CATCHUP) {
                s_rep_next_ms = now + UI_REPEAT_PERIOD_MS;
                break;
            }
        }
    }

    /* 4. Long press of 16 on the main page: restore engine defaults. */
    if (s_lp16_active && !s_lp16_fired && s_page == ECG_UI_PAGE_MAIN &&
        (int32_t)(now - s_lp16_t0_ms) >= (int32_t)UI_LONG16_MS) {
        s_lp16_fired = 1u;
        ui_restore_defaults();
    }

    /* 5. 7-segment display. */
    ui_update_seg();

    /* 6. Notice engine changes (including over USB) and rebuild the grid. */
    ui_read_snapshot(&cur);
    if (!s_snap_valid || memcmp(&cur, &s_snap, sizeof(cur)) != 0) {
        s_snap = cur;
        s_snap_valid = 1u;
        s_text_dirty = 1u;
        wave_reset();           /* parameters changed: repaint preview */
    }
    if (s_editing && s_sel == 1u &&
        EcgEngine_GetRhythm() == ECG_RHYTHM_CUSTOM) {
        ui_cancel_edit();       /* custom HR cannot be edited */
    }

    /* 7. Draw within the budget. */
    if (s_page == ECG_UI_PAGE_MAIN) {
        if (s_lp16_active) s_text_dirty = 1u;   /* progress bar may change */
        if (s_text_dirty) {
            ui_build_main(now);
            s_text_dirty = 0u;
        }
        ui_render_text();
        hb_task(now);
        wave_task();
    } else {
        /* Help page: keep painting the help page (the display tap is not
         * consumed; its ring drops new samples harmlessly when full). */
        help_task();
    }
}
