/**
 * ui.c - on-board user interface logic (hardware independent).
 *
 * Talks to the engine only through ecg_engine.h and to the hardware only
 * through board.h.  See ui.h for the key map and the page description.
 *
 * Rendering model
 * ---------------
 * The text part of the screen is a grid of 15 rows x 30 columns of 8x16
 * characters.  Every EcgUi_Task() builds the desired grid ("want") when
 * something changed (key event, engine setting, hint rotation) and then
 * draws only the cells that differ from what is on the glass ("shown").
 * Each cell is one Board_Text() call (opaque glyph, 8x16 = 128 pixels).
 *
 * The waveform area (24 rows 1..7 = y 16..127) is not text on the main page.
 * It is a sweep: the engine's display tap delivers 400 samples/s, every 4
 * samples (10 ms) form one column (vertical min/max envelope connected to
 * the previous column).  An erase bar of 4 columns stays ahead of the pen;
 * each tick the column entering the bar is refilled with the background and
 * its grid pixels restored.  No full-area redraw happens in steady state.
 *
 * Every board draw call is charged against a byte budget in EcgUi_Task():
 * one pixel counts as 2 bytes (RGB565) plus a fixed allowance for the SPI
 * window setup of each call.  When the budget of a call is used up the
 * renderer returns and continues where it stopped on the next call; a single
 * board call is never larger than UI_MAX_DRAW_CALL_BYTES (about 1 ms of SPI).
 */
#include "ui.h"
#include "board.h"
#include "ecg_engine.h"

#include <stdio.h>
#include <string.h>

/* ------------------------------------------------------------------ layout */
#define UI_COLS              30u      /* 240 px / 8 px characters            */
#define UI_ROWS              15u      /* 240 px / 16 px rows                 */
#define UI_CHAR_W            8
#define UI_CHAR_H            16
#define UI_CHAR_PX           ((uint16_t)(UI_CHAR_W * UI_CHAR_H))

#define UI_WAVE_Y0           16       /* rows 1..7: y 16..127                */
#define UI_WAVE_H            112
#define UI_WAVE_COLS         240
#define UI_SPP               4u       /* display samples per 10 ms column    */
#define UI_ERASE_AHEAD       4u       /* erase bar columns ahead of the pen  */

#define UI_SEQ_ROWS          13u      /* slot rows visible on the editor     */
#define UI_SEQ_TOP_ROW       1u

#define UI_REPEAT_DELAY_MS   400u
#define UI_REPEAT_PERIOD_MS  100u
#define UI_LONG16_MS         2000u
#define UI_HINT_PERIOD_MS    3000u
#define UI_REPEAT_MAX_CATCHUP 64u

/* ------------------------------------------------------------ draw budget */
/* Charge model: 2 bytes per pixel + 96 bytes per board call for the command
 * / address-window overhead (11 command/parameter bytes in 5 SPI transfers
 * plus HAL call overhead). */
#define UI_OP_OVERHEAD_BYTES 96u
#define UI_DRAW_BUDGET_BYTES 7200u    /* per EcgUi_Task() call  (~2.7 ms data + overhead <= ~3 ms) */
#define UI_MAX_DRAW_CALL_BYTES 2400u  /* largest single board draw call (~0.9 ms data)            */

/* ------------------------------------------------------------------ colours */
#define UI_RGB565(r, g, b) ((uint16_t)((((uint16_t)(r) & 0xF8u) << 8) | \
                                       (((uint16_t)(g) & 0xFCu) << 3) | \
                                       ((uint16_t)(b) >> 3)))

#define COL_BG          UI_RGB565(0, 0, 0)
#define COL_TEXT        UI_RGB565(244, 248, 250)
#define COL_LABEL       UI_RGB565(148, 198, 232)
#define COL_HDR_BG      UI_RGB565(0, 44, 92)
#define COL_ON          UI_RGB565(96, 255, 128)
#define COL_OFF         UI_RGB565(255, 104, 72)
#define COL_CLIP_BG     UI_RGB565(255, 204, 0)
#define COL_CLIP_FG     UI_RGB565(0, 0, 0)
#define COL_SEL_BG      UI_RGB565(255, 255, 255)   /* inverted selected row */
#define COL_SEL_FG      UI_RGB565(0, 0, 0)
#define COL_EDIT_SEL_BG UI_RGB565(24, 92, 200)     /* editor: selected slot */
#define COL_EDIT_SEL_FG UI_RGB565(255, 255, 255)
#define COL_EDIT_FLD_BG UI_RGB565(255, 208, 0)     /* editor: active field  */
#define COL_EDIT_FLD_FG UI_RGB565(0, 0, 0)
#define COL_HINT        UI_RGB565(132, 152, 164)
#define COL_WAVE        UI_RGB565(96, 255, 128)
#define COL_GRID        UI_RGB565(48, 68, 68)

