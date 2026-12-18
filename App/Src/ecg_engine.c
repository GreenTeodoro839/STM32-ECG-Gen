/**
 * ecg_engine.c - real-data ECG synthesis engine, DAC + TIM6 + DMA.
 *
 * Timeline: a voice (one beat template) is started at every interval of the
 * active rhythm pattern.  Each template is played at its native 360 Hz
 * duration, independent of the chosen heart rate, so QRS morphology does not
 * stretch when the rate changes.  At high rates consecutive templates overlap
 * slightly and are summed, which mirrors the P/T-wave fusion of a real fast
 * rhythm.
 *
 * All waveform shapes are in ecg_templates.c and come from MIT-BIH.
 *
 * Scaling: every voice captures the template range (mid/span) of the rhythm
 * it was started under.  Voices are summed with their own gain, so a rhythm
 * switch never rescales a beat that is still sounding.  The DC offset of the
 * template range is blended between the active voices and smoothed, which
 * keeps the output continuous while beats of two rhythms overlap.
 *
 * All of this runs in the DMA half/full callbacks: no allocation, no trig,
 * bounded loops only.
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
#define VOICE_COUNT        12u      /* >=4 overlap at HR 300 + AFib and switch tails */
#define TEL_RING_SIZE      512u
#define TEL_RING_MASK      (TEL_RING_SIZE - 1u)
#define DISP_RING_SIZE     128u     /* LCD display tap: 320 ms at 400 Sa/s */
#define DISP_RING_MASK     (DISP_RING_SIZE - 1u)
#define VOICE_FADE_SAMPLES 64.0f    /* baseline blend fade in/out, 32 ms  */
#define BASE_BLEND_ALPHA   0.03f    /* one-pole smoothing of the baseline */
#define AMP_SLEW_ALPHA     0.002f   /* one-pole smoothing of amp/bias/hum */

typedef struct {
    uint8_t  active;
    uint8_t  tpl;
    uint16_t age;      /* output samples processed since the voice started */
    float    delay;    /* output samples until the first template sample    */
    float    phase;    /* template sample position (0 .. ECG_TPL_LEN)       */
    float    mid_q;    /* template range captured at voice start            */
    float    span_q;
    float    inv_span; /* 1 / span_q                                       */
    float    base;     /* -mid_q / span_q: baseline offset in span units   */
} voice_t;

/* Interval term for one beat of a built-in pattern: the distance from this
 * beat's voice start to the next voice start is
 *
 *     interval_ms = rr_mul * RR + ci_mul * ci
 *
 * where RR is the rhythm's normal R-R interval (with the sinus jitter where
 * the rhythm has it) and ci is the effective coupling interval.  rr_mul is
 * how many normal R-R intervals the beat spans; ci_mul is +1 on a premature
 * beat (a short coupling interval) and negative on the pause that gives the
 * borrowed time back.  The terms of every pattern cancel ci and add up to
 * pattern_len * RR, so the mean rate over a pattern equals the HR setting
 * for any coupling interval. */
typedef struct {
    int8_t rr_mul;
    int8_t ci_mul;
} iv_term_t;

