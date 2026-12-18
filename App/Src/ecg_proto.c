/**
 * ecg_proto.c - USB CDC command parser and telemetry pump.
 */
#include "ecg_proto.h"
#include "ecg_engine.h"
#include "ui.h"

#include "main.h"
#include "usbd_cdc_if.h"
#include "usbd_def.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern USBD_HandleTypeDef hUsbDeviceFS;

#define RX_RING_MASK  0x1FFu
#define RX_RING_SIZE  0x200u   /* holds a full over-long line plus CR/LF    */
#define OUT_RING_MASK 0x1FFu
#define OUT_RING_SIZE 0x200u
#define TX_CHUNK      320u     /* fits the longest reply line (HELP)         */
#define TEL_BATCH     24u
#define LINE_SIZE     192u     /* holds a full 16-slot SET SEQ (~130 chars)  */

static volatile uint8_t  s_rx[RX_RING_SIZE];
static volatile uint16_t s_rx_head;
static volatile uint16_t s_rx_tail;

static char     s_line[LINE_SIZE];
static uint16_t s_line_len;
static uint8_t  s_line_drop;   /* discarding the rest of an over-long line */

static char     s_out[OUT_RING_SIZE];
static uint16_t s_out_head;
static uint16_t s_out_tail;

static uint8_t  s_tx_busy;
static uint8_t  s_configured;

/* CDC_Transmit_FS() only stores a pointer and returns immediately, so the
 * buffer must stay valid until CDC_TransmitCplt_FS().  One transfer is in
 * flight at a time (s_tx_busy), making a single static buffer sufficient. */
static char     s_txbuf[TX_CHUNK];

/* ---------------------------------------------------------------- helpers */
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

static char *next_word(char **p)
{
    char *s = *p;
    while (*s == ' ' || *s == '\t') s++;
    if (*s == '\0') { *p = s; return NULL; }
    char *start = s;
    while (*s && *s != ' ' && *s != '\t') s++;
    if (*s) { *s = '\0'; s++; }
    *p = s;
    return start;
}

static uint16_t out_count(void)
{
    return (uint16_t)((s_out_head - s_out_tail) & OUT_RING_MASK);
}

static void out_str(const char *s)
{
    while (*s) {
        uint16_t next = (uint16_t)((s_out_head + 1u) & OUT_RING_MASK);
        if (next == s_out_tail) return;      /* queue full: drop */
        s_out[s_out_head] = *s++;
        s_out_head = next;
    }
}

static void err(const char *why)
{
    out_str("ERR ");
    out_str(why);
    out_str("\r\n");
}

static int parse_float(const char *s, float *out)
{
    char *end = NULL;
    float v = strtof(s, &end);
    if (end == s) return 0;
    while (*end == ' ' || *end == '\t') end++;
    if (*end != '\0') return 0;
    if (v != v || v > 1.0e9f || v < -1.0e9f) return 0;   /* reject NaN/Inf */
    *out = v;
    return 1;
}

/* Strict unsigned decimal integer of n digits (used by the custom sequence
 * slot intervals): no sign, no fraction.  Very large values saturate so the
 * caller can clamp them to 3000 ms. */
static int parse_uint_n(const char *s, size_t n, uint32_t *out)
{
    uint32_t v = 0u;
    if (n == 0u) return 0;
    for (size_t i = 0u; i < n; i++) {
        char c = s[i];
        if (c < '0' || c > '9') return 0;
        if (v < 1000000u) {
            v = v * 10u + (uint32_t)(c - '0');
            if (v > 1000000u) v = 1000000u;
        }
    }
    *out = v;
    return 1;
}

static uint8_t usb_ready(void)
{
    return (uint8_t)(hUsbDeviceFS.dev_state == USBD_STATE_CONFIGURED &&
                     hUsbDeviceFS.pClassData != NULL);
}

/* ------------------------------------------------------------- responses */
static void reply_get(void)
{
    char buf[192];
    int a100 = (int)(EcgEngine_GetAmplitude() * 100.0f + 0.5f);
    int b100 = (int)(EcgEngine_GetBias() * 100.0f + 0.5f);
    int u100 = (int)(EcgEngine_GetHum() * 100.0f + 0.5f);
    int h10  = (int)(EcgEngine_GetHeartRate() * 10.0f + 0.5f);
    int ci   = (int)(EcgEngine_GetCouplingMs() + 0.5f);
    (void)snprintf(buf, sizeof(buf),
                   "OK run=%u amp=%d.%02d hum=%d.%02d hr=%d.%d rhythm=%s "
                   "stream=%u amp_unit=Vpp bias=%d.%02d ci=%d seqlen=%u\r\n",
                   (unsigned)EcgEngine_IsRunning(),
                   a100 / 100, a100 % 100,
                   u100 / 100, u100 % 100,
                   h10 / 10, h10 % 10,
                   EcgEngine_RhythmKey(EcgEngine_GetRhythm()),
                   (unsigned)EcgEngine_IsStreaming(),
                   b100 / 100, b100 % 100,
                   ci,
                   (unsigned)EcgEngine_GetSeqLen());
    out_str(buf);
}