/* ------------------------------------------------------------- text model */
typedef struct {
    char     ch;
    uint16_t fg;
    uint16_t bg;
    uint8_t  valid;
} ui_cell_t;

static ui_cell_t s_want[UI_ROWS][UI_COLS];    /* desired content            */
static ui_cell_t s_shown[UI_ROWS][UI_COLS];   /* content currently on glass */

/* -------------------------------------------------------------- UI state */
static uint8_t s_page;        /* ecg_ui_page_t            */
static uint8_t s_sel;         /* main page row 0..5       */
static uint8_t s_slot;        /* editor cursor 0..15      */
static uint8_t s_field;       /* ecg_ui_field_t           */
static uint8_t s_seq_top;     /* first visible editor row */
static uint8_t s_text_dirty;
static uint8_t s_hint_idx;

/* Snapshot of the engine getters, only used to notice external (USB)
 * changes; the screen text itself is always rebuilt from the getters. */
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
#define UI_KEYQ_SIZE 16u
static uint8_t s_keyq[UI_KEYQ_SIZE];
static uint8_t s_keyq_head;
static uint8_t s_keyq_tail;

/* ----------------------------------------------------------------- hold state */
static uint8_t  s_rep_key;       /* key currently auto-repeating (0 = none) */
static uint32_t s_rep_next_ms;
static uint8_t  s_lp16_active;   /* 16 is down, long press not finished yet */
static uint8_t  s_lp16_fired;
static uint32_t s_lp16_t0_ms;

/* ----------------------------------------------------------------- waveform sweep */
#define WAVE_INIT 0u
#define WAVE_RUN  1u

static uint8_t  s_wave_state;
static uint8_t  s_wave_col;      /* INIT: next static column 0..240         */
static uint8_t  s_pen_x;         /* RUN: next column to draw 0..239         */
static uint8_t  s_have_prev;     /* previous column endpoint valid          */
static int16_t  s_prev_y;        /* endpoint of the previous column         */
static uint16_t s_env_min;       /* envelope being collected for one column */
static uint16_t s_env_max;
static uint8_t  s_env_n;

/* ----------------------------------------------------------------- budget */
static uint32_t s_budget;        /* byte units left in this EcgUi_Task call */

static uint32_t ui_cost_px(uint32_t px)
{
    return px * 2u + UI_OP_OVERHEAD_BYTES;
}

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

/* ----------------------------------------------------------------- text helpers */
static void want_fill_row(uint8_t r, uint16_t fg, uint16_t bg)
{
    uint8_t c;
    for (c = 0u; c < UI_COLS; c++) {
        s_want[r][c].ch = ' ';
        s_want[r][c].fg = fg;
        s_want[r][c].bg = bg;
        s_want[r][c].valid = 1u;
    }
}

static void want_putc(uint8_t r, uint8_t col, char ch, uint16_t fg, uint16_t bg)
{
    if (col >= UI_COLS) return;
    s_want[r][col].ch = ch;
    s_want[r][col].fg = fg;
    s_want[r][col].bg = bg;
    s_want[r][col].valid = 1u;
}

static void want_text(uint8_t r, uint8_t col, const char *s, uint16_t fg, uint16_t bg)
{
    while (*s != '\0' && col < UI_COLS) {
        want_putc(r, col, *s, fg, bg);
        col++;
        s++;
    }
}

static void ui_invalidate_rows(uint8_t r0, uint8_t r1)
{
    uint8_t r, c;
    for (r = r0; r <= r1 && r < UI_ROWS; r++) {
        for (c = 0u; c < UI_COLS; c++) {
            s_shown[r][c].valid = 0u;
        }
    }
}

static uint8_t ui_row_is_text(uint8_t r)
{
    if (s_page == ECG_UI_PAGE_SEQ) return 1u;
    return (uint8_t)(r == 0u || r >= 8u);   /* rows 1..7 are the waveform */
}

/* ----------------------------------------------------------------- formatting */
static uint8_t ui_rhythm_pvc(ecg_rhythm_t r)
{
    return (uint8_t)(r == ECG_RHYTHM_BIGEMINY || r == ECG_RHYTHM_TRIGEMINY ||
                     r == ECG_RHYTHM_COUPLET);
}

static void ui_rhythm_name(ecg_rhythm_t r, char *out, size_t n)
{
    const char *k = EcgEngine_RhythmKey(r);
    size_t i = 0u;
    while (k[i] != '\0' && i + 1u < n) {
        char c = k[i];
        if (c >= 'a' && c <= 'z') c = (char)(c - 32);
        out[i] = c;
        i++;
    }
    out[i] = '\0';
}

static void ui_fmt_volts(char *out, size_t n, float v, const char *unit)
{
    int cv = (int)(v * 100.0f + 0.5f);
    if (cv < 0) cv = 0;
    (void)snprintf(out, n, "%d.%02d %s", cv / 100, cv % 100, unit);
}

