#!/usr/bin/env python3
"""XVF3800 mic array -> Russian STT (sherpa-onnx) -> console.

Listen-and-print test app for the reSpeaker XVF3800 USB 4-Mic Array
(https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY). No TTS, no
reply — this only proves out the mic + STT + LED-ring path.

Capture: the XVF3800 exposes itself as a standard USB Audio class device at
its *native* 16 kHz / 2ch / S16_LE (confirmed via `arecord --dump-hw-params`),
which happens to already be sherpa-onnx's streaming Zipformer rate — unlike
echo_pipeline.py's 48 kHz mic, no decimation is needed here.

LEDs: driven by the XVF3800's own firmware DOA + speech-detection (via
respeaker_xvf3800.py's USB control transfers), independent of sherpa-onnx's
endpoint detection:
    - firmware reports speech -> ring red, LED nearest the speaker blue
    - firmware reports silence for LISTEN_DECAY seconds -> ring solid red
"""

import argparse
import glob
import os
import queue
import threading
import time

import numpy as np
import sherpa_onnx
import sounddevice as sd

import respeaker_xvf3800 as xvf

STT_RATE = 16000               # XVF3800's native capture rate == STT rate, no decimation
BLOCK_MS = 100
CAPTURE_BLOCK = STT_RATE * BLOCK_MS // 1000  # 1600 samples/block

DOA_POLL_HZ = 8
LISTEN_DECAY = 1.5             # seconds of no firmware speech-flag before reverting to idle

CYAN = "\033[36m"
DIM = "\033[2m"
RESET = "\033[0m"


def find_file(model_dir, patterns):
    for pat in patterns:
        matches = glob.glob(os.path.join(model_dir, pat))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"None of {patterns} found in {model_dir}")


def build_recognizer(model_dir, threads=4):
    encoder = find_file(model_dir, ["encoder.int8.onnx", "encoder.onnx"])
    decoder = find_file(model_dir, ["decoder.onnx"])
    joiner = find_file(model_dir, ["joiner.int8.onnx", "joiner.onnx"])
    tokens = os.path.join(model_dir, "tokens.txt")

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        encoder=encoder,
        decoder=decoder,
        joiner=joiner,
        tokens=tokens,
        num_threads=threads,
        sample_rate=STT_RATE,
        feature_dim=80,
        decoding_method="greedy_search",
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=2.4,
        rule2_min_trailing_silence=1.2,
        rule3_min_utterance_length=300,
    )


def find_mic():
    """Return sounddevice index of the XVF3800 input, or None."""
    for i, dev in enumerate(sd.query_devices()):
        name = dev["name"]
        if dev["max_input_channels"] > 0 and ("XVF3800" in name or "Array" in name):
            try:
                sd.check_input_settings(device=i, samplerate=STT_RATE, channels=2)
                return i
            except Exception:
                pass
    return None


def doa_poller(xvf_dev, stop_evt):
    """Background thread: poll firmware DOA/speech flag, drive the LED ring.

    Same active+decay hysteresis shape as agent_pipeline.py's eyes_poller
    (hear["active"] + timestamp), just with a shorter decay since this is
    driven by the mic array's own low-latency hardware VAD rather than our
    own endpoint detector.
    """
    xvf_dev.set_idle()
    last_speech_ts = 0.0
    while not stop_evt.is_set():
        try:
            _angle, speech = xvf_dev.read_doa()
        except Exception as e:
            print(f"[doa] read failed: {e}", flush=True)
            time.sleep(1.0)
            continue

        if speech:
            last_speech_ts = time.monotonic()
        active = (time.monotonic() - last_speech_ts) < LISTEN_DECAY

        if active:
            xvf_dev.set_listening()
        else:
            xvf_dev.set_idle()

        time.sleep(1.0 / DOA_POLL_HZ)


def main():
    parser = argparse.ArgumentParser(description="XVF3800 mic array -> Russian STT -> console")
    parser.add_argument("--stt-model", required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--mic-device", default=None, help="Input device index (auto-detects XVF3800)")
    parser.add_argument("--vid", type=lambda x: int(x, 0), default=xvf.VID)
    parser.add_argument("--pid", type=lambda x: int(x, 0), default=xvf.PID)
    parser.add_argument("--no-leds", action="store_true", help="Skip USB LED/DOA control entirely")
    parser.add_argument("--list-devices", action="store_true")
    args = parser.parse_args()

    if args.list_devices:
        print(sd.query_devices())
        return

    mic_device = args.mic_device
    if mic_device is None:
        mic_device = find_mic()
        if mic_device is not None:
            print(f"Mic: {sd.query_devices(mic_device)['name']} (idx {mic_device}, {STT_RATE} Hz native)")
        else:
            print("WARNING: XVF3800 not found via sounddevice, using default input device")

    xvf_dev = None
    stop_evt = threading.Event()
    poller_thread = None
    if not args.no_leds:
        usb_dev = xvf.find(args.vid, args.pid)
        if usb_dev is None:
            print("WARNING: XVF3800 USB control interface not found (check `lsusb -d 2886:001a` "
                  "and /etc/udev/rules.d/99-xvf3800.rules) — continuing without LEDs", flush=True)
        else:
            xvf_dev = xvf.XVF3800(usb_dev)
            poller_thread = threading.Thread(target=doa_poller, args=(xvf_dev, stop_evt), daemon=True)
            poller_thread.start()

    print("Loading STT recognizer...", flush=True)
    recognizer = build_recognizer(args.stt_model, args.threads)
    print("Ready — speak in Russian (Ctrl+C to quit)\n", flush=True)

    audio_q: "queue.Queue[np.ndarray]" = queue.Queue()

    def mic_callback(indata, frames, time_info, status):
        if status:
            print(f"[mic] {status}", flush=True)
        audio_q.put(indata[:, 0].copy())  # channel 0 (processed/beamformed output)

    stream = recognizer.create_stream()

    try:
        with sd.InputStream(
            samplerate=STT_RATE,
            channels=2,
            dtype="float32",
            blocksize=CAPTURE_BLOCK,
            device=mic_device,
            callback=mic_callback,
        ):
            while True:
                try:
                    chunk = audio_q.get(timeout=0.5)
                except queue.Empty:
                    continue

                stream.accept_waveform(STT_RATE, chunk)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)

                _r = recognizer.get_result(stream)
                partial = (_r.text if hasattr(_r, "text") else _r).strip()
                if partial:
                    print(f"\r{DIM}[...] {partial}{RESET}     ", end="", flush=True)

                if recognizer.is_endpoint(stream):
                    text = partial
                    recognizer.reset(stream)
                    if text:
                        ts = time.strftime("%H:%M:%S")
                        print(f"\n{CYAN}[{ts}] {text}{RESET}", flush=True)

    except KeyboardInterrupt:
        print("\nBye.")
    finally:
        stop_evt.set()
        if poller_thread is not None:
            poller_thread.join(timeout=2.0)
        if xvf_dev is not None:
            try:
                xvf_dev.set_idle()
                xvf_dev.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
