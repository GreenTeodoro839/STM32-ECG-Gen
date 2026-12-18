#!/usr/bin/env python3
"""Flash ECG-Gen with Keil and reset the target over CMSIS-DAP, then wait for
the firmware's USB CDC port to come back and answer PING.

Usage (from the repository root):

    python tools/board/flash_reset.py [--reset-only] [--timeout 15] [-v]

What it does
------------
1. (default) Runs ``UV4.exe -f MDK-ARM\\ECG-Gen.uvprojx -j0`` and waits for
   it to exit (same as PowerShell Start-Process -Wait).  ``--reset-only``
   skips this step and only performs the debugger reset below.
2. The known quirk of this setup is that after ``UV4 -f`` reports
   ``Programming Done. Verify OK.`` the STM32F429 is left parked inside the
   flash loader, so the new firmware does not run.  This script therefore
   resets the target itself over the attached CMSIS-DAP adapter
   (USB HID VID 0xC251 / PID 0xF001, hidapi):
     - DAP_Connect in SWD mode
     - DAP_TransferConfigure, DAP_SWJ_Clock (1 MHz), DAP_SWD_Configure
     - SWJ line reset (56 clocks high), JTAG-to-SWD select 0xE79E,
       line reset again, idle clocks low
     - read DP IDCODE to confirm the SWD link
     - power up debug/system domains: DP CTRL/STAT |= CSYSPWRUPREQ |
       CDBGPWRUPREQ, wait for both ACKs; clear sticky errors
     - select AP 0, program its CSW for 32-bit single-increment memory
       accesses, write TAR = 0xE000ED0C (SCB->AIRCR) and DRW = 0x05FA0004
       (VECTKEY + SYSRESETREQ)
   Only DAP_Transfer (0x05), DAP_TransferConfigure (0x04), DAP_WriteABORT
   (0x08), DAP_SWJ_Clock (0x11), DAP_SWJ_Sequence (0x12), DAP_SWD_Configure
   (0x13), DAP_Info (0x00) and DAP_Disconnect (0x03) are sent.  (Do not send
   DAP_Delay 0x09 to this clone: with a zero argument its firmware can stop
   answering HID requests.)
3. Polls for the firmware's USB CDC device (VID 0x0483 / PID 0x5740, shown
   by Windows as a localized "USB serial device"; the adapter also exposes
   a CDC port with VID 0xC251 which is ignored) for up to --timeout seconds
   (default 15), opens it at 115200 8N1,
   sends ``PING`` and waits for ``OK PONG``.  Telemetry lines ("W,...") that
   the firmware may already be streaming are skipped.

Exit code 0 when the port answered PING, 1 otherwise.  Uses only pyserial
and hidapi (python-hid), both already required by the project tooling.
"""
from __future__ import annotations

import argparse
import pathlib
import subprocess
import sys
import time

import hid
import serial
from serial.tools import list_ports

ROOT = pathlib.Path(__file__).resolve().parents[2]
UV4 = r"C:\Keil_v5\UV4\UV4.exe"
PROJECT = ROOT / "MDK-ARM" / "ECG-Gen.uvprojx"

DAP_VID = 0xC251
DAP_PID = 0xF001
FW_VID = 0x0483
FW_PID = 0x5740

# CMSIS-DAP v1 command IDs
CMD_INFO = 0x00
CMD_CONNECT = 0x02
CMD_DISCONNECT = 0x03
CMD_TRANSFER_CONFIGURE = 0x04
CMD_TRANSFER = 0x05
CMD_WRITE_ABORT = 0x08
CMD_SWJ_CLOCK = 0x11
CMD_SWJ_SEQUENCE = 0x12
CMD_SWD_CONFIGURE = 0x13

DAP_OK = 0x00
XFER_OK = 0x01

# Core debug registers
DP_IDCODE = 0x00
DP_ABORT = 0x00
DP_CTRL_STAT = 0x04
DP_SELECT = 0x08
AP_CSW = 0x00
AP_TAR = 0x04
AP_DRW = 0x0C