static char ui_tpl_letter(uint8_t t)
{
    switch (t) {
    case ECG_TPL_PVC:  return 'V';
    case ECG_TPL_LBBB: return 'L';
    case ECG_TPL_RBBB: return 'R';
    case ECG_TPL_NORMAL:
    default:           return 'N';
    }
}

/* ----------------------------------------------------------------- desired rows */
static const char *const s_main_hints[2] = {
    "2/8 SEL 4/6 ADJ 5 RUN 10 SEQ",
    "HOLD 16: RESET DEFAULTS",
};
static const char *const s_seq_hints[2] = {
    "2/8 SEL 4/6 EDIT 5 FLD 10 BACK",
    "3 INS 9 DEL 4/6 EDIT 5 FLD",
};

static void ui_build_main(void)
{
    char label[10];
    char value[16];
    ecg_rhythm_t rhythm = EcgEngine_GetRhythm();
    uint8_t running = EcgEngine_IsRunning();
    uint8_t clip = EcgUi_IsClipping();
    uint8_t i;

    for (i = 0u; i < UI_ROWS; i++) want_fill_row(i, COL_TEXT, COL_BG);

    /* Header: title, output state, rail-clip marker. */
    want_fill_row(0u, COL_TEXT, COL_HDR_BG);
    want_text(0u, 0u, "ECG-Gen 1.1", COL_TEXT, COL_HDR_BG);
    if (running) {
        want_text(0u, 19u, "OUT ON", COL_ON, COL_HDR_BG);       /* cols 19..24 */
    } else {
        want_text(0u, 18u, "OUT OFF", COL_OFF, COL_HDR_BG);     /* cols 18..24 */
    }
    if (clip) {
        want_text(0u, 26u, "CLIP", COL_CLIP_FG, COL_CLIP_BG);   /* cols 26..29 */
    }

    /* Six parameter rows at y = 128..223 (grid rows 8..13). */
    for (i = 0u; i < 6u; i++) {
        uint8_t row = (uint8_t)(8u + i);
        uint8_t vlen;

        label[0] = '\0';
        value[0] = '\0';
        switch (i) {
        case 0u:
            (void)strcpy(label, "RHYTHM");
            ui_rhythm_name(rhythm, value, sizeof(value));
            break;
        case 1u:
            (void)strcpy(label, "HR");
            (void)snprintf(value, sizeof(value), "%d bpm",
                           (int)(EcgEngine_GetHeartRate() + 0.5f));
            break;
        case 2u:
            (void)strcpy(label, "AMP");
            ui_fmt_volts(value, sizeof(value), EcgEngine_GetAmplitude(), "Vpp");
            break;
        case 3u:
            (void)strcpy(label, "BIAS");
            ui_fmt_volts(value, sizeof(value), EcgEngine_GetBias(), "V");
            break;
        case 4u:
            (void)strcpy(label, "HUM");
            ui_fmt_volts(value, sizeof(value), EcgEngine_GetHum(), "Vpp");
            break;
        default:
            if (ui_rhythm_pvc(rhythm)) {
                (void)strcpy(label, "CI");
                (void)snprintf(value, sizeof(value), "%d ms",
                               (int)(EcgEngine_GetCouplingMs() + 0.5f));
            } else if (rhythm == ECG_RHYTHM_CUSTOM) {
                (void)strcpy(label, "SEQ");
                (void)strcpy(value, "EDIT >");
            } else {
                (void)strcpy(label, "---");
            }
            break;
        }

        vlen = (uint8_t)strlen(value);
        if (s_sel == i) {
            /* Selected row: whole 30-character row inverted. */
            want_fill_row(row, COL_SEL_FG, COL_SEL_BG);
            want_text(row, 1u, label, COL_SEL_FG, COL_SEL_BG);
            if (vlen > 0u) {
                want_text(row, (uint8_t)(29u - vlen), value, COL_SEL_FG, COL_SEL_BG);
            }
        } else {
            want_text(row, 1u, label, COL_LABEL, COL_BG);
            if (vlen > 0u) {
                want_text(row, (uint8_t)(29u - vlen), value, COL_TEXT, COL_BG);
            }
        }
    }

    /* Footer hints (rotate every 3 s so every key is documented). */
    want_text(14u, 0u, s_main_hints[s_hint_idx], COL_HINT, COL_BG);
}

static void ui_clamp_editor(void)
{
    uint8_t len = EcgEngine_GetSeqLen();
    uint8_t max_top;

    if (len < 1u) len = 1u;
    if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
    if (s_slot >= len) s_slot = (uint8_t)(len - 1u);
    if (s_slot < s_seq_top) s_seq_top = s_slot;
    if (s_slot >= (uint8_t)(s_seq_top + UI_SEQ_ROWS)) {
        s_seq_top = (uint8_t)(s_slot - (UI_SEQ_ROWS - 1u));
    }
    max_top = (len > UI_SEQ_ROWS) ? (uint8_t)(len - UI_SEQ_ROWS) : 0u;
    if (s_seq_top > max_top) s_seq_top = max_top;
}

