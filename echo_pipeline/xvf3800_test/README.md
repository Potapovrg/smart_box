# XVF3800 mic array test app

Standalone "listen and print" test for the [reSpeaker XVF3800 USB 4-Mic
Array](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY)
(Seeed, XMOS XVF3800 chip): captures audio from the mic array, transcribes
Russian speech to the console with `sherpa-onnx`, and drives the array's
12-LED ring using its built-in direction-of-arrival (DOA) detection. No TTS,
no reply — this only proves out the mic + STT + LED path, separate from the
main `echo_pipeline`/`agent_pipeline`.

## Hardware

Just plug the array into a USB port. It shows up as:
- a standard USB Audio class device (`arecord -l` → `Array [reSpeaker
  XVF3800 4-Mic Array]`) — no driver needed, native 16 kHz/2ch/S16_LE.
- a USB vendor-control device (`lsusb -d 2886:001a`) for LEDs/DOA — talked
  to directly over USB control transfers (not HID/serial), so no special
  kernel driver either, just `pyusb`/`libusb`.

## LED behavior

- **Listening** (firmware detects speech): ring is red, the LED nearest the
  detected speaker direction turns blue.
- **Idle** (no speech for ~1.5s): all 12 LEDs solid red.

This is driven entirely by the array's own firmware DOA effect mode
(`LED_EFFECT=4` + `LED_DOA_COLOR=[red, blue]`) — the firmware keeps the blue
LED tracking the live angle on its own; the app just polls the
speech-detected flag to decide *when* to switch between that and solid red.
See `respeaker_xvf3800.py`.

## Install

```
./install.sh
```

Installs `python3.12-venv`/`python3-pip` via apt (sudo), creates `.venv/`,
`pip install`s `sherpa-onnx sounddevice numpy pyusb libusb-package`,
downloads the same Russian streaming-Zipformer STT model the main
`echo_pipeline` uses into `models/`, and installs a udev rule
(`/etc/udev/rules.d/99-xvf3800.rules`) so the USB control interface is
usable by the `plugdev` group without sudo.

## Run

```
./run.sh                 # normal: STT + LED ring
./run.sh --no-leds        # STT only, no USB control transfers at all
./run.sh --list-devices   # show sounddevice inputs, to debug mic auto-detect
```

Speak in Russian; recognized utterances print to the console once
sherpa-onnx's endpoint detector finishes them. Ctrl+C exits and leaves the
ring on solid red.

## Protocol notes

`respeaker_xvf3800.py` reimplements just the handful of USB control-transfer
commands this app needs (`LED_EFFECT`, `LED_COLOR`, `LED_DOA_COLOR`,
`DOA_VALUE`), adapted directly from respeaker's own
`python_control/xvf_host.py` and `python_control/respeaker_get_doa.py` in
the upstream repo linked above — see that repo for the full parameter table
(AEC/AGC/beamforming tuning, GPIO, etc.) if you need more than LEDs+DOA.
