/**
 * ui.h - on-board user interface of ECG-Gen (keypad + LCD + 7-segment).
 *
 * ui.c is hardware independent: it talks to the engine through ecg_engine.h
 * and to the board only through board.h (Board_Millis, Board_Key_Get,
 * Board_Seg_Show, Board_FillRect, Board_HLine, Board_VLine, Board_Text and
 * Board_Glyph16 - the draw API).  It never caches settings: every redraw
 * re-reads the engine getters, so changes made over USB show up on the LCD
 * and the 7-segment display as well.
 *
 * Pages and keys:
 *   main page (30 half-width columns x 15 rows, 8x16 cells; rows 1..7 are the
 *              waveform area)
 *     header    title, heartbeat dot (blinks at the effective HR while
 *               output is on), output ON/OFF, rail-clip marker
 *     waveform  static benchtop-style one-cycle schematic (one stretched beat
 *               or one fixed pattern cycle, independent of HR; real templates
 *               and current amp/bias/hum settings; fixed 18-cycle HUM ripple;
 *               flat bias line when output is off); painted once, no periodic
 *               SPI traffic
 *     5 parameter rows (sel 0..4): RHYTHM, HR, AMP, BIAS, HUM
 *     4 / 8     previous / next row (auto-repeat: 400 ms, then every 100 ms)
 *     1..8      select one of the eight rhythms directly (rhythm row)
 *     minus     cycle rhythm backward / step HR -1 bpm / volts -0.05 V
 *     plus      cycle rhythm forward / step HR +1 bpm / volts +0.05 V
 *               (independent keys: board key 17 = '-' / left KEY18,
 *                board key 18 = '+' / right KEY17; auto-repeat)
 *     digits    on numeric rows start/continue a draft: HR 0..9 max 3 digits;
 *     '.'       AMP/BIAS/HUM accept digits and '.' (max 5 chars, max 2
 *               decimals; '.' on an empty buffer starts "0.")
 *     12        backspace while editing (empty buffer exits editing),
 *               otherwise open the help page
 *     15        confirm the draft: parse, call the engine setter (engine
 *               clamps), exit editing
 *     4 / 8     cancel an unconfirmed draft and switch row
 *     minus/plus while editing cancel the draft first, then step
 *     16        short press toggles output ON/OFF on release; holding it
 *               >= 2 s on the main page restores all engine defaults
 *   help page (ECG_UI_PAGE_HELP, the second page)
 *     4x4 key map with a short caption per key, independent-key hint, long
 *     press hint and footer.  Any key press (1..18) returns to the main page
 *     with no other action.
 *   ARB page (ECG_UI_PAGE_ARB, custom arbitrary-waveform playback)
 *     Entered automatically when the engine starts ARB playback (USB
 *     "ARB END").  The whole 240x240 screen is painted black with two dim
 *     grey centered lines: "自定义波形播放中" (row 6) and "按任意键返回"
 *     (row 8).  No header, waveform, footer, heartbeat dot or 7-segment
 *     output; once painted there is no periodic SPI traffic.  Any key press
 *     (1..18) stops ARB playback (EcgEngine_ArbStop) and returns to the main
 *     page with no other action; an external ARB STOP likewise returns to
 *     the main page automatically.
 *
 * EcgUi_Task() is strictly non-blocking: it never waits or delays.  Drawing
 * is done through the board draw API in small pieces bounded by a byte
 * budget per call (EcgUi_DrawBudgetBytes(), 7200 bytes; no single draw call
 * exceeds EcgUi_MaxDrawCallBytes(), 2400 bytes), so USB replies and telemetry
 * keep flowing while text, the help page or the static waveform preview are
 * drawn.
 */
#ifndef UI_H
#define UI_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef enum {
    ECG_UI_PAGE_MAIN = 0,
    ECG_UI_PAGE_HELP = 1,
    ECG_UI_PAGE_ARB = 2
} ecg_ui_page_t;

typedef struct {
    uint8_t page;    /* ecg_ui_page_t: 0 main, 1 help, 2 ARB                */
    uint8_t sel;     /* selected parameter row on main page, 0..4           */
    uint8_t editing; /* 1 while a numeric draft is being entered            */
} ecg_ui_state_t;

/* Right-hand cell of a 16x16 (wide) glyph in EcgUi_PeekRow(). */
#define UI_CP_WIDE_CONT 0xFFFFFFFFu

/* Reset the UI state (main page, row 0 selected, not editing, no held
 * keys).  Does not touch the engine.  The next EcgUi_Task() starts the
 * full main-page redraw. */
void EcgUi_Init(void);

/* Main-loop task: poll keys, apply actions, auto-repeat/long-press timers,
 * update the 7-segment display and heartbeat dot, redraw what changed within
 * the draw budget, and paint the static waveform preview when needed.  Never
 * blocks. */
void EcgUi_Task(void);

/* Key test hook: feed a key event into the same queue the hardware keypad
 * path uses.  EcgUi_InjectKey(key) with key 1..18 queues a press (the key
 * stays "held" for auto-repeat until a release event arrives);
 * EcgUi_InjectRelease(key) with key 0..18 (0 = clear repeat/long-press
 * state) queues BOARD_KEY_RELEASE|key.  The protocol "KEY <n>" command
 * injects a complete tap: press + release. */
void EcgUi_InjectKey(uint8_t key);
void EcgUi_InjectRelease(uint8_t key);

/* UI state for the protocol "UI" test hook. */
void EcgUi_GetState(ecg_ui_state_t *state);

/* 1 when the settings can push the waveform into a DAC rail:
 * |bias - 1.65| + amp/2 + hum/2 > 1.65.  Same test as the LCD CLIP marker. */
uint8_t EcgUi_IsClipping(void);

/* ---- introspection for the native tests ---- */

/* 1 while a redraw is still pending: on the main page text cells differ
 * from what has been drawn, the static waveform preview is still being
 * painted, or the heartbeat dot has not caught up; on the help page the help
 * painter is not finished yet. */
uint8_t EcgUi_IsBusy(void);

/* Draw budget per EcgUi_Task() call and per single board draw call, in
 * pixel bytes (2 per pixel plus a fixed 96-byte per-call overhead). */
uint32_t EcgUi_DrawBudgetBytes(void);
uint32_t EcgUi_MaxDrawCallBytes(void);

/* Copy the 30 desired cell codepoints of row 0..14 of the main-page grid
 * into out_cols[30]: a narrow (ASCII) cell holds its codepoint, the left
 * cell of a wide CJK glyph holds the codepoint and the following right-hand
 * cell holds UI_CP_WIDE_CONT.  Returns 1 when row is valid (0..14). */
uint8_t EcgUi_PeekRow(uint8_t row, uint32_t out_cols[30]);

#ifdef __cplusplus
}
#endif

#endif /* UI_H */
