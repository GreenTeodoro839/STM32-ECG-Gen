/**
 * ecg_engine.h - real-data ECG waveform synthesis for the STM32F429 DAC.
 *
 * Beat templates come from the MIT-BIH Arrhythmia Database (see
 * ecg_templates.h).  A small rhythm engine places those beats at the requested
 * heart rate, so rate/rhythm/amplitude can be changed independently.
 *
 * Output: PA4 (DAC1 channel 1), updated by TIM6 + DMA at 2000 Sa/s.
 * The DAC is used as a full-scale analog test source: 0..3.3 V single-ended.
 * The amplitude is peak-to-peak volts (Vpp) of the templates used by the
 * current rhythm, and the DC bias is the level at the centre of that swing:
 * at bias b and amplitude a the lowest sample sits at b - a/2 and the highest
 * at b + a/2.  Bias defaults to 1.65 V (mid-scale) and may be set anywhere in
 * 0..3.3 V; it is not limited to keep the waveform inside the rails, only the
 * final DAC clamp to 0..4095 applies.  With RUN 0 the output fades to the
 * bias level: ECG amplitude and hum both go to zero, so a paused device
 * always gives a silent line at the bias voltage.  The 50 Hz power-line sine
 * is added on top of the running ECG with independent amplitude.  Telemetry:
 * one 12-bit DAC value every 5th output sample (400 Sa/s).
 *
 * Rhythms: the eight built-in patterns play at the heart rate set by
 * EcgEngine_SetHeartRate().  In bigeminy, trigeminy and couplet the beat that
 * follows a normal beat too early is a premature ventricular contraction
 * (PVC): its interval is the coupling interval, set by
 * EcgEngine_SetCouplingMs() and limited to 150..1500 ms and at most 80 % of
 * the normal R-R interval.  The interval after the PVC is the compensatory
 * pause, so the mean rate over a pattern still equals the HR setting.
 *
 * Rhythm changes and scaling: every voice captures the template range
 * (mid/span) of the rhythm it was started under, so beats already sounding
 * are never rescaled.  A switch to a rhythm with a different range lets the
 * old voices ring out (less than one 0.8 s template) and then starts the new
 * rhythm; rhythms that share a range (normal/afib, or vt and the PVC-based
 * patterns) can overlap and switch immediately.
 */
#ifndef ECG_ENGINE_H
#define ECG_ENGINE_H

#include <stdint.h>

#include "ecg_templates.h"

