#!/usr/bin/env python3
"""ESP32 round-LCD "eyes" controller over USB serial (UART).

The ESP32-C3 display (see ESP32_eyes_README.md) accepts single-character
commands at 115200 baud over its built-in USB Serial/JTAG port:

    '1' -> continuous horizontal (left<->right) oscillation
    '2' -> continuous vertical  (up<->down)   oscillation
    '3' -> continuous clockwise rotation
    '4' -> continuous counterclockwise rotation
    '0' -> stop oscillation, return to center

This module maps high-level pipeline states to those bytes:

    "listening" -> '1'   (user is actively speaking)
    "music"     -> '2'   (music is playing)
    "speaking"  -> '3'   (assistant is talking through the speakers)
    "thinking"  -> '4'   (agent is working on the user's request)
    "idle"      -> '0'   (centered / at rest)

The display is a non-essential peripheral: if no port is found or it can't be
opened, the controller degrades to a no-op so the voice pipeline keeps working.
"""

import glob
import os
import select
import sys
import threading
import time

# Opening the USB-Serial/JTAG port asserts DTR/RTS, which resets the ESP32-C3
# (rst:0x15). Give the firmware time to finish booting before sending commands,
# or the early bytes are lost during boot.
BOOT_GRACE = 2.0

STATE_TO_BYTE = {
    "idle": b"0",
    "listening": b"1",
    "music": b"2",
    "speaking": b"3",   # clockwise — assistant talking
    "thinking": b"4",   # counterclockwise — working on request
}


def _autodetect_port():
    """Return the most likely ESP32 serial node, or None.

    Prefer the stable by-id symlink, then fall back to ttyACM*/ttyUSB*.
    """
    for pattern in ("/dev/serial/by-id/*", "/dev/ttyACM*", "/dev/ttyUSB*"):
        matches = sorted(glob.glob(pattern))
        if matches:
            return matches[0]
    return None


class EyesController:
    """Drives the ESP32 eyes; thread-safe and fail-soft.

    Opens the serial port once and keeps it open for the whole session. The
    open resets the ESP32 once, so commands are held back for BOOT_GRACE while
    the firmware boots. We never toggle DTR/RTS afterwards (that would reset /
    re-enumerate the chip). Only writes when the state actually changes, so a
    10 Hz poller costs at most one byte per transition.
    """

    def __init__(self, port=None, baud=115200, enabled=True):
        self._lock = threading.Lock()
        self._state = None          # last state written
        self._ser = None            # pyserial Serial, if used
        self._fd = None             # raw fd, if used
        self._failures = 0
        self._ready_at = 0.0        # don't send until the firmware has booted
        self.enabled = False

        if not enabled:
            return

        port = port or _autodetect_port()
        if not port:
            print("[eyes] no serial port found — eyes disabled", file=sys.stderr)
            return

        # Prefer pyserial (clean baud config); fall back to a raw fd if pyserial
        # isn't installed. Neither path toggles DTR/RTS after opening.
        try:
            import serial  # type: ignore
            self._ser = serial.Serial(
                port, baud, dsrdtr=False, rtscts=False, write_timeout=2
            )
            self._clear_hupcl(self._ser.fileno())
            self._ready_at = time.monotonic() + BOOT_GRACE
            self.enabled = True
            print(f"[eyes] connected via pyserial on {port} @ {baud} "
                  f"(boot grace {BOOT_GRACE}s)", file=sys.stderr)
        except ImportError:
            try:
                self._fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
                self._configure_tty(self._fd)
                self._ready_at = time.monotonic() + BOOT_GRACE
                self.enabled = True
                print(f"[eyes] connected via raw fd on {port} "
                      f"(boot grace {BOOT_GRACE}s)", file=sys.stderr)
            except OSError as e:
                print(f"[eyes] open failed ({port}): {e} — eyes disabled", file=sys.stderr)
        except Exception as e:  # pyserial present but port open failed
            print(f"[eyes] serial open failed ({port}): {e} — eyes disabled", file=sys.stderr)

    @staticmethod
    def _clear_hupcl(fd):
        """Clear HUPCL so closing the port doesn't drop DTR and reset the chip
        (which would snap the eyes back to idle / re-enumerate the USB)."""
        try:
            import termios
            a = termios.tcgetattr(fd)
            a[2] &= ~termios.HUPCL          # cflag
            termios.tcsetattr(fd, termios.TCSANOW, a)
        except Exception:
            pass

    @staticmethod
    def _configure_tty(fd):
        """Raw mode, no flow control, ignore modem lines, blocking writes, and
        no HUPCL — so single command bytes drain reliably to the USB-CDC link."""
        try:
            import fcntl
            import termios
            a = termios.tcgetattr(fd)
            a[0] &= ~(termios.IXON | termios.IXOFF | termios.IXANY
                      | termios.ICRNL | termios.INLCR)          # iflag
            a[1] &= ~termios.OPOST                              # oflag
            a[2] |= (termios.CLOCAL | termios.CREAD)            # cflag
            a[2] &= ~termios.HUPCL
            if hasattr(termios, "CRTSCTS"):
                a[2] &= ~termios.CRTSCTS
            a[3] &= ~(termios.ICANON | termios.ECHO | termios.ECHOE
                      | termios.ISIG)                           # lflag
            termios.tcsetattr(fd, termios.TCSANOW, a)
            # Blocking writes: a momentarily-full tx buffer waits instead of EAGAIN.
            flags = fcntl.fcntl(fd, fcntl.F_GETFL)
            fcntl.fcntl(fd, fcntl.F_SETFL, flags & ~os.O_NONBLOCK)
        except Exception as e:
            print(f"[eyes] tty config warning: {e}", file=sys.stderr)

    def _write(self, data):
        """Write one command byte.

        Returns True on success. A momentarily-full USB-CDC tx buffer is
        *transient* (EAGAIN / not-writable) — return False without disabling so
        the caller retries on the next poll tick. Only real I/O errors (cable
        pulled, device gone) count toward disabling the eyes.
        """
        try:
            if self._ser is not None:
                self._ser.write(data)
                self._failures = 0
                return True
            if self._fd is not None:
                # Wait (bounded) for the port to accept data, then write.
                _, w, _ = select.select([], [self._fd], [], 0.5)
                if not w:
                    return False  # tx not ready yet — transient, retry later
                os.write(self._fd, data)
                self._failures = 0
                return True
        except (BlockingIOError, InterruptedError):
            return False          # transient
        except Exception as e:
            self._failures += 1
            if self._failures >= 5 and self.enabled:
                self.enabled = False
                print(f"[eyes] write failing ({e}) — disabling eyes", file=sys.stderr)
            return False
        return False

    def set_state(self, state):
        """Set the eye animation. Idempotent: no-op if the state is unchanged.

        Records the new state only when the write actually succeeds, so a
        transient failure is retried by the next poll tick rather than lost.
        """
        if not self.enabled:
            return
        data = STATE_TO_BYTE.get(state)
        if data is None:
            return
        if time.monotonic() < self._ready_at:
            return  # firmware still booting after the open-reset; retry next tick
        with self._lock:
            if state == self._state:
                return
            if self._write(data):
                self._state = state

    def close(self):
        """Center the eyes and release the port."""
        with self._lock:
            if self.enabled:
                self._write(b"0")
            try:
                if self._ser is not None:
                    self._ser.close()
                elif self._fd is not None:
                    os.close(self._fd)
            except Exception:
                pass
            self._ser = None
            self._fd = None
            self.enabled = False