static char tpl_letter(ecg_tpl_id_t t)
{
    switch (t) {
    case ECG_TPL_PVC:  return 'V';
    case ECG_TPL_LBBB: return 'L';
    case ECG_TPL_RBBB: return 'R';
    case ECG_TPL_NORMAL:
    default:           return 'N';
    }
}

static void reply_seq(void)
{
    char buf[160];
    int pos = snprintf(buf, sizeof(buf), "OK seq=");
    uint8_t n = EcgEngine_GetSeqLen();
    for (uint8_t i = 0; i < n && pos > 0 && pos < (int)sizeof(buf); i++) {
        ecg_tpl_id_t tpl = ECG_TPL_NORMAL;
        float rr_ms = 0.0f;
        EcgEngine_GetSeqSlot(i, &tpl, &rr_ms);
        int ms = (int)(rr_ms + 0.5f);
        pos += snprintf(&buf[pos], sizeof(buf) - (size_t)pos, "%s%c,%d",
                        (i == 0u) ? "" : ",", tpl_letter(tpl), ms);
    }
    if (pos > 0 && pos < (int)sizeof(buf)) {
        (void)snprintf(&buf[pos], sizeof(buf) - (size_t)pos, "\r\n");
    } else {
        buf[sizeof(buf) - 3u] = '\r';
        buf[sizeof(buf) - 2u] = '\n';
        buf[sizeof(buf) - 1u] = '\0';
    }
    out_str(buf);
}

/* Test hook: "UI" -> state of the on-board interface. */
static void reply_ui(void)
{
    char buf[128];
    ecg_ui_state_t st;

    EcgUi_GetState(&st);
    (void)snprintf(buf, sizeof(buf),
                   "OK ui page=%s sel=%u run=%u clip=%u slot=%u field=%s seqlen=%u\r\n",
                   (st.page == ECG_UI_PAGE_SEQ) ? "seq" : "main",
                   (unsigned)st.sel,
                   (unsigned)EcgEngine_IsRunning(),
                   (unsigned)EcgUi_IsClipping(),
                   (unsigned)st.slot,
                   (st.field == ECG_UI_FIELD_MS) ? "ms" : "tpl",
                   (unsigned)EcgEngine_GetSeqLen());
    out_str(buf);
}

/* Test hook: "KEY <1..16>" -> inject one keypad tap. */
static void handle_key(char *arg)
{
    char *val = arg;
    uint32_t n = 0u;
    char buf[32];
    const char *p;

    while (*val == ' ' || *val == '\t') val++;
    for (p = val; *p != '\0'; p++) {
        if (*p == ' ' || *p == '\t') { err("bad key"); return; }
    }
    if (!parse_uint_n(val, strlen(val), &n) || n < 1u || n > 16u) {
        err("bad key");
        return;
    }
    /* A tap: press followed by release, so the injected key never sticks
     * and never auto-repeats. */
    EcgUi_InjectKey((uint8_t)n);
    EcgUi_InjectRelease((uint8_t)n);

    (void)snprintf(buf, sizeof(buf), "OK key=%u\r\n", (unsigned)n);
    out_str(buf);
}

static void reply_info(void)
{
    out_str("OK ECG-Gen 1.1 data=MIT-BIH fs=2000 telemetry=400 amp_unit=Vpp "
            "hum=50Hz rhythms=normal,bigeminy,trigeminy,couplet,vt,afib,"
            "lbbb,rbbb,custom proto=2\r\n");
}

static void reply_help(void)
{
    out_str("OK commands: PING INFO GET LIST HELP SEQ | "
            "SET AMP <0.1..3.3 Vpp> | SET BIAS <0..3.3 V> | "
            "SET HUM <0..3.3 Vpp> | SET HR <bpm> | "
            "SET CI <150..1500 ms> | SET RHYTHM <key> | "
            "SET SEQ <T>,<ms>[,...] | SET RUN <0|1> | SET STREAM <0|1>\r\n");
}