ADDR_AIRCR = 0xE000ED0C
AIRCR_SYSRESETREQ = 0x05FA0004


class DapError(RuntimeError):
    pass


class CmsisDap:
    """Minimal CMSIS-DAP v1 (HID, 64-byte reports) driver."""

    def __init__(self) -> None:
        paths = [d["path"] for d in hid.enumerate()
                 if d.get("vendor_id") == DAP_VID and d.get("product_id") == DAP_PID]
        if not paths:
            raise DapError("CMSIS-DAP adapter (VID C251 / PID F001) not found")
        self.dev = hid.device()
        self.dev.open_path(paths[0])
        self.dev.set_nonblocking(0)
        self.packet_size = 64
        self.verbose = False

    def close(self) -> None:
        try:
            self.dev.close()
        except Exception:
            pass

    def command(self, payload, timeout_ms: int = 1000):
        """Send one command, return the response payload (command echo first)."""
        data = [0x00] + list(payload)             # report ID 0 for HIDAPI
        if len(data) < self.packet_size + 1:
            data += [0] * (self.packet_size + 1 - len(data))
        self.dev.write(data)
        resp = self.dev.read(self.packet_size, timeout_ms=timeout_ms)
        if not resp:
            raise DapError(f"no response to CMSIS-DAP command 0x{payload[0]:02X} "
                           "(adapter busy or unresponsive)")
        resp = list(resp)
        if resp[0] != payload[0]:
            raise DapError(f"unexpected response 0x{resp[0]:02X} to command "
                           f"0x{payload[0]:02X}")
        if self.verbose:
            print(f"    DAP cmd 0x{payload[0]:02X} -> {resp[:12]}")
        # Small settle gap: this clone answers HID reports immediately and
        # needs a moment between SWJ mode changes / sequences and the next
        # SWD transfer.
        time.sleep(0.05)
        return resp

    # ---- general ----
    def info_fw(self) -> str:
        r = self.command([CMD_INFO, 0x04])
        length = r[1] if len(r) > 1 else 0
        raw = bytes(r[2:2 + max(0, min(length, 32))])
        return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace")

    def connect_swd(self) -> None:
        r = self.command([CMD_CONNECT, 0x01])     # 1 = SWD
        if len(r) < 2 or r[1] == 0:
            raise DapError("DAP_Connect(SWD) failed")
        # Some firmware returns the port/mode value, others 1; both non-zero.
        if self.verbose:
            print(f"    connected, DAP_Connect returned {r[1]}")

    def disconnect(self) -> None:
        try:
            self.command([CMD_DISCONNECT])
        except Exception:
            pass

    def transfer_configure(self, idle: int = 0, wait_retry: int = 0x0080,
                           match_retry: int = 0) -> None:
        r = self.command([CMD_TRANSFER_CONFIGURE, idle,
                          wait_retry & 0xFF, (wait_retry >> 8) & 0xFF,
                          match_retry & 0xFF, (match_retry >> 8) & 0xFF])
        if r[1] != DAP_OK:
            raise DapError("DAP_TransferConfigure failed")

    def swj_clock(self, hz: int) -> None:
        r = self.command([CMD_SWJ_CLOCK, hz & 0xFF, (hz >> 8) & 0xFF,
                          (hz >> 16) & 0xFF, (hz >> 24) & 0xFF])
        if len(r) < 2 or r[1] != DAP_OK:
            raise DapError("DAP_SWJ_Clock failed")

    def swj_sequence(self, data) -> None:
        """Clock out raw bits, LSB first per byte (DAP_SWJ_Sequence 0x12)."""
        data = list(data)
        r = self.command([CMD_SWJ_SEQUENCE, (len(data) * 8) & 0xFF] + data)
        if len(r) < 2 or r[1] != DAP_OK:
            raise DapError("DAP_SWJ_Sequence failed")

    def swd_configure(self, conf: int = 0) -> None:
        r = self.command([CMD_SWD_CONFIGURE, conf])
        if len(r) < 2 or r[1] != DAP_OK:
            raise DapError("DAP_SWD_Configure failed")

    def write_abort(self, value: int) -> None:
        r = self.command([CMD_WRITE_ABORT, 0x00,
                          value & 0xFF, (value >> 8) & 0xFF,
                          (value >> 16) & 0xFF, (value >> 24) & 0xFF])
        if len(r) < 2 or r[1] != DAP_OK:
            raise DapError("DAP_WriteABORT failed")

    # ---- SWD transfers ----
    @staticmethod
    def _req(addr: int, ap: bool, read: bool) -> int:
        return ((addr & 0x0C) | (0x01 if ap else 0) | (0x02 if read else 0))

    def _transfer(self, request: int, data=None):
        payload = [CMD_TRANSFER, 0x00, 0x01, request]
        if data is not None:
            payload += [data & 0xFF, (data >> 8) & 0xFF,
                        (data >> 16) & 0xFF, (data >> 24) & 0xFF]
        r = self.command(payload)
        # Response: [cmd][transfer count][transfer response][data...]
        if len(r) < 3 or r[1] != 0x01 or r[2] != XFER_OK:
            raise DapError(f"SWD transfer request 0x{request:02X} failed "
                           f"(response {r[:4]})")
        if data is None:
            return int.from_bytes(bytes(r[3:7]), "little")
        return None

    def dp_read(self, addr: int) -> int:
        return self._transfer(self._req(addr, ap=False, read=True))

    def dp_write(self, addr: int, value: int) -> None:
        self._transfer(self._req(addr, ap=False, read=False), value)

    def ap_read(self, addr: int) -> int:
        return self._transfer(self._req(addr, ap=True, read=True))

    def ap_write(self, addr: int, value: int) -> None:
        self._transfer(self._req(addr, ap=True, read=False), value)

    # ---- target reset ----
    def line_reset(self) -> None:
        """SWD line reset + JTAG-to-SWD select + line reset + idle clocks."""
        self.swj_sequence([0xFF] * 7)            # >= 50 clocks with SWDIO high
        self.swj_sequence([0x9E, 0xE7])          # 16-bit 0xE79E, LSB first
        self.swj_sequence([0xFF] * 7)
        self.swj_sequence([0x00])                # idle clocks with SWDIO low

    def reset_target(self) -> int:
        """Reset the STM32 through the MEM-AP.  Returns the DP IDCODE."""
        # UV4 leaves the adapter in an already-connected state; a bare
        # DAP_Connect then does not re-initialise the SWD pins/clock and the
        # first transfer is answered with NO_ACK.  Disconnect first.
        self.disconnect()
        self.connect_swd()
        self.transfer_configure(idle=0, wait_retry=0x0080, match_retry=0)
        self.swj_clock(1000000)
        self.swd_configure(0)
        self.line_reset()
        # First transfer after the line reset: read IDCODE.  (Sending
        # DAP_WriteABORT before the first successful transfer makes this
        # clone answer the next transfer with NO_ACK.)
        idcode = self.dp_read(DP_IDCODE)
        if idcode in (0x00000000, 0xFFFFFFFF):
            raise DapError(f"no SWD target (DP IDCODE = 0x{idcode:08X})")
        self.write_abort(0x0000001E)             # clear sticky errors

        # Power up the debug and system domains.
        ctrl = self.dp_read(DP_CTRL_STAT)
        self.dp_write(DP_CTRL_STAT, (ctrl | 0x50000000) & 0xFFFFFFFF)
        ack = 0
        for _ in range(20):
            ctrl = self.dp_read(DP_CTRL_STAT)
            ack = ctrl & 0xA0000000
            if ack == 0xA0000000:
                break
            time.sleep(0.01)
        if ack != 0xA0000000:
            raise DapError(f"target power-up not acknowledged (CTRL/STAT=0x{ctrl:08X})")
        self.dp_write(DP_CTRL_STAT, (ctrl & 0xFFFFFFFF) | 0x50000000)
        self.write_abort(0x0000001E)
        self.dp_write(DP_SELECT, 0x00000000)     # AP 0, register bank 0

        # 32-bit word access, single address increment, device enabled.
        self.ap_write(AP_CSW, 0x23000052)
        self.ap_write(AP_TAR, ADDR_AIRCR)
        self.ap_write(AP_DRW, AIRCR_SYSRESETREQ)
        return idcode


