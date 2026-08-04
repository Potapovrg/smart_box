#!/usr/bin/env python3
"""Minimal USB control-transfer client for the reSpeaker XVF3800 4-Mic Array.

Adapted from respeaker's own `python_control/xvf_host.py` and
`python_control/respeaker_get_doa.py`:
    https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY

Only the handful of GPO_SERVICER_RESID (resid=20) commands this test app
needs are implemented here — LED effect/color and the DOA+speech-detected
readout — not the full parameter table.

Protocol: USB vendor control transfers (bRequest=0), not HID/serial.
Reads are polled: bmRequestType IN, wValue = 0x80 | cmdid, wIndex = resid,
first response byte is a status code (0 = success, 64 = "retry").
Writes: bmRequestType OUT, wValue = cmdid, wIndex = resid, payload = packed
little-endian values.
"""

import struct
import sys
import time

import usb.core
import usb.util

VID = 0x2886
PID = 0x001A

CONTROL_SUCCESS = 0
SERVICER_COMMAND_RETRY = 64
TIMEOUT_MS = 100000

GPO_RESID = 20
CMD_LED_EFFECT = 12       # uint8: 0=off,1=breath,2=rainbow,3=single,4=doa,5=ring
CMD_LED_COLOR = 16        # uint32: color for single-color/breath mode
CMD_LED_DOA_COLOR = 17    # 2x uint32: [base_color, doa_color]
CMD_DOA_VALUE = 18        # ro, uint16: [angle 0-359, speech_detected 0/1]

RED = 0xFF0000
BLUE = 0x0000FF

LED_EFFECT_SINGLE = 3
LED_EFFECT_DOA = 4

# LED_EFFECT=5 ("ring", manual per-LED control via LED_RING_COLOR) was tried
# as a fallback and confirmed NOT to work on this unit: writing 5 to
# LED_EFFECT is silently rejected (read-back stays on whatever effect was
# previously active) — verified by write-then-read-back, not just visual
# inspection. LED_EFFECT=4 ("doa") writes/reads back correctly and, tested
# live with sustained speech, does render a moving blue pointer LED. So this
# module only drives doa mode; ring mode isn't usable here.


def find(vid=VID, pid=PID):
    """Return the USB device, or None if not plugged in."""
    return usb.core.find(idVendor=vid, idProduct=pid)


class XVF3800:
    """LED + DOA control for one reSpeaker XVF3800 device."""

    def __init__(self, dev):
        self.dev = dev
        self._mode = None  # "idle" | "listening" | None (unknown at startup)

    def _write(self, resid, cmdid, payload: bytes):
        self.dev.ctrl_transfer(
            usb.util.CTRL_OUT | usb.util.CTRL_TYPE_VENDOR | usb.util.CTRL_RECIPIENT_DEVICE,
            0, cmdid, resid, payload, TIMEOUT_MS)

    def _read(self, resid, cmdid, length):
        """Read `length` raw bytes (including the leading status byte),
        retrying while the device reports SERVICER_COMMAND_RETRY."""
        wvalue = 0x80 | cmdid
        for _attempt in range(100):
            response = self.dev.ctrl_transfer(
                usb.util.CTRL_IN | usb.util.CTRL_TYPE_VENDOR | usb.util.CTRL_RECIPIENT_DEVICE,
                0, wvalue, resid, length, TIMEOUT_MS)
            status = response[0]
            if status == CONTROL_SUCCESS:
                return response.tobytes()
            if status != SERVICER_COMMAND_RETRY:
                raise ValueError(f"XVF3800: unexpected status code {status}")
            time.sleep(0.01)
        raise ValueError("XVF3800: read retried 100 times without success")

    def read_doa(self):
        """Return (angle_degrees: int, speech_detected: bool).

        Uses xvf_host.py's canonical DOA_VALUE shape: 2 uint16 values,
        [angle 0-359, speech_detected 0/1]. (respeaker's other example script,
        respeaker_get_doa.py, requests a 4-uint16 padded read and indexes
        result[1]/result[3] instead — tried first since it's the one meant to
        demonstrate DOA specifically, but it returned an error status against
        this device's firmware. The 2-slot shape here, matching xvf_host.py's
        own PARAMETERS table and docstring, is what actually works.)
        """
        raw = self._read(GPO_RESID, CMD_DOA_VALUE, length=1 + 2 * 2)
        angle, speech = struct.unpack("<2H", raw[1:])
        return int(angle), bool(speech)

    def set_idle(self):
        """All 12 LEDs solid red. No-op if already idle."""
        if self._mode == "idle":
            return
        self._write(GPO_RESID, CMD_LED_EFFECT, bytes([LED_EFFECT_SINGLE]))
        self._write(GPO_RESID, CMD_LED_COLOR, struct.pack("<I", RED))
        self._mode = "idle"

    def set_listening(self):
        """Red ring, blue LED pointing at the live DOA angle. No-op if
        already listening — the firmware keeps tracking DOA on its own once
        doa mode + colors are set, so there's nothing to re-send per poll."""
        if self._mode == "listening":
            return
        self._write(GPO_RESID, CMD_LED_DOA_COLOR, struct.pack("<II", RED, BLUE))
        self._write(GPO_RESID, CMD_LED_EFFECT, bytes([LED_EFFECT_DOA]))
        self._mode = "listening"

    def close(self):
        usb.util.dispose_resources(self.dev)


if __name__ == "__main__":
    # Quick manual smoke test: track live DOA on the ring for a few seconds.
    dev = find()
    if not dev:
        sys.exit("No XVF3800 found (check `lsusb -d 2886:001a`)")
    xvf = XVF3800(dev)
    xvf.set_listening()
    try:
        for _ in range(50):
            angle, speech = xvf.read_doa()
            print(f"angle={angle:3d} speech={speech}")
            time.sleep(0.2)
    finally:
        xvf.set_idle()
        xvf.close()