/* -------------------------------------------------------------- commands */
static int tpl_from_char(char c, uint8_t *out)
{
    switch (c) {
    case 'N': case 'n': *out = ECG_TPL_NORMAL; return 1;
    case 'V': case 'v': *out = ECG_TPL_PVC;    return 1;
    case 'L': case 'l': *out = ECG_TPL_LBBB;   return 1;
    case 'R': case 'r': *out = ECG_TPL_RBBB;   return 1;
    default: return 0;
    }
}

/* SET SEQ <T>,<ms>[,<T>,<ms>...] - parse the whole argument first; the
 * engine is only touched when the complete list is valid. */
static void handle_set_seq(char *arg)
{
    uint8_t tpls[ECG_SEQ_MAX];
    float   rrs[ECG_SEQ_MAX];
    uint8_t count = 0u;
    char *p = arg;

    while (*p == ' ' || *p == '\t') p++;
    size_t len = strlen(p);
    while (len > 0u && (p[len - 1u] == ' ' || p[len - 1u] == '\t')) {
        p[--len] = '\0';
    }

    for (;;) {
        uint8_t tpl;
        uint32_t ms;

        if (count >= (uint8_t)ECG_SEQ_MAX) { err("bad sequence"); return; }
        if (!tpl_from_char(*p, &tpl)) { err("bad sequence"); return; }
        p++;
        if (*p != ',') { err("bad sequence"); return; }
        p++;
        {
            const char *digits = p;
            while (*p >= '0' && *p <= '9') p++;
            if (p == digits) { err("bad sequence"); return; }
            if (*p != '\0' && *p != ',') { err("bad sequence"); return; }
            if (!parse_uint_n(digits, (size_t)(p - digits), &ms)) {
                err("bad sequence");
                return;
            }
        }
        if ((float)ms < ECG_SEQ_MIN_MS) ms = (uint32_t)ECG_SEQ_MIN_MS;
        if ((float)ms > ECG_SEQ_MAX_MS) ms = (uint32_t)ECG_SEQ_MAX_MS;

        tpls[count] = tpl;
        rrs[count] = (float)ms;
        count++;
        if (*p == '\0') break;
        p++;                                /* skip the separating comma */
        if (*p == '\0') { err("bad sequence"); return; }   /* trailing comma */
    }

    for (uint8_t i = 0; i < count; i++) {
        EcgEngine_SetSeqSlot(i, (ecg_tpl_id_t)tpls[i], rrs[i]);
    }
    EcgEngine_SetSeqLen(count);
    reply_seq();
}

static void handle_line(char *line)
{
    char *save = line;
    char *cmd = next_word(&save);
    if (cmd == NULL) return;

    if (ci_equal(cmd, "PING")) {
        out_str("OK PONG\r\n");
    } else if (ci_equal(cmd, "INFO")) {
        reply_info();
    } else if (ci_equal(cmd, "GET")) {
        reply_get();
    } else if (ci_equal(cmd, "LIST")) {
        out_str("OK normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb,"
                "custom\r\n");
    } else if (ci_equal(cmd, "HELP")) {
        reply_help();
    } else if (ci_equal(cmd, "SEQ")) {
        reply_seq();
    } else if (ci_equal(cmd, "KEY")) {
        handle_key(save);               /* test hook */
    } else if (ci_equal(cmd, "UI")) {
        reply_ui();                     /* test hook */
    } else if (ci_equal(cmd, "SET")) {
        char *key = next_word(&save);
        if (key == NULL) { err("usage: SET <key> <value>"); return; }
        if (ci_equal(key, "SEQ")) {
            /* The value is a comma-separated list, not a single word. */
            handle_set_seq(save);
            return;
        }
        char *val = next_word(&save);
        if (val == NULL) { err("usage: SET <key> <value>"); return; }

        if (ci_equal(key, "AMP")) {
            float v;
            if (!parse_float(val, &v)) { err("bad number"); return; }
            EcgEngine_SetAmplitude(v);
            reply_get();
        } else if (ci_equal(key, "BIAS")) {
            float v;
            if (!parse_float(val, &v)) { err("bad number"); return; }
            EcgEngine_SetBias(v);
            reply_get();
        } else if (ci_equal(key, "HUM")) {
            float v;
            if (!parse_float(val, &v)) { err("bad number"); return; }
            EcgEngine_SetHum(v);
            reply_get();
        } else if (ci_equal(key, "HR")) {
            float v;
            if (!parse_float(val, &v)) { err("bad number"); return; }
            EcgEngine_SetHeartRate(v);
            reply_get();
        } else if (ci_equal(key, "CI")) {
            /* Same numeric-setting rule as AMP/HR/HUM/BIAS: parse a float
             * and let the engine clamp to 150..1500 ms. */
            float v;
            if (!parse_float(val, &v)) { err("bad number"); return; }
            EcgEngine_SetCouplingMs(v);
            reply_get();
        } else if (ci_equal(key, "RHYTHM")) {
            int r = EcgEngine_RhythmFromKey(val);
            if (r < 0) { err("unknown rhythm"); return; }
            EcgEngine_SetRhythm((ecg_rhythm_t)r);
            reply_get();
        } else if (ci_equal(key, "RUN") || ci_equal(key, "STREAM")) {
            uint8_t on;
            if (ci_equal(val, "1") || ci_equal(val, "ON")) on = 1u;
            else if (ci_equal(val, "0") || ci_equal(val, "OFF")) on = 0u;
            else { err("expected 0/1"); return; }
            if (ci_equal(key, "RUN")) EcgEngine_SetRunning(on);
            else EcgEngine_SetStreaming(on);
            reply_get();
        } else {
            err("unknown setting");
        }
    } else {
        err("unknown command");
    }
}