typedef struct {
    const uint8_t   *seq;   /* template id of each beat in the pattern      */
    const iv_term_t *iv;    /* how each beat's interval is derived          */
    uint8_t          len;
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

/* Interval table, one entry per beat.  "N -> V = ci" means the interval
 * owned by the normal beat that is followed by a PVC is the coupling
 * interval; the PVC then owns the compensatory pause. */
static const iv_term_t iv_normal[]    = {
    { 1,  0 },                      /* N -> N : RR                         */
};
static const iv_term_t iv_bigeminy[]  = {
    { 0, +1 },                      /* N -> V : ci                         */
    { 2, -1 },                      /* V -> N : 2*RR - ci, compensatory pause */
};
static const iv_term_t iv_trigeminy[] = {
    { 1,  0 },                      /* N -> N : RR                         */
    { 0, +1 },                      /* N -> V : ci                         */
    { 2, -1 },                      /* V -> N : 2*RR - ci, compensatory pause */
};
static const iv_term_t iv_couplet[]   = {
    { 1,  0 },                      /* N -> N : RR                         */
    { 0, +1 },                      /* N -> V : ci                         */
    { 0, +1 },                      /* V -> V : ci                         */
    { 3, -2 },                      /* V -> N : 3*RR - 2*ci                */
};
static const iv_term_t iv_vt[]        = {
    { 1,  0 },                      /* V -> V : RR (no jitter)             */
};
static const iv_term_t iv_afib[]      = {
    { 1,  0 },                      /* N -> N : recorded irregular RR      */
};
static const iv_term_t iv_lbbb[]      = {
    { 1,  0 },
};
static const iv_term_t iv_rbbb[]      = {
    { 1,  0 },
};

static const rhythm_pattern_t s_patterns[ECG_RHYTHM_COUNT] = {
    [ECG_RHYTHM_NORMAL]    = { seq_normal,    iv_normal,    sizeof(seq_normal)    },
    [ECG_RHYTHM_BIGEMINY]  = { seq_bigeminy,  iv_bigeminy,  sizeof(seq_bigeminy)  },
    [ECG_RHYTHM_TRIGEMINY] = { seq_trigeminy, iv_trigeminy, sizeof(seq_trigeminy) },
    [ECG_RHYTHM_COUPLET]   = { seq_couplet,   iv_couplet,   sizeof(seq_couplet)   },
    [ECG_RHYTHM_VT]        = { seq_vt,        iv_vt,        sizeof(seq_vt)        },
    [ECG_RHYTHM_AFIB]      = { seq_afib,      iv_afib,      sizeof(seq_afib)      },
    [ECG_RHYTHM_LBBB]      = { seq_lbbb,      iv_lbbb,      sizeof(seq_lbbb)      },
    [ECG_RHYTHM_RBBB]      = { seq_rbbb,      iv_rbbb,      sizeof(seq_rbbb)      },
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
static volatile float   s_bias_v  = ECG_BIAS_DEFAULT_V;
static volatile float   s_hum_vpp = 0.0f;
static volatile float   s_hr_bpm  = 75.0f;
static volatile float   s_ci_ms   = ECG_CI_DEFAULT_MS;
static volatile uint8_t s_rhythm  = ECG_RHYTHM_NORMAL;
static volatile uint8_t s_run     = 1u;
static volatile uint8_t s_stream  = 1u;

static float   s_amp_cur;
static float   s_bias_cur;
static float   s_hum_cur;
static uint8_t s_hum_idx;
static float   s_next_voice_in;
static uint8_t s_pattern_idx;
static uint8_t s_afib_idx;
static uint8_t s_last_rhythm;
static uint8_t s_prev_run;
static float   s_cur_mid_q;      /* range of the current rhythm's templates */
static float   s_cur_span_q;
static float   s_cur_gain;       /* 1 / span_q                              */
static float   s_cur_base;       /* -mid_q / span_q                         */
static float   s_base_cur;       /* smoothed baseline offset, span units    */
static uint32_t s_lcg = 0x13579BDFu;

/* ---- arbitrary waveform (ARB) state ------------------------------------ */
/* 64 KB pure SRAM sample buffer; never written to flash. */
static uint16_t s_arb_buf[ECG_ARB_MAX_SAMPLES];

static volatile uint8_t  s_arb_active;
static volatile uint8_t  s_arb_loading;
static volatile uint32_t s_arb_target_len;
static volatile float    s_arb_target_fs;
static volatile uint32_t s_arb_wr;
static volatile uint32_t s_arb_len;
static volatile float    s_arb_fs;
static volatile float    s_arb_step;
static volatile float    s_arb_phase;
static volatile float    s_arb_gain;
static uint8_t s_arb_was_active;   /* previous fill ran ARB playback     */

static volatile uint16_t s_tel_buf[TEL_RING_SIZE];
static volatile uint16_t s_tel_head;
static volatile uint16_t s_tel_tail;
static uint16_t s_tel_decim;

/* Display tap: fed unconditionally at the telemetry decimation rate. */
static volatile uint16_t s_disp_buf[DISP_RING_SIZE];
static volatile uint16_t s_disp_head;
static volatile uint16_t s_disp_tail;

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

/* ---- ranges ------------------------------------------------------------- */
/* Peak-to-peak range of the templates a rhythm can play: the union of the
 * pattern's templates.  The p-p range is centred on the bias. */
static void rhythm_range(uint8_t rhythm, float *mid_q, float *span_q)
{
    int16_t mn = 32767;
    int16_t mx = -32768;

    if ((unsigned)rhythm >= ECG_RHYTHM_COUNT) rhythm = ECG_RHYTHM_NORMAL;
    const rhythm_pattern_t *pat = &s_patterns[rhythm];
    for (uint8_t i = 0; i < pat->len; i++) {
        const ecg_tpl_t *t = &ecg_templates[pat->seq[i]];
        if (t->min_q < mn) mn = t->min_q;
        if (t->max_q > mx) mx = t->max_q;
    }
    if (mn > mx) { mn = 0; mx = 0; }
    *mid_q = 0.5f * ((float)mn + (float)mx);
    *span_q = (float)((int32_t)mx - (int32_t)mn);
    if (*span_q < 1.0f) *span_q = 1.0f;
}

/* Cache the range of the rhythm new voices will belong to. */
static void select_current_range(uint8_t rhythm)
{
    rhythm_range(rhythm, &s_cur_mid_q, &s_cur_span_q);
    s_cur_gain = 1.0f / s_cur_span_q;
    s_cur_base = -s_cur_mid_q * s_cur_gain;
}

/* True when two rhythms normalise their templates identically (same mid and
 * span), e.g. normal/afib, or vt and the PVC-based patterns whose union
 * range is the PVC template's own range.  Voices of such rhythms can sound
 * together exactly as beats of one rhythm always have. */
static uint8_t scaling_equal(uint8_t a, uint8_t b)
{
    if (a == b) return 1u;
    float mid_a, span_a, mid_b, span_b;
    rhythm_range(a, &mid_a, &span_a);
    rhythm_range(b, &mid_b, &span_b);
    return (uint8_t)(mid_a == mid_b && span_a == span_b);
}

static uint8_t voices_active(void)
{
    for (uint32_t i = 0; i < VOICE_COUNT; i++) {
        if (s_voices[i].active) return 1u;
    }
    return 0u;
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
    s_voices[slot].age = 0u;
    s_voices[slot].delay = 0.0f;
    s_voices[slot].phase = 0.0f;
    /* Capture the scaling of the rhythm this beat belongs to. */
    s_voices[slot].mid_q = s_cur_mid_q;
    s_voices[slot].span_q = s_cur_span_q;
    s_voices[slot].inv_span = s_cur_gain;
    s_voices[slot].base = s_cur_base;
}

/* Normal R-R interval of a rhythm for one beat, in ms, as before:
 *   AFIB  - recorded irregular sequence scaled to the HR knob
 *   VT    - nominal 60000/HR, no jitter
 *   other - 60000/HR with +/-1.5 % sinus variation
 * The 150 ms floor keeps every drawn base interval positive while leaving
 * 300 bpm (200 ms) untouched; only extreme AFib short intervals hit it. */
static float draw_base_rr_ms(uint8_t rhythm)
{
    float rr_ms;

    if (rhythm == ECG_RHYTHM_AFIB) {
        uint16_t base = ecg_afib_rr_ms[s_afib_idx % ECG_AFIB_RR_COUNT];
        s_afib_idx = (uint8_t)((s_afib_idx + 1u) % ECG_AFIB_RR_COUNT);
        /* Scale the recorded R-R sequence so its mean matches the HR knob. */
        rr_ms = (float)base * (60000.0f / s_hr_bpm) / (float)ecg_afib_rr_mean_ms;
    } else {
        rr_ms = 60000.0f / s_hr_bpm;
        if (rhythm != ECG_RHYTHM_VT) {
            rr_ms *= 1.0f + 0.015f * rand_pm1();   /* slight sinus variation */
        }
    }
    if (rr_ms < 150.0f) rr_ms = 150.0f;
    return rr_ms;
}

/* Effective coupling interval in ms: the CI setting clamped to 150 ms and
 * to 80 % of the normal R-R interval.  It is derived from the nominal
 * 60000/HR (not from the jittered draw) and carries no jitter of its own. */
static float effective_ci_ms(void)
{
    float rr_nom = 60000.0f / s_hr_bpm;
    float ci = s_ci_ms;              /* already 150..1500 from the setter */
    float hi = 0.8f * rr_nom;
    if (ci > hi) ci = hi;
    if (ci < ECG_CI_MIN_MS) ci = ECG_CI_MIN_MS;
    return ci;
}

/* Interval owned by beat idx of a built-in pattern, from its table entry. */
static float pattern_interval_ms(const rhythm_pattern_t *pat, uint8_t idx,
                                 uint8_t rhythm)
{
    const iv_term_t *iv = &pat->iv[idx];
    float ms = 0.0f;

    if (iv->rr_mul != 0) {
        ms += (float)iv->rr_mul * draw_base_rr_ms(rhythm);
    }
    if (iv->ci_mul != 0) {
        ms += (float)iv->ci_mul * effective_ci_ms();
    }
    return ms;
}

/* Weight of a voice in the baseline-offset blend.  It ramps in over the
 * first and out over the last VOICE_FADE_SAMPLES samples of the 0.8 s
 * template, so a voice of another rhythm entering or leaving never steps
 * the DC offset.  When all active voices share one range (the steady state
 * of every rhythm) the weighted average is that range's base regardless of
 * the weights. */
static float voice_weight(const voice_t *vo)
{
    float w_in  = ((float)vo->age + 1.0f) / VOICE_FADE_SAMPLES;
    float left  = ((float)ECG_TPL_LEN - vo->phase) /
                  (TPL_STEP * VOICE_FADE_SAMPLES);
    float w = (w_in < left) ? w_in : left;
    if (w > 1.0f) w = 1.0f;
    if (w < 0.0f) w = 0.0f;
    return w;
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

/* LCD tap push: same single-producer/single-consumer scheme, drop-newest
 * when full (the head only advances when there is room). */
static void display_push(uint16_t v)
{
    uint16_t next = (uint16_t)((s_disp_head + 1u) & DISP_RING_MASK);
    if (next != s_disp_tail) {
        s_disp_buf[s_disp_head] = v;
        __DMB();
        s_disp_head = next;
    }
}

static void engine_fill(uint16_t *dst, uint32_t n)
{
    uint8_t run = s_run;

    /* ---- ARB playback: pure passthrough, only RUN is honoured ---------- */
    if (s_arb_active) {
        uint32_t len = s_arb_len;
        float step = s_arb_step;
        float phase = s_arb_phase;
        float gain = s_arb_gain;

        if (len == 0u) {
            /* Defensive: an active ARB always has at least one sample. */
            s_arb_active = 0u;
            s_arb_was_active = 0u;
        } else {
            for (uint32_t i = 0; i < n; i++) {
                float raw;
                int32_t dac;

                if (len == 1u) {
                    raw = (float)s_arb_buf[0];
                } else {
                    uint32_t idx = (uint32_t)phase;
                    uint32_t next = (idx + 1u < len) ? (idx + 1u) : 0u;
                    float frac = phase - (float)idx;
                    float a = (float)s_arb_buf[idx];
                    float b = (float)s_arb_buf[next];
                    raw = a + (b - a) * frac;
                    phase += step;
                    if (phase >= (float)len) phase -= (float)len;
                }

                /* Only RUN affects the output: fade to ECG_DAC_MID (1.65 V
                 * at full scale) when paused, otherwise pass raw through. */
                gain += ((run ? 1.0f : 0.0f) - gain) * AMP_SLEW_ALPHA;
                if (run && gain > 0.9999f) {
                    dac = (int32_t)(raw + 0.5f);
                } else {
                    dac = (int32_t)((float)ECG_DAC_MID +
                                    (raw - (float)ECG_DAC_MID) * gain + 0.5f);
                }
                if (dac < 0) dac = 0;
                if (dac > 4095) dac = 4095;
                dst[i] = (uint16_t)dac;

                /* Keep the 400 Sa/s telemetry and LCD display taps alive so
                 * the host and on-board display see the real ARB output. */
                if (++s_tel_decim >= TEL_DECIM) {
                    s_tel_decim = 0u;
                    if (s_stream) telemetry_push((uint16_t)dac);
                    display_push((uint16_t)dac);
                }
            }
            s_arb_phase = phase;
            s_arb_gain = gain;
            s_arb_was_active = 1u;
            return;
        }
    }

    uint8_t rhythm = s_last_rhythm;  /* applied rhythm (owns sounding voices) */
    uint8_t req_rhythm = s_rhythm;   /* requests are sampled once per fill */
    uint8_t pending = 0u;            /* waiting for old voices to ring out */
    uint8_t active = voices_active();
    uint8_t restarting = (uint8_t)(run && !s_prev_run);
    float amp_target = run ? s_amp_vpp : 0.0f;
    float hum_target = run ? s_hum_vpp : 0.0f;
    float bias_target = s_bias_v;    /* bias is kept while paused */

    if (s_arb_was_active) {
        /* Returning from ARB to the built-in engine: drop any stale voices
         * and restart cleanly on the first sample with settled settings. */
        s_arb_was_active = 0u;
        memset(s_voices, 0, sizeof(s_voices));
        s_last_rhythm = req_rhythm;
        select_current_range(s_last_rhythm);
        s_pattern_idx = 0u;
        s_afib_idx = 0u;
        s_next_voice_in = 0.0f;
        s_base_cur = s_cur_base;
        s_amp_cur = amp_target;
        s_bias_cur = bias_target;
        s_hum_cur = hum_target;
        s_prev_run = run;
        active = 0u;
        restarting = 0u;
    }

    if (restarting) {
        /* Clean restart: drop tails from before the pause. */
        memset(s_voices, 0, sizeof(s_voices));
        s_next_voice_in = 0.05f * (float)ECG_OUT_FS_HZ;
        s_pattern_idx = 0u;
        s_afib_idx = 0u;
        active = 0u;
    }
    s_prev_run = run;

    /* Rhythm switch.  Same-scaling rhythms may mix freely and switch at
     * once; a rhythm with a different range starts only after the sounding
     * voices have rung out.  scaling_equal() is hoisted here: it is
     * evaluated once per fill, never per sample while pending. */
    if (req_rhythm != rhythm && !pending) {
        uint8_t same = scaling_equal(rhythm, req_rhythm);
        if (!active || same) {
            rhythm = req_rhythm;
            s_last_rhythm = rhythm;
            s_pattern_idx = 0u;
            select_current_range(rhythm);
            if (!same) s_next_voice_in = 0.0f;  /* start new rhythm now */
        } else {
            pending = 1u;       /* stop old pattern, let tails finish */
            s_pattern_idx = 0u;
        }
    }
    if (restarting) s_base_cur = s_cur_base;

    for (uint32_t i = 0; i < n; i++) {
        if (pending) {
            /* A deferred switch only waits for the old voices to end.
             * The scaling comparison was hoisted to fill entry; this path
             * just polls the voice flags so the new pattern can start on
             * the very sample the last old voice finishes. */
            if (!voices_active()) {
                uint8_t r2 = s_rhythm;
                if (r2 != rhythm) {
                    rhythm = r2;
                    s_last_rhythm = rhythm;
                    select_current_range(rhythm);
                }
                s_pattern_idx = 0u;
                s_next_voice_in = 0.0f;     /* restart at once */
                pending = 0u;
            }
        }
        if (run && !pending) {
            if (s_next_voice_in <= 0.0f) {
                const rhythm_pattern_t *pat = &s_patterns[rhythm];
                if (s_pattern_idx >= pat->len) s_pattern_idx = 0u;
                uint8_t tpl = pat->seq[s_pattern_idx];
                float interval_ms = pattern_interval_ms(pat, s_pattern_idx,
                                                        rhythm);
                s_pattern_idx =
                    (uint8_t)((s_pattern_idx + 1u) % pat->len);
                voice_start(tpl);
                s_next_voice_in += interval_ms * (float)ECG_OUT_FS_HZ / 1000.0f;
            }
            s_next_voice_in -= 1.0f;
        }

        float sum = 0.0f;        /* template sum, each voice in span units */
        float base_num = 0.0f;   /* weighted baseline offsets             */
        float base_den = 0.0f;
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
            float val = a + (b - a) * frac;

            /* Scale with this voice's own captured template range. */
            sum += val * vo->inv_span;
            float w = voice_weight(vo);
            base_num += w * vo->base;
            base_den += w;

            vo->age++;
            vo->phase += TPL_STEP;
            if (vo->phase >= (float)ECG_TPL_LEN) vo->active = 0u;
        }

        /* DC offset of the p-p centring: follows the active voices, or the
         * current rhythm while silent, and is smoothed for continuity. */
        float base_target = (base_den > 0.0f) ? (base_num / base_den)
                                              : s_cur_base;
        s_base_cur += (base_target - s_base_cur) * BASE_BLEND_ALPHA;

        /* Smooth amplitude/bias/hum changes to avoid a click on edits. */
        s_amp_cur  += (amp_target  - s_amp_cur)  * AMP_SLEW_ALPHA;
        s_bias_cur += (bias_target - s_bias_cur) * AMP_SLEW_ALPHA;
        s_hum_cur  += (hum_target  - s_hum_cur)  * AMP_SLEW_ALPHA;

        /* Additive 50 Hz power-line interference, free-running. */
        float hum_n = (float)s_hum_sin40[s_hum_idx] * (1.0f / 32768.0f);
        if (++s_hum_idx >= 40u) s_hum_idx = 0u;

        /* peak-to-peak centre = bias; at amp = 0 this collapses to the
         * bias level, so pausing fades the output to bias, not to 0 V. */
        float ecg_v = s_bias_cur + (sum + s_base_cur) * s_amp_cur;
        float hum_v = hum_n * (s_hum_cur * 0.5f);
        /* Single-ended 0..3.3 V output; clipping only with hum/overlap or a
         * bias the user placed too close to a rail.  Hard clamp is the only
         * limit. */
        float volts = ecg_v + hum_v;
        int32_t dac = (int32_t)(volts * (4095.0f / ECG_DAC_FULL_SCALE_V) + 0.5f);
        if (dac < 0) dac = 0;
        if (dac > 4095) dac = 4095;
        dst[i] = (uint16_t)dac;

        /* The 400 Sa/s decimation runs always: the USB telemetry ring is
         * fed only while streaming, the LCD tap unconditionally. */
        if (++s_tel_decim >= TEL_DECIM) {
            s_tel_decim = 0u;
            if (s_stream) telemetry_push((uint16_t)dac);
            display_push((uint16_t)dac);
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
    /* Settings back to power-on defaults. */
    s_amp_vpp = ECG_AMP_DEFAULT_VPP;
    s_bias_v = ECG_BIAS_DEFAULT_V;
    s_hum_vpp = 0.0f;
    s_hr_bpm = ECG_HR_DEFAULT_BPM;
    s_ci_ms = ECG_CI_DEFAULT_MS;
    s_rhythm = ECG_RHYTHM_NORMAL;
    s_run = 1u;
    s_stream = 1u;
    s_lcg = 0x13579BDFu;
    s_amp_cur = 0.0f;
    s_bias_cur = ECG_BIAS_DEFAULT_V;
    s_hum_cur = 0.0f;
    s_hum_idx = 0u;
    select_current_range(ECG_RHYTHM_NORMAL);
    s_base_cur = s_cur_base;
    s_next_voice_in = 0.05f * (float)ECG_OUT_FS_HZ;
    s_pattern_idx = 0u;
    s_afib_idx = 0u;
    s_last_rhythm = ECG_RHYTHM_NORMAL;
    s_prev_run = 1u;
    s_tel_head = 0u;
    s_tel_tail = 0u;
    s_tel_decim = 0u;
    s_disp_head = 0u;
    s_disp_tail = 0u;
    /* ARB off and empty (the 64 KB sample buffer itself is left as is). */
    s_arb_active = 0u;
    s_arb_loading = 0u;
    s_arb_target_len = 0u;
    s_arb_target_fs = 0.0f;
    s_arb_wr = 0u;
    s_arb_len = 0u;
    s_arb_fs = 0.0f;
    s_arb_step = 0.0f;
    s_arb_phase = 0.0f;
    s_arb_gain = 0.0f;
    s_arb_was_active = 0u;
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

void EcgEngine_SetBias(float v)
{
    s_bias_v = clampf(v, ECG_BIAS_MIN_V, ECG_BIAS_MAX_V);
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
    if ((unsigned)r < (unsigned)ECG_RHYTHM_COUNT) {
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

void EcgEngine_SetCouplingMs(float ms)
{
    s_ci_ms = clampf(ms, ECG_CI_MIN_MS, ECG_CI_MAX_MS);
}

float EcgEngine_GetAmplitude(void) { return s_amp_vpp; }
float EcgEngine_GetBias(void) { return s_bias_v; }
float EcgEngine_GetHum(void) { return s_hum_vpp; }
float EcgEngine_GetHeartRate(void) { return s_hr_bpm; }
float EcgEngine_GetCouplingMs(void) { return s_ci_ms; }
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

uint8_t EcgEngine_PopDisplaySample(uint16_t *value)
{
    uint16_t tail = s_disp_tail;
    if (tail == s_disp_head) return 0u;
    *value = s_disp_buf[tail];
    s_disp_tail = (uint16_t)((tail + 1u) & DISP_RING_MASK);
    return 1u;
}

/* ---- arbitrary waveform (ARB) ------------------------------------------ */
uint8_t EcgEngine_ArbBegin(uint32_t count, float fs_hz)
{
    /* Validate first: invalid requests must not disturb the current state
     * (including a waveform that is playing). */
    if (count < 1u || count > ECG_ARB_MAX_SAMPLES) return 0u;
    if (!(fs_hz >= ECG_ARB_MIN_FS_HZ && fs_hz <= ECG_ARB_MAX_FS_HZ)) return 0u;

    /* If an ARB waveform is playing, leave playback safely first. */
    s_arb_active = 0u;
    __DMB();
    s_arb_len = 0u;
    s_arb_fs = 0.0f;
    s_arb_step = 0.0f;
    s_arb_phase = 0.0f;
    s_arb_gain = 0.0f;
    s_arb_wr = 0u;
    s_arb_target_len = count;
    s_arb_target_fs = fs_hz;
    __DMB();
    s_arb_loading = 1u;
    return 1u;
}

uint8_t EcgEngine_ArbAppend(const uint16_t *samples, uint32_t n)
{
    if (!s_arb_loading) return 0u;
    if (samples == NULL && n > 0u) return 0u;
    if (s_arb_wr > s_arb_target_len) return 0u;
    if (n > s_arb_target_len - s_arb_wr) return 0u;

    uint32_t wr = s_arb_wr;
    for (uint32_t i = 0; i < n; i++) {
        uint16_t v = samples[i];
        if (v > 4095u) v = 4095u;
        s_arb_buf[wr + i] = v;
    }
    __DMB();
    s_arb_wr = wr + n;
    return 1u;
}

uint8_t EcgEngine_ArbEnd(void)
{
    if (!s_arb_loading) return 0u;
    if (s_arb_wr < 1u || s_arb_wr != s_arb_target_len) return 0u;

    s_arb_len = s_arb_wr;
    s_arb_fs = s_arb_target_fs;
    s_arb_step = s_arb_fs / (float)ECG_OUT_FS_HZ;
    s_arb_phase = 0.0f;
    s_arb_gain = s_run ? 1.0f : 0.0f;
    __DMB();
    s_arb_loading = 0u;
    s_arb_active = 1u;
    return 1u;
}

void EcgEngine_ArbStop(void)
{
    s_arb_active = 0u;
    __DMB();
    s_arb_loading = 0u;
    s_arb_target_len = 0u;
    s_arb_target_fs = 0.0f;
    s_arb_wr = 0u;
    s_arb_len = 0u;
    s_arb_fs = 0.0f;
    s_arb_step = 0.0f;
    s_arb_phase = 0.0f;
    s_arb_gain = 0.0f;
}

uint8_t EcgEngine_IsArbActive(void) { return s_arb_active; }
uint32_t EcgEngine_GetArbLen(void) { return s_arb_len; }
float EcgEngine_GetArbFs(void) { return s_arb_fs; }
uint32_t EcgEngine_GetArbWritten(void) { return s_arb_wr; }
uint8_t EcgEngine_IsArbLoading(void) { return s_arb_loading; }
uint32_t EcgEngine_GetArbTargetLen(void) { return s_arb_target_len; }