#ifdef __cplusplus
extern "C" {
#endif

#define ECG_OUT_FS_HZ        2000u   /* DAC update rate                  */
#define ECG_TELEMETRY_FS_HZ   400u   /* streamed samples per second      */
#define ECG_DAC_MID          2048u   /* 12-bit code of 1.65 V            */
#define ECG_DAC_MID_V        1.65f   /* default DC bias = p-p centre     */
#define ECG_DAC_FULL_SCALE_V 3.3f    /* DAC reference / full-scale swing  */
#define ECG_BIAS_MIN_V       0.0f    /* DC bias range: centre of the Vpp */
#define ECG_BIAS_MAX_V       3.3f
#define ECG_BIAS_DEFAULT_V   ECG_DAC_MID_V
#define ECG_AMP_MIN_VPP      0.1f
#define ECG_AMP_MAX_VPP      3.3f    /* maximum symmetric swing (Vpp)     */
#define ECG_AMP_DEFAULT_VPP  3.0f    /* power-on default                  */
#define ECG_HR_MIN_BPM       15.0f
#define ECG_HR_MAX_BPM       300.0f
#define ECG_HR_DEFAULT_BPM   75.0f   /* power-on default                  */
#define ECG_HUM_MIN_VPP      0.0f    /* 50 Hz interference off            */
#define ECG_HUM_MAX_VPP      3.3f
#define ECG_HUM_FREQ_HZ      50.0f
#define ECG_CI_MIN_MS        150.0f  /* coupling interval range (ms)      */
#define ECG_CI_MAX_MS        1500.0f
#define ECG_CI_DEFAULT_MS    400.0f

/* Arbitrary waveform (ARB) playback: pure SRAM buffer (never written to
 * flash, cleared on power loss), looped at the requested sample rate through
 * the 2 kSa/s output with linear interpolation.  While ARB is active the DAC
 * stream is the pure waveform: AMP, BIAS, HUM, HR and rhythm are ignored,
 * and only RUN is honoured (RUN 0 fades to mid-scale, RUN 1 returns to the
 * exact waveform).  The 400 Sa/s telemetry and LCD display taps stay active. */
#define ECG_ARB_MAX_SAMPLES  32000u  /* 64 KB SRAM buffer                 */
#define ECG_ARB_MIN_FS_HZ    50.0f
#define ECG_ARB_MAX_FS_HZ    2000.0f

typedef enum {
    ECG_RHYTHM_NORMAL = 0,
    ECG_RHYTHM_BIGEMINY,
    ECG_RHYTHM_TRIGEMINY,
    ECG_RHYTHM_COUPLET,
    ECG_RHYTHM_VT,
    ECG_RHYTHM_AFIB,
    ECG_RHYTHM_LBBB,
    ECG_RHYTHM_RBBB,
    ECG_RHYTHM_COUNT
} ecg_rhythm_t;

/* Prepare state and restore all settings to their power-on defaults; call
 * after MX_DAC_Init()/MX_TIM6_Init()/MX_DMA_Init(). */
void EcgEngine_Init(void);

/* Start TIM6-triggered DAC output.  Call once from main(). */
void EcgEngine_Start(void);

void EcgEngine_SetAmplitude(float vpp);      /* peak-to-peak volts, clamped */
void EcgEngine_SetBias(float v);             /* DC bias volts, clamped to  */
                                             /* BIAS_MIN..MAX; centre of    */
                                             /* the p-p swing               */
void EcgEngine_SetHum(float vpp);            /* additive 50 Hz, Vpp          */
void EcgEngine_SetHeartRate(float bpm);      /* clamped to HR_MIN..MAX  */
void EcgEngine_SetRhythm(ecg_rhythm_t r);
void EcgEngine_SetRunning(uint8_t on);       /* 0 = fade output to bias    */
void EcgEngine_SetStreaming(uint8_t on);

/* PVC coupling interval in ms, clamped to ECG_CI_MIN_MS..ECG_CI_MAX_MS.
 * The effective coupling is further limited to 80 % of the normal R-R
 * interval of the HR setting.  Default 400 ms.  Used by bigeminy,
 * trigeminy and couplet only. */
void EcgEngine_SetCouplingMs(float ms);

float EcgEngine_GetAmplitude(void);
float EcgEngine_GetBias(void);
float EcgEngine_GetHum(void);
float EcgEngine_GetHeartRate(void);
float EcgEngine_GetCouplingMs(void);
ecg_rhythm_t EcgEngine_GetRhythm(void);
uint8_t EcgEngine_IsRunning(void);
uint8_t EcgEngine_IsStreaming(void);

const char *EcgEngine_RhythmKey(ecg_rhythm_t r);
int EcgEngine_RhythmFromKey(const char *key);   /* returns -1 if unknown */

/* Pop one telemetry sample (0..4095).  Returns 0 when the ring is empty.
 * The ring is only fed while streaming is enabled (EcgEngine_SetStreaming). */
uint8_t EcgEngine_PopTelemetry(uint16_t *value);

/* ---- arbitrary waveform (ARB) ------------------------------------------ */

/* Start a new waveform upload of count samples at fs_hz Hz.  Returns 0 and
 * leaves all state unchanged when count is 0 or > ECG_ARB_MAX_SAMPLES, or
 * fs_hz is outside ECG_ARB_MIN_FS_HZ..ECG_ARB_MAX_FS_HZ (NaN included).
 * On success any running ARB playback is stopped first, then the loading
 * state is entered (active = 0, loading = 1, written = 0). */
uint8_t EcgEngine_ArbBegin(uint32_t count, float fs_hz);

/* Append n 12-bit samples (each clamped to 0..4095) while loading.  All or
 * nothing: returns 0 without writing when not loading, when samples is NULL
 * with n > 0, or when the batch would exceed the count given to
 * EcgEngine_ArbBegin(). */
uint8_t EcgEngine_ArbAppend(const uint16_t *samples, uint32_t n);

/* Commit the upload and start looped playback.  Succeeds only while loading
 * with exactly the requested number of samples written (>= 1).  On success
 * playback starts from the first sample; returns 1 when committed. */
uint8_t EcgEngine_ArbEnd(void);

/* Leave arbitrary-waveform mode (active or loading) and return to the
 * built-in ECG synthesis; safe to call at any time (idempotent). */
void EcgEngine_ArbStop(void);

uint8_t  EcgEngine_IsArbActive(void);
uint32_t EcgEngine_GetArbLen(void);        /* committed waveform length     */
float    EcgEngine_GetArbFs(void);         /* committed sample rate (Hz)    */
uint32_t EcgEngine_GetArbWritten(void);    /* samples written while loading */
uint8_t  EcgEngine_IsArbLoading(void);
uint32_t EcgEngine_GetArbTargetLen(void);  /* requested length while loading*/

/* Display tap: a second, independent ring of 12-bit DAC samples at the same
 * 400 Sa/s decimation (every 5th output sample; the decimation counter is
 * shared with the telemetry tap).  It is fed unconditionally, whatever the
 * streaming setting, so the on-board LCD waveform works with USB telemetry
 * off.  Capacity 128 samples (320 ms); when the ring is full the newest
 * sample is dropped (the ISR only sets a flag, the cost per output sample
 * is one increment and a compare).  Pop one sample like PopTelemetry:
 * returns 1 and writes *value (0..4095), or 0 when the ring is empty.
 * There is a single consumer (EcgUi_Task in the main loop). */
uint8_t EcgEngine_PopDisplaySample(uint16_t *value);

#ifdef __cplusplus
}
#endif

#endif /* ECG_ENGINE_H */
