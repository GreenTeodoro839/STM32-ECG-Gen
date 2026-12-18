/**
 * ecg_engine.h - real-data ECG waveform synthesis for the STM32F429 DAC.
 *
 * Beat templates come from the MIT-BIH Arrhythmia Database (see
 * ecg_templates.h).  A small rhythm engine places those beats at the requested
 * heart rate, so rate/rhythm/amplitude can be changed independently.
 *
 * Output: PA4 (DAC1 channel 1), updated by TIM6 + DMA at 2000 Sa/s.
 * The DAC is used as a full-scale analog test source: 0..3.3 V single-ended,
 * centred on a 1.65 V DC bias.  The amplitude is peak-to-peak volts (Vpp),
 * so a 1 Vpp setting swings 1.15..2.15 V and 3.3 Vpp covers 0..3.3 V.
 * A 50 Hz power-line sine can be added on top with independent amplitude.
 * Telemetry: one 12-bit DAC value every 5th output sample (400 Sa/s).
 */
#ifndef ECG_ENGINE_H
#define ECG_ENGINE_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define ECG_OUT_FS_HZ        2000u   /* DAC update rate                  */
#define ECG_TELEMETRY_FS_HZ   400u   /* streamed samples per second      */
#define ECG_DAC_MID          2048u   /* 12-bit mid-scale = 1.65 V        */
#define ECG_DAC_MID_V        1.65f   /* DC bias: p-p centre of the output */
#define ECG_DAC_FULL_SCALE_V 3.3f    /* DAC reference / full-scale swing  */
#define ECG_AMP_MIN_VPP      0.1f
#define ECG_AMP_MAX_VPP      3.3f    /* maximum symmetric swing (Vpp)     */
#define ECG_HR_MIN_BPM       30.0f
#define ECG_HR_MAX_BPM       200.0f
#define ECG_HUM_MIN_VPP      0.0f    /* 50 Hz interference off            */
#define ECG_HUM_MAX_VPP      3.3f
#define ECG_HUM_FREQ_HZ      50.0f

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

/* Prepare state; call after MX_DAC_Init()/MX_TIM6_Init()/MX_DMA_Init(). */
void EcgEngine_Init(void);

/* Start TIM6-triggered DAC DMA output.  Call once from main(). */
void EcgEngine_Start(void);

void EcgEngine_SetAmplitude(float vpp);      /* peak-to-peak volts, clamped */
void EcgEngine_SetHum(float vpp);            /* additive 50 Hz, Vpp          */
void EcgEngine_SetHeartRate(float bpm);      /* clamped to HR_MIN..MAX  */
void EcgEngine_SetRhythm(ecg_rhythm_t r);
void EcgEngine_SetRunning(uint8_t on);       /* 0 = fade output to silence */
void EcgEngine_SetStreaming(uint8_t on);

float EcgEngine_GetAmplitude(void);
float EcgEngine_GetHum(void);
float EcgEngine_GetHeartRate(void);
ecg_rhythm_t EcgEngine_GetRhythm(void);
uint8_t EcgEngine_IsRunning(void);
uint8_t EcgEngine_IsStreaming(void);

const char *EcgEngine_RhythmKey(ecg_rhythm_t r);
int EcgEngine_RhythmFromKey(const char *key);   /* returns -1 if unknown */

/* Pop one telemetry sample (0..4095).  Returns 0 when the ring is empty. */
uint8_t EcgEngine_PopTelemetry(uint16_t *value);

#ifdef __cplusplus
}
#endif

#endif /* ECG_ENGINE_H */
