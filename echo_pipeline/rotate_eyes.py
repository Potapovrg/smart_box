#!/usr/bin/env python3
"""Send one command to the ESP32 eyes and leave it running.

    python3 rotate_eyes.py        # '3' = rotate clockwise (default)
    python3 rotate_eyes.py 4      # counterclockwise
    python3 rotate_eyes.py 0      # stop / center

Important ESP32-C3 quirks handled here:
  * Opening the USB-Serial/JTAG port asserts DTR/RTS, which resets the chip
    (rst:0x15). We open ONCE, then wait for the firmware to finish booting
    before sending — early bytes are lost during boot.
  * Closing the port normally drops DTR (HUPCL) and resets the chip AGAIN,
    which would snap the eyes back to idle. We clear HUPCL first so the command
    sticks after we exit.
  * Do NOT toggle DTR/RTS afterwards — that re-resets / re-enumerates the USB.
"""

import os
import sys
import termios
import time

from eyes import _autodetect_port

BOOT_GRACE = 2.0  # seconds to let the firmware boot after the open-reset

cmd = (sys.argv[1] if len(sys.argv) > 1 else "3").encode()

port = _autodetect_port()
if not port:
    sys.exit("[rotate_eyes] no ESP32 serial port found")

# Blocking open (no O_NONBLOCK) so writes just work; this resets the chip once.
fd = os.open(port, os.O_RDWR | os.O_NOCTTY)
try:
    # Clear HUPCL so closing the fd later does NOT drop DTR / reset the chip.
    attrs = termios.tcgetattr(fd)
    attrs[2] &= ~termios.HUPCL          # cflag
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
except termios.error as e:
    print(f"[rotate_eyes] warn: could not clear HUPCL: {e}", file=sys.stderr)

print(f"[rotate_eyes] opened {port}; waiting {BOOT_GRACE}s for boot...", flush=True)
time.sleep(BOOT_GRACE)

os.write(fd, cmd)
os.close(fd)
print(f"[rotate_eyes] sent {cmd!r} — eyes should keep going (HUPCL cleared).")