static void ui_build_seq(void)
{
    char line[36];
    uint8_t r, c, vis;
    uint8_t len = EcgEngine_GetSeqLen();

    ui_clamp_editor();
    if (len < 1u) len = 1u;
    if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;

    for (r = 0u; r < UI_ROWS; r++) want_fill_row(r, COL_TEXT, COL_BG);

    /* Header: CUSTOM SEQUENCE  <n>/16 */
    want_fill_row(0u, COL_TEXT, COL_HDR_BG);
    (void)snprintf(line, sizeof(line), "CUSTOM SEQUENCE  %u/16", (unsigned)len);
    want_text(0u, 0u, line, COL_TEXT, COL_HDR_BG);

    /* Scrolling window of 13 slot rows: "  1  N   800ms" padded to 30. */
    for (vis = 0u; vis < UI_SEQ_ROWS; vis++) {
        uint8_t idx = (uint8_t)(s_seq_top + vis);
        ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
        float rr = 0.0f;
        int ms;

        r = (uint8_t)(UI_SEQ_TOP_ROW + vis);
        if (idx >= len) continue;           /* empty row stays blank */
        EcgEngine_GetSeqSlot(idx, &tpl, &rr);
        ms = (int)(rr + 0.5f);
        (void)snprintf(line, sizeof(line), "%3u  %c  %4dms",
                       (unsigned)(idx + 1u), ui_tpl_letter((uint8_t)tpl), ms);

        if (idx == s_slot) {
            want_fill_row(r, COL_EDIT_SEL_FG, COL_EDIT_SEL_BG);
            want_text(r, 0u, line, COL_EDIT_SEL_FG, COL_EDIT_SEL_BG);
            if (s_field == ECG_UI_FIELD_TPL) {
                want_putc(r, 5u, line[5], COL_EDIT_FLD_FG, COL_EDIT_FLD_BG);
            } else {
                /* The 4-character %4d interval field: columns 8..11. */
                for (c = 8u; c <= 11u; c++) {
                    want_putc(r, c, line[c], COL_EDIT_FLD_FG, COL_EDIT_FLD_BG);
                }
            }
        } else {
            want_text(r, 0u, line, COL_TEXT, COL_BG);
        }
    }

    want_text(14u, 0u, s_seq_hints[s_hint_idx], COL_HINT, COL_BG);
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

/* ----------------------------------------------------------------- actions */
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
    s_text_dirty = 1u;
}

static void ui_step_centivolts(float cur, int delta_cv, int lo_cv, int hi_cv,
                               void (*setter)(float))
{
    int cv = (int)(cur * 100.0f + 0.5f) + delta_cv;
    if (cv < lo_cv) cv = lo_cv;
    if (cv > hi_cv) cv = hi_cv;
    setter((float)cv / 100.0f);
}

static void ui_adjust_main(int8_t dir)
{
    switch (s_sel) {
    case 0u: {          /* RHYTHM: cycle through the nine rhythms */
        int r = (int)EcgEngine_GetRhythm();
        r += (int)dir;
        if (r < 0) r = (int)ECG_RHYTHM_COUNT - 1;
        if (r >= (int)ECG_RHYTHM_COUNT) r = 0;
        EcgEngine_SetRhythm((ecg_rhythm_t)r);
        break;
    }
    case 1u: {          /* HR: 1 bpm */
        int bpm = (int)(EcgEngine_GetHeartRate() + 0.5f) + (int)dir;
        if (bpm < (int)ECG_HR_MIN_BPM) bpm = (int)ECG_HR_MIN_BPM;
        if (bpm > (int)ECG_HR_MAX_BPM) bpm = (int)ECG_HR_MAX_BPM;
        EcgEngine_SetHeartRate((float)bpm);
        break;
    }
    case 2u:            /* AMP: 0.05 Vpp, 0.10..3.30 */
        ui_step_centivolts(EcgEngine_GetAmplitude(), (int)dir * 5, 10, 330,
                           EcgEngine_SetAmplitude);
        break;
    case 3u:            /* BIAS: 0.05 V, 0.00..3.30 */
        ui_step_centivolts(EcgEngine_GetBias(), (int)dir * 5, 0, 330,
                           EcgEngine_SetBias);
        break;
    case 4u:            /* HUM: 0.05 Vpp, 0.00..3.30 */
        ui_step_centivolts(EcgEngine_GetHum(), (int)dir * 5, 0, 330,
                           EcgEngine_SetHum);
        break;
    default: {          /* row 6: CI only for the PVC rhythms */
        if (ui_rhythm_pvc(EcgEngine_GetRhythm())) {
            int ci = (int)(EcgEngine_GetCouplingMs() + 0.5f) + (int)dir * 10;
            if (ci < (int)ECG_CI_MIN_MS) ci = (int)ECG_CI_MIN_MS;
            if (ci > (int)ECG_CI_MAX_MS) ci = (int)ECG_CI_MAX_MS;
            EcgEngine_SetCouplingMs((float)ci);
        }
        break;
    }
    }
    s_text_dirty = 1u;
}

