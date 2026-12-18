/**
 * ecg_engine.c - real-data ECG synthesis engine, DAC + TIM6 + DMA.
 *
 * Timeline: a voice (one beat template) is started every R-R interval.  Each
 * template is played at its native 360 Hz duration, independent of the chosen
 * heart rate, so QRS morphology does not stretch when the rate changes.  At
 * high rates consecutive templates overlap slightly and are summed, which
 * mirrors the P/T-wave fusion of a real fast rhythm.
 *
 * All waveform shapes are in ecg_templates.c and come from MIT-BIH.
 */
#include "ecg_engine.h"
#include "ecg_templates.h"
#include "main.h"
#include "dac.h"
#include "tim.h"

#include <stddef.h>
#include <string.h>

#define TPL_FS_HZ          360.0f
#define TPL_STEP           (TPL_FS_HZ / (float)ECG_OUT_FS_HZ)   /* 0.18 */
#define TEL_DECIM          ((uint16_t)(ECG_OUT_FS_HZ / ECG_TELEMETRY_FS_HZ))
#define DAC_BUF_SAMPLES    256u
#define DAC_HALF_SAMPLES   (DAC_BUF_SAMPLES / 2u)
#define VOICE_COUNT        4u
#define TEL_RING_SIZE      512u
#define TEL_RING_MASK      (TEL_RING_SIZE - 1u)

typedef struct {
    uint8_t active;
    uint8_t tpl;
    float   delay;   /* output samples until the first template sample */
    float   phase;   /* template sample position (0 .. ECG_TPL_LEN)       */
} voice_t;

typedef struct {
    const uint8_t *seq;
    uint8_t        len;
} rhythm_pattern_t;

/* ---- rhythm patterns ---------------------------------------------------- */
static const uint8_t seq_normal[]    = { ECG_TPL_NORMAL };
static const uint8_t seq_bigeminy[]  = { ECG_TPL_NORMAL, ECG_TPL_PVC };
static const uint8_t seq_trigeminy[] = { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_PVC };
static const uint8_t seq_couplet[]   = { ECG_TPL_NORMAL, ECG_TPL_NORMAL, ECG_TPL_PVC, ECG_TPL_PVC };
static const uint8_t seq_vt[]        = { ECG_TPL_PVC };
static const uint8_t seq_afib[]      = { ECG_TPL_NORMAL };
static const uint8_t seq_lbbb[]      = { ECG_TPL_LBBB };
static const uint8_t seq_rbbb[]      = { ECG_TPL_RBBB };

static const rhythm_pattern_t s_patterns[ECG_RHYTHM_COUNT] = {
    [ECG_RHYTHM_NORMAL]    = { seq_normal,    sizeof(seq_normal)    },
    [ECG_RHYTHM_BIGEMINY]  = { seq_bigeminy,  sizeof(seq_bigeminy)  },
    [ECG_RHYTHM_TRIGEMINY] = { seq_trigeminy, sizeof(seq_trigeminy) },
    [ECG_RHYTHM_COUPLET]   = { seq_couplet,   sizeof(seq_couplet)   },
    [ECG_RHYTHM_VT]        = { seq_vt,        sizeof(seq_vt)        },
    [ECG_RHYTHM_AFIB]      = { seq_afib,      sizeof(seq_afib)      },
    [ECG_RHYTHM_LBBB]      = { seq_lbbb,      sizeof(seq_lbbb)      },
    [ECG_RHYTHM_RBBB]      = { seq_rbbb,      sizeof(seq_rbbb)      },
};

static const char *const s_rhythm_keys[ECG_RHYTHM_COUNT] = {
    "normal", "bigeminy", "trigeminy", "couplet",
    "vt", "afib", "lbbb", "rbbb",
};

/* 50.00 Hz power-line sine at 2 kSa/s: exactly 40 samples per cycle.
 * Q15 values; the engine scales it by the requested Vpp. */
static const int16_t s_hum_sin40[40] = {
    0, 5126, 10126, 14876, 19260, 23170, 26509, 29196, 31163, 32364,
    32767, 32364, 31163, 29196, 26509, 23170, 19260, 14876, 10126, 5126,
    0, -5126, -10126, -14876, -19260, -23170, -26509, -29196, -31163, -32364,
    -32767, -32364, -31163, -29196, -26509, -23170, -19260, -14876, -10126, -5126
};