def find_cdc_port():
    for p in list_ports.comports():
        if p.vid == FW_VID and p.pid == FW_PID:
            return p.device
    return None


def wait_for_ping(timeout: float, verbose: bool = False):
    """Wait until the firmware CDC port re-appears and answers PING."""
    t0 = time.monotonic()
    deadline = t0 + timeout
    last_err = None
    tried = []
    while time.monotonic() < deadline:
        port = find_cdc_port()
        if port is None:
            if verbose:
                print("    waiting for CDC VID 0483:5740 ...")
            time.sleep(0.1)
            continue
        if port not in tried:
            tried.append(port)
            if verbose:
                print(f"    CDC port {port} present, probing PING")
        try:
            with serial.Serial(port, 115200, timeout=0.05, write_timeout=0.2) as ser:
                ser.reset_input_buffer()
                ser.write(b"PING\r\n")
                ser.flush()
                buf = b""
                probe_end = min(deadline, time.monotonic() + 1.0)
                while time.monotonic() < probe_end:
                    chunk = ser.read(256)
                    if chunk:
                        buf += chunk
                        if b"OK PONG" in buf:
                            return port, time.monotonic() - t0
        except Exception as exc:            # port vanished, busy, ...
            last_err = exc
        time.sleep(0.1)
    raise TimeoutError(f"CDC port did not answer PING within {timeout:.1f} s "
                       f"(ports tried: {tried}; last error: {last_err})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--reset-only", action="store_true",
                    help="skip the Keil flash step; only reset the target and wait for PING")
    ap.add_argument("--timeout", type=float, default=15.0,
                    help="seconds to wait for the CDC port to answer PING (default 15)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    if not args.reset_only:
        if not pathlib.Path(UV4).exists():
            print(f"ERROR: UV4.exe not found at {UV4}", file=sys.stderr)
            return 1
        print(f"[flash] {UV4} -f {PROJECT} -j0")
        t0 = time.monotonic()
        try:
            r = subprocess.run([UV4, "-f", str(PROJECT), "-j0"], cwd=str(ROOT),
                               capture_output=True, timeout=180)
        except subprocess.TimeoutExpired:
            print("ERROR: UV4 -f did not finish within 180 s", file=sys.stderr)
            return 1
        dt = time.monotonic() - t0
        out = (r.stdout or b"") + (r.stderr or b"")
        text = out.decode("mbcs", errors="replace").strip()
        print(f"[flash] UV4 exited with code {r.returncode} after {dt:.1f} s")
        if text:
            print("[flash] " + text.replace("\r\n", "\n        "))
        if r.returncode not in (0, 1):
            print("ERROR: Keil flash failed", file=sys.stderr)
            return 1
        time.sleep(0.2)

    print("[reset] CMSIS-DAP SYSRESETREQ via SCB->AIRCR")
    try:
        dap = CmsisDap()
    except DapError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    dap.verbose = args.verbose
    try:
        fw = dap.info_fw()
        if args.verbose:
            print(f"    CMSIS-DAP firmware {fw!r}")
        idcode = dap.reset_target()
        print(f"[reset] target DP IDCODE 0x{idcode:08X}, SYSRESETREQ written")
    except DapError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    finally:
        dap.disconnect()
        dap.close()

    print(f"[wait] waiting up to {args.timeout:.0f} s for CDC PING")
    try:
        port, dt = wait_for_ping(args.timeout, verbose=args.verbose)
    except TimeoutError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"[ok] {port} answered PING after {dt:.2f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