static void ui_edit_field(int8_t dir)
{
    uint8_t len = EcgEngine_GetSeqLen();
    ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
    float rr = 0.0f;

    if (len < 1u) len = 1u;
    if (s_slot >= len) s_slot = (uint8_t)(len - 1u);
    EcgEngine_GetSeqSlot(s_slot, &tpl, &rr);

    if (s_field == ECG_UI_FIELD_TPL) {
        int t = (int)tpl + (int)dir;
        if (t < 0) t = (int)ECG_TPL_COUNT - 1;
        if (t >= (int)ECG_TPL_COUNT) t = 0;
        EcgEngine_SetSeqSlot(s_slot, (ecg_tpl_id_t)t, rr);
    } else {
        int ms = (int)(rr + 0.5f) + (int)dir * 10;
        if (ms < (int)ECG_SEQ_MIN_MS) ms = (int)ECG_SEQ_MIN_MS;
        if (ms > (int)ECG_SEQ_MAX_MS) ms = (int)ECG_SEQ_MAX_MS;
        EcgEngine_SetSeqSlot(s_slot, tpl, (float)ms);
    }
    s_text_dirty = 1u;
}

static void ui_seq_insert(void)
{
    ecg_tpl_id_t tpl[ECG_SEQ_MAX];
    float rr[ECG_SEQ_MAX];
    uint8_t len = EcgEngine_GetSeqLen();
    uint8_t i;

    if (len < 1u) len = 1u;
    if (s_slot >= len) s_slot = (uint8_t)(len - 1u);
    if (len >= (uint8_t)ECG_SEQ_MAX) return;        /* already 16 slots */

    for (i = 0u; i < len; i++) {
        tpl[i] = ECG_TPL_NORMAL;
        rr[i] = 0.0f;
        EcgEngine_GetSeqSlot(i, &tpl[i], &rr[i]);
    }
    /* Shift the tail up by one slot (write from the top so nothing already
     * read is overwritten), then put the copy right after the cursor. */
    for (i = len; i > (uint8_t)(s_slot + 1u); i--) {
        EcgEngine_SetSeqSlot(i, tpl[i - 1u], rr[i - 1u]);
    }
    EcgEngine_SetSeqSlot((uint8_t)(s_slot + 1u), tpl[s_slot], rr[s_slot]);
    EcgEngine_SetSeqLen((uint8_t)(len + 1u));
    s_slot = (uint8_t)(s_slot + 1u);                /* cursor on the copy */
    ui_clamp_editor();
    s_text_dirty = 1u;
}

static void ui_seq_delete(void)
{
    ecg_tpl_id_t tpl[ECG_SEQ_MAX];
    float rr[ECG_SEQ_MAX];
    uint8_t len = EcgEngine_GetSeqLen();
    uint8_t i;

    if (len <= 1u) return;                          /* at least one slot */
    if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
    if (s_slot >= len) s_slot = (uint8_t)(len - 1u);

    for (i = 0u; i < len; i++) {
        tpl[i] = ECG_TPL_NORMAL;
        rr[i] = 0.0f;
        EcgEngine_GetSeqSlot(i, &tpl[i], &rr[i]);
    }
    for (i = s_slot; i < (uint8_t)(len - 1u); i++) {
        EcgEngine_SetSeqSlot(i, tpl[i + 1u], rr[i + 1u]);
    }
    EcgEngine_SetSeqLen((uint8_t)(len - 1u));
    ui_clamp_editor();
    s_text_dirty = 1u;
}

