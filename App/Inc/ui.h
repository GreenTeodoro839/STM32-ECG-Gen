/**
 * ui.h - on-board user interface of ECG-Gen (keypad + LCD + 7-segment).
 *
 * ui.c is hardware independent: it talks to the engine through ecg_engine.h
 * and to the board only through board.h (Board_Millis, Board_Key_Get,
 * Board_Key1Pressed, Board_Seg_Show, Board_Text - the draw API).  It never
 * caches settings: every redraw re-reads the engine getters and every edit
 * goes straight to the engine setters, so changes made over USB show up on
 * the LCD as well.
 *
 * Pages and keys:
 *   main page
 *     2 / 8     select row down / up (RHYTHM, HR, AMP, BIAS, HUM, row 6)
 *     4 / 6     decrease / increase selected row:
 *               RHYTHM cycles the nine rhythms, HR +-1 bpm, AMP/BIAS/HUM
 *               +-0.05 V, CI +-10 ms (only bigeminy/trigeminy/couplet)
 *     5         toggle output on/off
 *     10        open the custom sequence editor (switches rhythm to custom)
 *     hold 16   >= 2 s: restore all settings to the engine defaults
 *   sequence editor page (header "CUSTOM SEQUENCE  n/16")
 *     2 / 8     move the slot cursor (13-row scrolling window)
 *     4 / 6     change the highlighted field (template cycle N->V->L->R->N,
 *               interval +-10 ms clamped to 200..3000)
 *     5         switch the highlighted field between template and interval
 *     3         insert a copy of the current slot after it (max 16)
 *     9         delete the current slot (min 1)
 *     10        back to the main page
 *   KEY1        toggles output on/off on any page (KEY2 unused)
 *   Keys 2/4/6/8 auto-repeat while held: first repeat 400 ms after the press,
 *   then every 100 ms until release.
 *
 * EcgUi_Task() is strictly non-blocking: it never waits or delays.  Drawing
 * is done through the board draw API in small pieces bounded by a byte
 * budget per call (EcgUi_DrawBudgetBytes(), about 3 ms of SPI at 21 Mbit/s
 * including per-transfer overhead; no single draw call exceeds
 * EcgUi_MaxDrawCallBytes(), about 1 ms), so USB replies and telemetry keep
 * flowing while rows, pages or the waveform sweep are being drawn.
 */
#ifndef UI_H
#define UI_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    ECG_UI_PAGE_MAIN = 0,
    ECG_UI_PAGE_SEQ = 1
} ecg_ui_page_t;

typedef enum {
    ECG_UI_FIELD_TPL = 0,   /* template N/V/L/R highlighted in the editor */
    ECG_UI_FIELD_MS = 1     /* interval in ms highlighted in the editor   */
} ecg_ui_field_t;

typedef struct {
    uint8_t page;    /* ecg_ui_page_t: 0 = main, 1 = sequence editor      */
    uint8_t sel;     /* selected parameter row on the main page, 0..5     */
    uint8_t slot;    /* editor slot cursor, 0..15                         */
    uint8_t field;   /* ecg_ui_field_t                                    */
} ecg_ui_state_t;

/* Reset the UI state (main page, row 0 selected, editor at slot 0 template
 * field, no held keys).  Does not touch the engine.  The next EcgUi_Task()
 * starts the full redraw. */
void EcgUi_Init(void);

/* Main-loop task: poll keys, apply actions, auto-repeat/long-press timers,
 * update the 7-segment display, redraw what changed within the draw budget,
 * and sweep the waveform from the engine display tap.  Never blocks. */
void EcgUi_Task(void);

/* Key test hook: feed a key event into the same queue the hardware keypad
 * path uses.  EcgUi_InjectKey(key) with key 1..16 queues a press (the key
 * stays "held" for auto-repeat until a release event arrives);
 * EcgUi_InjectRelease(key) with key 1..16 (or 0 = any) queues the release.
 * The protocol "KEY <n>" command injects a complete tap: press + release. */
void EcgUi_InjectKey(uint8_t key);
void EcgUi_InjectRelease(uint8_t key);

/* UI state for the protocol "UI" test hook. */
void EcgUi_GetState(ecg_ui_state_t *state);

/* 1 when the settings can push the waveform into a DAC rail:
 * |bias - 1.65| + amp/2 + hum/2 > 1.65.  Same test as the LCD CLIP marker. */
uint8_t EcgUi_IsClipping(void);

/* ---- introspection for the native tests ---- */

/* 1 while a full redraw or row update is still pending (text cells differ
 * from what has been drawn, or the waveform area is still being cleared). */
uint8_t EcgUi_IsBusy(void);

/* Draw budget per EcgUi_Task() call and per single board draw call, in
 * pixel bytes (2 per pixel plus a fixed per-transfer overhead allowance). */
uint32_t EcgUi_DrawBudgetBytes(void);
uint32_t EcgUi_MaxDrawCallBytes(void);

/* Copy the 30-character desired text row (0..14, NUL terminated) of the
 * current page; returns 1 when row is valid. */
uint8_t EcgUi_PeekRow(uint8_t row, char *out31);

#ifdef __cplusplus
}
#endif

#endif /* UI_H */