/* ---- state -------------------------------------------------------------- */
static uint16_t s_dac_buf[DAC_BUF_SAMPLES];
static voice_t  s_voices[VOICE_COUNT];

static volatile float   s_amp_vpp = 3.0f;
static volatile float   s_hum_vpp = 0.0f;
static volatile float   s_hr_bpm = 75.0f;
static volatile uint8_t s_rhythm = ECG_RHYTHM_NORMAL;
static volatile uint8_t s_run    = 1u;
static volatile uint8_t s_stream = 1u;

static float   s_amp_cur;
static float   s_hum_cur;
static uint8_t s_hum_idx;
static float   s_next_voice_in;
static uint8_t s_pattern_idx;
static uint8_t s_afib_idx;
static uint8_t s_last_rhythm;
static uint8_t s_prev_run;
static float   s_range_mid_q;    /* (min+max)/2 of the active rhythm templates  */
static float   s_range_span_q;   /* max-min, mapped to the requested Vpp        */
static uint32_t s_lcg = 0x13579BDFu;

static volatile uint16_t s_tel_buf[TEL_RING_SIZE];
static volatile uint16_t s_tel_head;
static volatile uint16_t s_tel_tail;
static uint16_t s_tel_decim;

static float clampf(float v, float lo, float hi)
{
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static float rand_pm1(void)
{
    s_lcg = s_lcg * 1664525u + 1013904223u;
    return ((float)((s_lcg >> 8) & 0xFFFFu) / 32767.5f) - 1.0f;
}

static const char *rhythm_key(ecg_rhythm_t r)
{
    if ((unsigned)r >= ECG_RHYTHM_COUNT) return "normal";
    return s_rhythm_keys[r];
}

static int ci_equal(const char *a, const char *b)
{
    while (*a && *b) {
        char ca = *a++, cb = *b++;
        if (ca >= 'A' && ca <= 'Z') ca = (char)(ca + 32);
        if (cb >= 'A' && cb <= 'Z') cb = (char)(cb + 32);
        if (ca != cb) return 0;
    }
    return *a == '\0' && *b == '\0';
}

/* ---- synthesis ---------------------------------------------------------- */
static void voice_start(uint8_t tpl)
{
    uint32_t slot = 0;
    float oldest_phase = -1.0f;

    for (uint32_t i = 0; i < VOICE_COUNT; i++) {
        if (!s_voices[i].active) {
            slot = i;
            oldest_phase = -2.0f;
            break;
        }
        if (s_voices[i].phase > oldest_phase) {
            oldest_phase = s_voices[i].phase;
            slot = i;
        }
    }
    s_voices[slot].active = 1u;
    s_voices[slot].tpl = tpl;
    s_voices[slot].delay = 0.0f;
    s_voices[slot].phase = 0.0f;
}

/* Distance in output samples to the next beat's template start. */
static float next_rr_samples(void)
{
    float rr_ms;

    if (s_rhythm == ECG_RHYTHM_AFIB) {
        uint16_t base = ecg_afib_rr_ms[s_afib_idx % ECG_AFIB_RR_COUNT];
        s_afib_idx = (uint8_t)((s_afib_idx + 1u) % ECG_AFIB_RR_COUNT);
        /* Scale the recorded R-R sequence so its mean matches the HR knob. */
        rr_ms = (float)base * (60000.0f / s_hr_bpm) / (float)ecg_afib_rr_mean_ms;
    } else {
        rr_ms = 60000.0f / s_hr_bpm;
        if (s_rhythm != ECG_RHYTHM_VT) {
            rr_ms *= 1.0f + 0.015f * rand_pm1();   /* slight sinus variation */
        }
    }
    if (rr_ms < 250.0f) rr_ms = 250.0f;
    return rr_ms * (float)ECG_OUT_FS_HZ / 1000.0f;
}

static void telemetry_push(uint16_t v)
{
    uint16_t next = (uint16_t)((s_tel_head + 1u) & TEL_RING_MASK);
    if (next != s_tel_tail) {          /* drop sample when the ring is full */
        s_tel_buf[s_tel_head] = v;
        __DMB();
        s_tel_head = next;
    }
}

/* Peak-to-peak range of the templates used by a rhythm.  The p-p range is
 * centred on the DAC mid-point (1.65 V): at the requested Vpp the lowest
 * sample sits at 1.65 - Vpp/2 and the highest at 1.65 + Vpp/2.  The templates
 * are baseline-centred (isoelectric = 0), so the flat baseline ends up a
 * little below 1.65 V for asymmetric beats, but the p-p midpoint is exact. */
static void update_range(uint8_t rhythm)
{
    const rhythm_pattern_t *pat = &s_patterns[rhythm];
    int16_t mn = 32767;
    int16_t mx = -32768;
    for (uint8_t i = 0; i < pat->len; i++) {
        const ecg_tpl_t *t = &ecg_templates[pat->seq[i]];
        if (t->min_q < mn) mn = t->min_q;
        if (t->max_q > mx) mx = t->max_q;
    }
    s_range_mid_q = 0.5f * ((float)mn + (float)mx);
    s_range_span_q = (float)((int32_t)mx - (int32_t)mn);
    if (s_range_span_q < 1.0f) s_range_span_q = 1.0f;
}

static void engine_fill(uint16_t *dst, uint32_t n)
{
    uint8_t run = s_run;
    uint8_t rhythm = s_rhythm;
    float amp_target = run ? s_amp_vpp : 0.0f;
    float hum_target = run ? s_hum_vpp : 0.0f;

    if (run && !s_prev_run) {
        /* Clean restart: drop tails from before the pause. */
        memset(s_voices, 0, sizeof(s_voices));
        s_next_voice_in = 0.05f * (float)ECG_OUT_FS_HZ;
        s_pattern_idx = 0u;
        s_afib_idx = 0u;
    }
    s_prev_run = run;
    if (rhythm != s_last_rhythm) {
        s_pattern_idx = 0u;
        s_last_rhythm = rhythm;
        update_range(rhythm);
    }

    for (uint32_t i = 0; i < n; i++) {
        if (run) {
            if (s_next_voice_in <= 0.0f) {
                const rhythm_pattern_t *pat = &s_patterns[rhythm];
                uint8_t tpl = pat->seq[s_pattern_idx % pat->len];
                s_pattern_idx = (uint8_t)((s_pattern_idx + 1u) % pat->len);
                voice_start(tpl);
                s_next_voice_in += next_rr_samples();
            }
            s_next_voice_in -= 1.0f;
        }

        float sum_q = 0.0f;
        for (uint32_t v = 0; v < VOICE_COUNT; v++) {
            voice_t *vo = &s_voices[v];
            if (!vo->active) continue;
            if (vo->delay > 0.0f) {
                vo->delay -= 1.0f;
                continue;
            }
            const ecg_tpl_t *tpl = &ecg_templates[vo->tpl];
            uint32_t idx = (uint32_t)vo->phase;
            float frac = vo->phase - (float)idx;
            float a = (float)tpl->samples[idx];
            float b = (idx + 1u < ECG_TPL_LEN)
                    ? (float)tpl->samples[idx + 1u] : a;
            sum_q += a + (b - a) * frac;
            vo->phase += TPL_STEP;
            if (vo->phase >= (float)ECG_TPL_LEN) vo->active = 0u;
        }

        /* Smooth amplitude changes to avoid a click when sliders move. */
        s_amp_cur += (amp_target - s_amp_cur) * 0.002f;
        s_hum_cur += (hum_target - s_hum_cur) * 0.002f;

        /* Additive 50 Hz power-line interference, free-running. */
        float hum_n = (float)s_hum_sin40[s_hum_idx] * (1.0f / 32768.0f);
        if (++s_hum_idx >= 40u) s_hum_idx = 0u;

        /* Scale the rhythm's template p-p to the requested Vpp and centre it
         * on the DAC mid-point (1.65 V).  At amp = 0 this collapses exactly to
         * 1.65 V, so pausing fades the output to mid-scale instead of 0 V. */
        float ecg_v = ECG_DAC_MID_V
                    + (sum_q - s_range_mid_q) * (s_amp_cur / s_range_span_q);
        float hum_v = hum_n * (s_hum_cur * 0.5f);
        /* Single-ended 0..3.3 V output; clipping only with hum/overlap. */
        float volts = ecg_v + hum_v;
        int32_t dac = (int32_t)(volts * (4095.0f / ECG_DAC_FULL_SCALE_V) + 0.5f);
        if (dac < 0) dac = 0;
        if (dac > 4095) dac = 4095;
        dst[i] = (uint16_t)dac;

        if (s_stream) {
            if (++s_tel_decim >= TEL_DECIM) {
                s_tel_decim = 0u;
                telemetry_push((uint16_t)dac);
            }
        }
    }
}

/* ---- HAL callbacks (weak functions overridden here) --------------------- */
void HAL_DAC_ConvHalfCpltCallbackCh1(DAC_HandleTypeDef *hdac)
{
    (void)hdac;
    engine_fill(&s_dac_buf[0], DAC_HALF_SAMPLES);
}

void HAL_DAC_ConvCpltCallbackCh1(DAC_HandleTypeDef *hdac)
{
    (void)hdac;
    engine_fill(&s_dac_buf[DAC_HALF_SAMPLES], DAC_HALF_SAMPLES);
}

/* ---- public API --------------------------------------------------------- */
void EcgEngine_Init(void)
{
    memset(s_voices, 0, sizeof(s_voices));
    memset(s_dac_buf, 0, sizeof(s_dac_buf));
    for (uint32_t i = 0; i < DAC_BUF_SAMPLES; i++) {
        s_dac_buf[i] = ECG_DAC_MID;
    }
    s_amp_cur = 0.0f;
    s_hum_cur = 0.0f;
    s_hum_idx = 0u;
    update_range(ECG_RHYTHM_NORMAL);
    s_next_voice_in = 0.05f * (float)ECG_OUT_FS_HZ;
    s_pattern_idx = 0u;
    s_afib_idx = 0u;
    s_last_rhythm = ECG_RHYTHM_NORMAL;
    s_prev_run = 1u;
    s_tel_head = 0u;
    s_tel_tail = 0u;
    s_tel_decim = 0u;
}

void EcgEngine_Start(void)
{
    /* Prime both halves so the first DMA request already has valid data. */
    engine_fill(&s_dac_buf[0], DAC_HALF_SAMPLES);
    engine_fill(&s_dac_buf[DAC_HALF_SAMPLES], DAC_HALF_SAMPLES);

    if (HAL_DAC_Start_DMA(&hdac, DAC_CHANNEL_1, (uint32_t *)s_dac_buf,
                          DAC_BUF_SAMPLES, DAC_ALIGN_12B_R) != HAL_OK) {
        Error_Handler();
    }
    if (HAL_TIM_Base_Start(&htim6) != HAL_OK) {
        Error_Handler();
    }
}

void EcgEngine_SetAmplitude(float vpp)
{
    s_amp_vpp = clampf(vpp, ECG_AMP_MIN_VPP, ECG_AMP_MAX_VPP);
}

void EcgEngine_SetHum(float vpp)
{
    s_hum_vpp = clampf(vpp, ECG_HUM_MIN_VPP, ECG_HUM_MAX_VPP);
}

void EcgEngine_SetHeartRate(float bpm)
{
    s_hr_bpm = clampf(bpm, ECG_HR_MIN_BPM, ECG_HR_MAX_BPM);
}

void EcgEngine_SetRhythm(ecg_rhythm_t r)
{
    if ((unsigned)r < ECG_RHYTHM_COUNT) {
        s_rhythm = (uint8_t)r;
    }
}

void EcgEngine_SetRunning(uint8_t on)
{
    s_run = on ? 1u : 0u;
}

void EcgEngine_SetStreaming(uint8_t on)
{
    s_stream = on ? 1u : 0u;
}

float EcgEngine_GetAmplitude(void) { return s_amp_vpp; }
float EcgEngine_GetHum(void) { return s_hum_vpp; }
float EcgEngine_GetHeartRate(void) { return s_hr_bpm; }
ecg_rhythm_t EcgEngine_GetRhythm(void) { return (ecg_rhythm_t)s_rhythm; }
uint8_t EcgEngine_IsRunning(void) { return s_run; }
uint8_t EcgEngine_IsStreaming(void) { return s_stream; }

const char *EcgEngine_RhythmKey(ecg_rhythm_t r) { return rhythm_key(r); }

int EcgEngine_RhythmFromKey(const char *key)
{
    for (int i = 0; i < (int)ECG_RHYTHM_COUNT; i++) {
        if (ci_equal(key, s_rhythm_keys[i])) return i;
    }
    return -1;
}

uint8_t EcgEngine_PopTelemetry(uint16_t *value)
{
    uint16_t tail = s_tel_tail;
    if (tail == s_tel_head) return 0u;
    *value = s_tel_buf[tail];
    s_tel_tail = (uint16_t)((tail + 1u) & TEL_RING_MASK);
    return 1u;
}