static void ui_action(uint8_t key)
{
    if (s_page == ECG_UI_PAGE_MAIN) {
        switch (key) {
        case 2u:
            s_sel = (uint8_t)((s_sel + 1u) % 6u);
            s_text_dirty = 1u;
            break;
        case 8u:
            s_sel = (uint8_t)((s_sel + 5u) % 6u);
            s_text_dirty = 1u;
            break;
        case 4u:
            ui_adjust_main(-1);
            break;
        case 6u:
            ui_adjust_main(1);
            break;
        case 5u:
            EcgEngine_SetRunning((uint8_t)!EcgEngine_IsRunning());
            s_text_dirty = 1u;
            break;
        case 10u:
            if (EcgEngine_GetRhythm() != ECG_RHYTHM_CUSTOM) {
                EcgEngine_SetRhythm(ECG_RHYTHM_CUSTOM);
            }
            s_page = ECG_UI_PAGE_SEQ;
            s_slot = 0u;
            s_field = ECG_UI_FIELD_TPL;
            s_seq_top = 0u;
            ui_invalidate_rows(1u, 7u);     /* waveform area becomes text rows */
            s_text_dirty = 1u;
            break;
        default:
            break;
        }
    } else {
        uint8_t len = EcgEngine_GetSeqLen();
        if (len < 1u) len = 1u;
        if (len > (uint8_t)ECG_SEQ_MAX) len = (uint8_t)ECG_SEQ_MAX;
        switch (key) {
        case 2u:
            if ((uint8_t)(s_slot + 1u) < len) s_slot++;
            ui_clamp_editor();
            s_text_dirty = 1u;
            break;
        case 8u:
            if (s_slot > 0u) s_slot--;
            ui_clamp_editor();
            s_text_dirty = 1u;
            break;
        case 4u:
            ui_edit_field(-1);
            break;
        case 6u:
            ui_edit_field(1);
            break;
        case 5u:
            s_field = (s_field == ECG_UI_FIELD_TPL) ? ECG_UI_FIELD_MS : ECG_UI_FIELD_TPL;
            s_text_dirty = 1u;
            break;
        case 3u:
            ui_seq_insert();
            break;
        case 9u:
            ui_seq_delete();
            break;
        case 10u:
            s_page = ECG_UI_PAGE_MAIN;
            /* Rebuild the waveform area from scratch on the main page. */
            s_wave_state = WAVE_INIT;
            s_wave_col = 0u;
            s_pen_x = 0u;
            s_have_prev = 0u;
            s_env_n = 0u;
            ui_invalidate_rows(1u, 7u);
            s_text_dirty = 1u;
            break;
        default:
            break;
        }
    }
}

static void ui_handle_event(uint8_t ev, uint32_t now)
{
    uint8_t key;

    if ((ev & BOARD_KEY_RELEASE) != 0u) {
        key = (uint8_t)(ev & 0x7Fu);
        if (s_rep_key != 0u && (key == 0u || key == s_rep_key)) s_rep_key = 0u;
        if (s_lp16_active && (key == 0u || key == 16u)) s_lp16_active = 0u;
        return;
    }

    key = ev;
    if (key < 1u || key > 16u) return;

    /* Any new press ends the previous hold and cancels a pending reset. */
    s_rep_key = 0u;
    if (key == 16u) {
        if (s_page == ECG_UI_PAGE_MAIN) {
            s_lp16_active = 1u;
            s_lp16_fired = 0u;
            s_lp16_t0_ms = now;
        }
        return;
    }
    s_lp16_active = 0u;

    ui_action(key);

    if (key == 2u || key == 4u || key == 6u || key == 8u) {
        s_rep_key = key;
        s_rep_next_ms = now + UI_REPEAT_DELAY_MS;
    }
}

