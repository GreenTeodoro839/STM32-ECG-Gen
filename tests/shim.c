/* Host-test shim for the ECG-Gen firmware modules.
 *
 * Built as a Windows DLL (see tests/engine/run_tests.py).  It compiles
 * ecg_engine.c as part of this translation unit so the tests can call the
 * internal engine_fill() directly and render into a caller-supplied buffer
 * instead of going through DMA interrupts.  The firmware sources themselves
 * contain no host-test switches. */
#include <stdint.h>
#include <string.h>

#include "../App/Src/ecg_engine.c"
#include "ecg_proto.h"
#include "usbd_cdc_if.h"
#include "usbd_def.h"

#define SHIM_EXPORT __declspec(dllexport)
#define CAP_SIZE (1u << 20)

DAC_HandleTypeDef hdac;
TIM_HandleTypeDef htim6;
USBD_HandleTypeDef hUsbDeviceFS;

static uint8_t  s_cap[CAP_SIZE];
static uint32_t s_cap_len;
static uint32_t s_tx_calls;

void Error_Handler(void)
{
    /* The firmware would hang here; tests should never reach it. */
}

uint8_t CDC_Transmit_FS(uint8_t *Buf, uint16_t Len)
{
    uint32_t room = CAP_SIZE - s_cap_len;
    uint32_t n = (Len < room) ? (uint32_t)Len : room;
    if (n > 0u) memcpy(&s_cap[s_cap_len], Buf, n);
    s_cap_len += n;
    s_tx_calls++;
    return (uint8_t)USBD_OK;
}

/* ---- engine access ------------------------------------------------------ */
SHIM_EXPORT void shim_fill(uint16_t *dst, uint32_t n)
{
    engine_fill(dst, n);
}

SHIM_EXPORT void shim_init(void) { EcgEngine_Init(); }
SHIM_EXPORT void shim_set_amp(float v) { EcgEngine_SetAmplitude(v); }
SHIM_EXPORT void shim_set_bias(float v) { EcgEngine_SetBias(v); }
SHIM_EXPORT void shim_set_hum(float v) { EcgEngine_SetHum(v); }
SHIM_EXPORT void shim_set_hr(float v) { EcgEngine_SetHeartRate(v); }
SHIM_EXPORT void shim_set_rhythm(int r) { EcgEngine_SetRhythm((ecg_rhythm_t)r); }
SHIM_EXPORT void shim_set_running(uint8_t on) { EcgEngine_SetRunning(on); }
SHIM_EXPORT void shim_set_streaming(uint8_t on) { EcgEngine_SetStreaming(on); }
SHIM_EXPORT void shim_set_ci(float ms) { EcgEngine_SetCouplingMs(ms); }
SHIM_EXPORT float shim_get_amp(void) { return EcgEngine_GetAmplitude(); }
SHIM_EXPORT float shim_get_bias(void) { return EcgEngine_GetBias(); }
SHIM_EXPORT float shim_get_hum(void) { return EcgEngine_GetHum(); }
SHIM_EXPORT float shim_get_hr(void) { return EcgEngine_GetHeartRate(); }
SHIM_EXPORT float shim_get_ci(void) { return EcgEngine_GetCouplingMs(); }
SHIM_EXPORT int shim_get_rhythm(void) { return (int)EcgEngine_GetRhythm(); }
SHIM_EXPORT uint8_t shim_is_running(void) { return EcgEngine_IsRunning(); }
SHIM_EXPORT uint8_t shim_is_streaming(void) { return EcgEngine_IsStreaming(); }
SHIM_EXPORT int shim_rhythm_from_key(const char *key)
{
    return EcgEngine_RhythmFromKey(key);
}
SHIM_EXPORT const char *shim_rhythm_key(int r)
{
    return EcgEngine_RhythmKey((ecg_rhythm_t)r);
}
SHIM_EXPORT uint8_t shim_pop_telemetry(uint16_t *v)
{
    return EcgEngine_PopTelemetry(v);
}
SHIM_EXPORT uint8_t shim_pop_display_sample(uint16_t *v)
{
    return EcgEngine_PopDisplaySample(v);
}

/* ---- ARB access --------------------------------------------------------- */
SHIM_EXPORT uint8_t shim_arb_begin(uint32_t count, float fs_hz)
{
    return EcgEngine_ArbBegin(count, fs_hz);
}
SHIM_EXPORT uint8_t shim_arb_append(const uint16_t *samples, uint32_t n)
{
    return EcgEngine_ArbAppend(samples, n);
}
SHIM_EXPORT uint8_t shim_arb_end(void) { return EcgEngine_ArbEnd(); }
SHIM_EXPORT void shim_arb_stop(void) { EcgEngine_ArbStop(); }
SHIM_EXPORT uint8_t shim_arb_active(void) { return EcgEngine_IsArbActive(); }
SHIM_EXPORT uint32_t shim_arb_len(void) { return EcgEngine_GetArbLen(); }
SHIM_EXPORT float shim_arb_fs(void) { return EcgEngine_GetArbFs(); }
SHIM_EXPORT uint32_t shim_arb_written(void) { return EcgEngine_GetArbWritten(); }
SHIM_EXPORT uint8_t shim_arb_loading(void) { return EcgEngine_IsArbLoading(); }
SHIM_EXPORT uint32_t shim_arb_target_len(void)
{
    return EcgEngine_GetArbTargetLen();
}

/* ---- protocol access ---------------------------------------------------- */
SHIM_EXPORT void shim_proto_init(void)
{
    memset(&hUsbDeviceFS, 0, sizeof(hUsbDeviceFS));
    hUsbDeviceFS.dev_state = USBD_STATE_CONFIGURED;
    hUsbDeviceFS.pClassData = (void *)&hUsbDeviceFS;
    s_cap_len = 0u;
    s_tx_calls = 0u;
    EcgProto_Init();
}

SHIM_EXPORT void shim_proto_rx(const uint8_t *data, uint32_t len)
{
    EcgProto_Rx(data, len);
}

/* Run EcgProto_Task() and complete each USB transfer immediately, until a
 * task pass produces no further transmission (echoes CDC completion). */
SHIM_EXPORT void shim_proto_pump(void)
{
    for (int i = 0; i < 4096; i++) {
        uint32_t before = s_tx_calls;
        EcgProto_Task();
        if (s_tx_calls == before) break;
        EcgProto_TxCplt();
    }
}

SHIM_EXPORT const uint8_t *shim_capture(void) { return s_cap; }
SHIM_EXPORT uint32_t shim_capture_len(void) { return s_cap_len; }
SHIM_EXPORT void shim_capture_reset(void) { s_cap_len = 0u; s_tx_calls = 0u; }
