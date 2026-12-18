/**
 * ecg_proto.h - line-based control protocol and waveform telemetry over USB CDC.
 *
 * Commands (ASCII, one per line, CR/LF):
 *   PING
 *   INFO
 *   GET
 *   LIST
 *   HELP
 *   SET AMP <0.1..3.3>        ECG amplitude in Vpp (DAC full scale 3.3 V)
 *   SET HUM <0..3.3>          additive 50 Hz power-line interference, Vpp
 *   SET HR  <30..200>         heart rate, bpm
 *   SET RHYTHM <key>          normal|bigeminy|trigeminy|couplet|vt|afib|lbbb|rbbb
 *   SET RUN <0|1>             output on/off
 *   SET STREAM <0|1>          waveform telemetry on/off
 *
 * Telemetry batches are sent as "W,<v0>,<v1>,...\r\n" at ~400 values/s.
 */
#ifndef ECG_PROTO_H
#define ECG_PROTO_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

void EcgProto_Init(void);

/* Called from CDC_Receive_FS (USB interrupt context). */
void EcgProto_Rx(const uint8_t *data, uint32_t len);

/* Called from CDC_TransmitCplt_FS (USB interrupt context). */
void EcgProto_TxCplt(void);

/* Parse commands and send queued replies/telemetry. Call from main loop. */
void EcgProto_Task(void);

#ifdef __cplusplus
}
#endif

#endif /* ECG_PROTO_H */