/* ----------------------------------------------------------------- 7-segment */
static void ui_update_seg(void)
{
    uint16_t want = BOARD_SEG_BLANK;

    if (EcgEngine_IsRunning()) {
        ecg_rhythm_t r = EcgEngine_GetRhythm();
        if (r == ECG_RHYTHM_CUSTOM) {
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
                /* Mean rate 60000 * len / sum(interval), rounded. */
                mean = (60000u * (uint32_t)len + sum / 2u) / sum;
            }
            if (mean > 999u) mean = 999u;
            want = (uint16_t)mean;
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
static void ui_render_text(void)
{
    uint8_t r, c;

    for (r = 0u; r < UI_ROWS; r++) {
        if (!ui_row_is_text(r)) continue;
        for (c = 0u; c < UI_COLS; c++) {
            ui_cell_t *w = &s_want[r][c];
            ui_cell_t *sh = &s_shown[r][c];
            uint32_t cost = ui_cost_px(UI_CHAR_PX);
            char glyph[2];

            if (sh->valid && sh->ch == w->ch && sh->fg == w->fg && sh->bg == w->bg) {
                continue;
            }
            if (s_budget < cost) return;        /* budget used up: resume next call */
            glyph[0] = w->ch;
            glyph[1] = '\0';
            Board_Text((int16_t)(c * (uint8_t)UI_CHAR_W), (int16_t)(r * (uint8_t)UI_CHAR_H),
                       BOARD_TEXT_8x16, w->fg, w->bg, glyph);
            s_budget -= cost;
            *sh = *w;
            sh->valid = 1u;
        }
    }
}

/* Vertical pixel for a 12-bit DAC code: 3.3 V at the top row, 0 V at the
 * bottom row of the waveform area. */
static int16_t wave_y_of_code(uint16_t code)
{
    uint32_t span = (uint32_t)(UI_WAVE_H - 1);
    return (int16_t)(UI_WAVE_Y0 + (UI_WAVE_H - 1) - (int16_t)(((uint32_t)code * span + 2047u) / 4095u));
}

/* Grid line rows (offsets inside the waveform area): 3.3 V, 2.475 V,
 * 1.65 V, 0.825 V, 0 V. */
static const uint8_t s_hgrid_dy[5] = { 0u, 28u, 56u, 83u, 111u };

#define WAVE_STATIC_MAX_COST (ui_cost_px(UI_WAVE_H) + 5u * ui_cost_px(1u))
#define WAVE_SEG_MAX_COST    (ui_cost_px(UI_WAVE_H))
#define WAVE_TICK_MAX_COST   (WAVE_STATIC_MAX_COST + WAVE_SEG_MAX_COST)

/* Refill one column with the background and put its grid pixels back. */
static uint32_t wave_static_col(uint8_t x)
{
    uint32_t cost;
    uint8_t i;

    Board_FillRect((int16_t)x, UI_WAVE_Y0, (int16_t)x, UI_WAVE_Y0 + UI_WAVE_H - 1, COL_BG);
    cost = ui_cost_px(UI_WAVE_H);
    if (x != 0u && x < (uint8_t)(UI_WAVE_COLS - 1) && (x % 24u) == 0u) {
        /* Vertical grid line every 24 columns (240 ms). */
        Board_FillRect((int16_t)x, UI_WAVE_Y0, (int16_t)x, UI_WAVE_Y0 + UI_WAVE_H - 1, COL_GRID);
        cost += ui_cost_px(UI_WAVE_H);
    } else {
        for (i = 0u; i < 5u; i++) {
            int16_t yy = (int16_t)(UI_WAVE_Y0 + s_hgrid_dy[i]);
            Board_FillRect((int16_t)x, yy, (int16_t)x, yy, COL_GRID);
            cost += ui_cost_px(1u);
        }
    }
    return cost;
}

/* One sweep tick: erase the column entering the erase bar ahead of the pen,
 * draw the new envelope column connected to the previous column. */
static uint32_t wave_draw_tick(uint16_t vmin, uint16_t vmax)
{
    uint32_t cost;
    uint8_t p = s_pen_x;
    uint8_t ex = (uint8_t)(((uint16_t)p + UI_ERASE_AHEAD) % UI_WAVE_COLS);
    int16_t y_top = wave_y_of_code(vmax);
    int16_t y_bot = wave_y_of_code(vmin);
    int16_t top = y_top;
    int16_t bot = y_bot;

    cost = wave_static_col(ex);

    if (s_have_prev) {
        if (s_prev_y < top) top = s_prev_y;
        if (s_prev_y > bot) bot = s_prev_y;
    }
    if (top < UI_WAVE_Y0) top = UI_WAVE_Y0;
    if (bot > UI_WAVE_Y0 + UI_WAVE_H - 1) bot = (int16_t)(UI_WAVE_Y0 + UI_WAVE_H - 1);
    if (bot < top) bot = top;

    Board_FillRect((int16_t)p, top, (int16_t)p, bot, COL_WAVE);
    cost += ui_cost_px((uint32_t)(uint16_t)(bot - top + 1));

    s_prev_y = (int16_t)((y_top + y_bot) / 2);
    s_have_prev = 1u;
    p = (uint8_t)(p + 1u);
    if (p >= (uint8_t)UI_WAVE_COLS) {
        p = 0u;
        s_have_prev = 0u;           /* do not connect the right edge to column 0 */
    }
    s_pen_x = p;
    return cost;
}

static void wave_task(void)
{
    uint16_t v;

    if (s_wave_state == WAVE_INIT) {
        while (s_wave_col < (uint8_t)UI_WAVE_COLS) {
            if (s_budget < WAVE_STATIC_MAX_COST) return;
            s_budget -= wave_static_col(s_wave_col);
            s_wave_col++;
        }
        /* Grid ready: start sweeping from column 0. */
        s_wave_state = WAVE_RUN;
        s_pen_x = 0u;
        s_have_prev = 0u;
        s_env_n = 0u;
    }

    for (;;) {
        if (s_env_n >= UI_SPP) {
            /* A full 10 ms column is waiting: draw it if the budget allows. */
            if (s_budget < WAVE_TICK_MAX_COST) return;
            s_budget -= wave_draw_tick(s_env_min, s_env_max);
            s_env_n = 0u;
            continue;
        }
        if (!EcgEngine_PopDisplaySample(&v)) return;
        if (s_env_n == 0u) {
            s_env_min = v;
            s_env_max = v;
        } else {
            if (v < s_env_min) s_env_min = v;
            if (v > s_env_max) s_env_max = v;
        }
        s_env_n++;
    }
}

/* ----------------------------------------------------------------- public API */
void EcgUi_Init(void)
{
    uint8_t r, c;

    s_page = ECG_UI_PAGE_MAIN;
    s_sel = 0u;
    s_slot = 0u;
    s_field = ECG_UI_FIELD_TPL;
    s_seq_top = 0u;
    s_text_dirty = 1u;
    s_hint_idx = 0u;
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
            s_shown[r][c].valid = 0u;
            s_want[r][c].valid = 0u;
        }
    }

    s_wave_state = WAVE_INIT;
    s_wave_col = 0u;
    s_pen_x = 0u;
    s_have_prev = 0u;
    s_prev_y = 0;
    s_env_n = 0u;
    s_env_min = 0u;
    s_env_max = 0u;
    s_budget = 0u;
}