static void process_rx(void)
{
    while (s_rx_tail != s_rx_head) {
        uint8_t c = s_rx[s_rx_tail];
        s_rx_tail = (uint16_t)((s_rx_tail + 1u) & RX_RING_MASK);

        if (c == '\r' || c == '\n') {
            s_line_drop = 0u;
            if (s_line_len > 0u) {
                s_line[s_line_len] = '\0';
                handle_line(s_line);
                s_line_len = 0u;
            }
        } else if (s_line_drop) {
            /* Discard the remainder of an over-long line up to CR/LF. */
        } else if (s_line_len < (uint16_t)(sizeof(s_line) - 1u)) {
            s_line[s_line_len++] = (char)c;
        } else {
            s_line_len = 0u;
            s_line_drop = 1u;
            err("line too long");
        }
    }
}

/* ------------------------------------------------------------------- API */
void EcgProto_Init(void)
{
    s_rx_head = 0u;
    s_rx_tail = 0u;
    s_line_len = 0u;
    s_line_drop = 0u;
    s_out_head = 0u;
    s_out_tail = 0u;
    s_tx_busy = 0u;
    s_configured = 0u;
}

void EcgProto_Rx(const uint8_t *data, uint32_t len)
{
    for (uint32_t i = 0; i < len; i++) {
        uint16_t next = (uint16_t)((s_rx_head + 1u) & RX_RING_MASK);
        if (next == s_rx_tail) return;      /* overflow: drop */
        s_rx[s_rx_head] = data[i];
        __DMB();
        s_rx_head = next;
    }
}

void EcgProto_TxCplt(void)
{
    s_tx_busy = 0u;
}

void EcgProto_Task(void)
{
    process_rx();

    uint8_t ready = usb_ready();
    if (ready && !s_configured) {
        /* Drop replies queued before the host opened the port. */
        s_out_tail = s_out_head;
        s_configured = 1u;
    } else if (!ready) {
        s_configured = 0u;
        s_tx_busy = 0u;      /* a transfer cannot complete while unplugged */
        return;
    }
    if (s_tx_busy) return;

    /* Reply queue has priority over telemetry. */
    uint16_t count = out_count();
    if (count > 0u) {
        char *buf = s_txbuf;
        uint16_t i = s_out_tail;
        uint16_t n = 0u;
        while (i != s_out_head && n < TX_CHUNK - 1u) {
            char c = s_out[i];
            buf[n++] = c;
            i = (uint16_t)((i + 1u) & OUT_RING_MASK);
            if (c == '\n') break;
        }
        if (n > 0u) {
            if (CDC_Transmit_FS((uint8_t *)buf, n) == USBD_OK) {
                s_tx_busy = 1u;
                s_out_tail = i;
            }
        }
        return;
    }

    if (!EcgEngine_IsStreaming()) return;

    char *buf = s_txbuf;
    uint16_t n = 0u;
    uint16_t v;
    uint16_t k = 0u;
    n = (uint16_t)snprintf(buf, TX_CHUNK, "W");
    while (k < TEL_BATCH && n < TX_CHUNK - 8u && EcgEngine_PopTelemetry(&v)) {
        n = (uint16_t)(n + snprintf(&buf[n], TX_CHUNK - n, ",%u", (unsigned)v));
        k++;
    }
    if (k == 0u) return;
    n = (uint16_t)(n + snprintf(&buf[n], TX_CHUNK - n, "\r\n"));
    if (CDC_Transmit_FS((uint8_t *)buf, n) == USBD_OK) {
        s_tx_busy = 1u;
    }
}
