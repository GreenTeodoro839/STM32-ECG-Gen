/**
 * ecg_proto.h - line-based control protocol and waveform telemetry over USB CDC.
 *
 * Commands (ASCII, one per line, CR/LF, case-insensitive command/key/rhythm):
 *   PING
 *   INFO
 *   GET
 *   LIST
 *   HELP
 *   SET AMP <0.1..3.3>        ECG amplitude in Vpp (DAC full scale 3.3 V)
 *   SET BIAS <0..3.3>         DC bias in volts: centre of the p-p swing,
 *                             default 1.65; clamped, not rail-limited
 *   SET HUM <0..3.3>          additive 50 Hz power-line interference, Vpp
 *   SET HR  <15..300>         heart rate, bpm
 *   SET CI  <150..1500>       PVC coupling interval in ms: a number parsed
 *                             like AMP/HR and clamped to 150..1500; the
 *                             engine also limits it to 80 % of the normal
 *                             R-R interval.  GET prints ci as integer ms.
 *   SET RHYTHM <key>          normal|bigeminy|trigeminy|couplet|vt|afib|
 *                             lbbb|rbbb
 *   SET RUN <0|1>             output on/off (off fades ECG and hum to the
 *                             bias level)
 *   SET STREAM <0|1>          waveform telemetry on/off
 *   ARB                       query arbitrary-waveform state:
 *                             "OK arb active=<0|1> len=<n> fs=<x.x>"
 *   ARB BEGIN <count> [fs]    start an upload (count 1..32000, fs 50..2000,
 *                             default 2000) ->
 *                             "OK arb begin len=<count> fs=<x.x>"
 *   ARB DATA <hex>            append 12-bit samples, 3 hex chars each
 *                             ("000".."FFF") ->
 *                             "OK arb rx=<written>/<total>"
 *   ARB END                   commit and start looped playback ->
 *                             "OK arb active=1 len=<n> fs=<x.x>"
 *   ARB STOP                  leave ARB, back to the built-in ECG ->
 *                             "OK arb active=0"
 *                             Errors: "ERR bad arb params", "ERR arb not
 *                             started", "ERR bad arb data", "ERR arb
 *                             incomplete".
 *
 * Test hooks for the on-board UI (not listed in HELP, which stays byte
 * compatible):
 *   KEY <1..16>               inject one keypad press (a complete tap of
 *                             keypad key n, the same event queue the CH455
 *                             hardware path feeds) -> "OK key=<n>";
 *                             anything else -> "ERR bad key".  Injected keys
 *                             never auto-repeat (a held key needs the
 *                             hardware press/release events).
 *   UI                        query the UI state:
 *                             "OK ui page=<main|help|arb> sel=<0..4>
 *                              editing=<0|1> run=<0|1> clip=<0|1>"
 *                             page    main page, help page or ARB page
 *                             sel     selected parameter row on the main page
 *                                     (0 RHYTHM, 1 HR, 2 AMP, 3 BIAS, 4 HUM)
 *                             editing 1 while a numeric draft is being entered
 *                             run     output state (EcgEngine_IsRunning)
 *                             clip    1 when |bias-1.65| + amp/2 + hum/2 > 1.65
 *
 * Replies:
 *   SET AMP/BIAS/HUM/HR/CI/RHYTHM/RUN/STREAM -> GET-style status line:
 *     OK run=<0|1> amp=<x.xx> hum=<x.xx> hr=<x.x> rhythm=<key> stream=<0|1>
 *        amp_unit=Vpp bias=<x.xx> ci=<integer ms> arb=<0|1>
 *   ERR bad number / ERR unknown ...   as before (non-numeric numeric-setting
 *     values are always "ERR bad number"; numeric values are clamped)
 *   INFO -> OK ECG-Gen 1.1 data=MIT-BIH fs=2000 telemetry=400 amp_unit=Vpp
 *           hum=50Hz rhythms=normal,...,rbbb proto=2
 *   LIST -> OK normal,bigeminy,trigeminy,couplet,vt,afib,lbbb,rbbb
 *
 * Telemetry batches are sent as "W,<v0>,<v1>,...\r\n" at ~400 values/s
 * (unchanged).  RX lines up to 191 characters are accepted.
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