void EcgUi_InjectKey(uint8_t key)
{
    if (key >= 1u && key <= 16u) {
        ui_keyq_push(key);
    }
}

void EcgUi_InjectRelease(uint8_t key)
{
    if (key <= 16u) {
        ui_keyq_push((uint8_t)(BOARD_KEY_RELEASE | key));
    }
}

void EcgUi_GetState(ecg_ui_state_t *state)
{
    if (state == 0) return;
    state->page = s_page;
    state->sel = s_sel;
    state->slot = s_slot;
    state->field = s_field;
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

    if (s_text_dirty) return 1u;
    if (s_page == ECG_UI_PAGE_MAIN && s_wave_state == WAVE_INIT) return 1u;
    for (r = 0u; r < UI_ROWS; r++) {
        if (!ui_row_is_text(r)) continue;
        for (c = 0u; c < UI_COLS; c++) {
            const ui_cell_t *w = &s_want[r][c];
            const ui_cell_t *sh = &s_shown[r][c];
            if (!sh->valid || sh->ch != w->ch || sh->fg != w->fg || sh->bg != w->bg) {
                return 1u;
            }
        }
    }
    return 0u;
}

uint8_t EcgUi_PeekRow(uint8_t row, char *out31)
{
    uint8_t c;
    if (row >= UI_ROWS || out31 == 0) return 0u;
    for (c = 0u; c < UI_COLS; c++) out31[c] = s_want[row][c].ch;
    out31[UI_COLS] = '\0';
    return 1u;
}

void EcgUi_Task(void)
{
    uint32_t now = Board_Millis();
    uint8_t ev;
    uint8_t hint;
    ui_snapshot_t cur;
    uint16_t dummy;

    s_budget = UI_DRAW_BUDGET_BYTES;

    /* 1. Hardware events: keypad matrix (CH455) and the KEY1 button. */
    while ((ev = Board_Key_Get()) != BOARD_KEY_NONE) {
        ui_keyq_push(ev);
    }
    if (Board_Key1Pressed()) {
        EcgEngine_SetRunning((uint8_t)!EcgEngine_IsRunning());
        s_text_dirty = 1u;
    }

    /* 2. Queued key events (hardware queue or EcgUi_InjectKey). */
    while ((ev = ui_keyq_pop()) != 0u) {
        ui_handle_event(ev, now);
    }

    /* 3. Auto-repeat of the held key (2/4/6/8): 400 ms delay, then 100 ms. */
    if (s_rep_key != 0u) {
        uint8_t guard = 0u;
        while ((int32_t)(now - s_rep_next_ms) >= 0) {
            ui_action(s_rep_key);
            s_rep_next_ms += UI_REPEAT_PERIOD_MS;
            guard++;
            if (guard >= UI_REPEAT_MAX_CATCHUP) {
                s_rep_next_ms = now + UI_REPEAT_PERIOD_MS;
                break;
            }
        }
    }

    /* 4. Long press of 16 on the main page: restore engine defaults. */
    if (s_lp16_active && !s_lp16_fired &&
        (int32_t)(now - s_lp16_t0_ms) >= (int32_t)UI_LONG16_MS) {
        s_lp16_fired = 1u;
        ui_restore_defaults();
    }

    /* 5. 7-segment display: heart rate, or the mean rate of the custom
     *    sequence, blank while the output is off. */
    ui_update_seg();

    /* 6. Rebuild the desired text when the hint rotates or any engine setting
     *    changed (including changes made over USB). */
    hint = (uint8_t)((now / UI_HINT_PERIOD_MS) & 1u);
    if (hint != s_hint_idx) {
        s_hint_idx = hint;
        s_text_dirty = 1u;
    }
    ui_read_snapshot(&cur);
    if (!s_snap_valid || memcmp(&cur, &s_snap, sizeof(cur)) != 0) {
        s_snap = cur;
        s_snap_valid = 1u;
        s_text_dirty = 1u;
    }
    if (s_text_dirty) {
        if (s_page == ECG_UI_PAGE_SEQ) ui_build_seq();
        else ui_build_main();
        s_text_dirty = 0u;
    }

    /* 7. Draw: changed text cells first, then the waveform sweep. */
    ui_render_text();
    if (s_page == ECG_UI_PAGE_MAIN) {
        wave_task();
    } else {
        /* Editor page: the display tap keeps running; discard its samples so
         * the sweep starts fresh when the main page is shown again. */
        while (EcgEngine_PopDisplaySample(&dummy)) {
            /* discard */
        }
    }
}
