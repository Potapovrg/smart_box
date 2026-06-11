#!/usr/bin/env python3
"""Speech echo pipeline: USB mic → STT (sherpa-onnx) → TTS (sherpa-onnx) → BT speaker.

Capture: sounddevice at 48 kHz (USB mic native rate), decimated 3:1 to 16 kHz for STT.
Playback: pw-play (PipeWire) so output is routed to the BT speaker (default PipeWire sink).
"""

import argparse
import glob
import os
import queue
import subprocess
import tempfile
import wave

import numpy as np
import sherpa_onnx
import sounddevice as sd

STT_RATE = 16000
KEYWORD = "джарвис"

GREEN = "\033[32m"
RESET = "\033[0m"


def highlight_keyword(text: str) -> str:
    """Find KEYWORD anywhere in a word, split it out, capitalise, and colour green."""
    import re

    def replace(m):
        pre, kw, post = m.group(1), m.group(2), m.group(3)
        parts = []
        if pre:
            parts.append(pre)
        parts.append(f"{GREEN}{kw.capitalize()}{RESET}")
        if post:
            parts.append(post)
        return " ".join(parts)

    return re.sub(rf"(\S*)({KEYWORD})(\S*)", replace, text, flags=re.IGNORECASE)
CAPTURE_RATE = 48000          # USB mic native rate
DECIMATE = CAPTURE_RATE // STT_RATE   # 3
BLOCK_MS = 100                # block duration in ms
CAPTURE_BLOCK = CAPTURE_RATE * BLOCK_MS // 1000  # 4800 samples per block


def find_file(model_dir, patterns):
    for pat in patterns:
        matches = glob.glob(os.path.join(model_dir, pat))
        if matches:
            return matches[0]
    raise FileNotFoundError(f"None of {patterns} found in {model_dir}")


def build_recognizer(model_dir, threads=4):
    encoder = find_file(model_dir, ["encoder.int8.onnx", "encoder.onnx"])
    decoder = find_file(model_dir, ["decoder.onnx"])
    joiner  = find_file(model_dir, ["joiner.int8.onnx", "joiner.onnx"])
    tokens  = os.path.join(model_dir, "tokens.txt")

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


def build_tts(model_dir, threads=2):
    model_file = find_file(model_dir, ["*.onnx"])
    tokens   = os.path.join(model_dir, "tokens.txt")
    data_dir = os.path.join(model_dir, "espeak-ng-data")

    config = sherpa_onnx.OfflineTtsConfig(
        model=sherpa_onnx.OfflineTtsModelConfig(
            vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                model=model_file,
                lexicon="",
                tokens=tokens,
                data_dir=data_dir if os.path.isdir(data_dir) else "",
            ),
            num_threads=threads,
            debug=False,
            provider="cpu",
        ),
        rule_fsts="",
        max_num_sentences=1,
    )
    return sherpa_onnx.OfflineTts(config)


def play_via_pipewire(samples: np.ndarray, sample_rate: int, target: str | None = None):
    """Write float32 samples to a temp WAV and play via pw-play (PipeWire)."""
    samples_int16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        tmp_path = f.name
    try:
        with wave.open(tmp_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(samples_int16.tobytes())

        cmd = ["pw-play"]
        if target:
            cmd += ["--target", target]
        cmd.append(tmp_path)
        subprocess.run(cmd, check=True, capture_output=True)
    finally:
        os.unlink(tmp_path)


def find_usb_mic():
    """Return sounddevice index of first USB device that supports 48 kHz input."""
    for i, dev in enumerate(sd.query_devices()):
        if "USB" in dev["name"] and dev["max_input_channels"] > 0:
            try:
                sd.check_input_settings(device=i, samplerate=CAPTURE_RATE, channels=1)
                return i
            except Exception:
                pass
    return None


def main():
    parser = argparse.ArgumentParser(description="Speech echo: mic → STT → TTS → speaker")
    parser.add_argument("--stt-model", required=True)
    parser.add_argument("--tts-model", required=True)
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--mic-device", default=None, help="Input device index (auto-detects USB)")
    parser.add_argument("--spk-target", default=None, help="pw-play --target (blank = PipeWire default)")
    parser.add_argument("--list-devices", action="store_true")
    args = parser.parse_args()

    if args.list_devices:
        print(sd.query_devices())
        return

    mic_device = args.mic_device
    if mic_device is None:
        mic_device = find_usb_mic()
        if mic_device is not None:
            print(f"Mic: {sd.query_devices(mic_device)['name']} (idx {mic_device}, {CAPTURE_RATE} Hz → decimate {DECIMATE}x → {STT_RATE} Hz)")
        else:
            print("WARNING: USB mic not found, using default input device")

    print("Loading STT recognizer...", flush=True)
    recognizer = build_recognizer(args.stt_model, args.threads)
    print("Loading TTS engine...", flush=True)
    tts = build_tts(args.tts_model, max(1, args.threads // 2))
    print("Ready — speak in Russian (Ctrl+C to quit)\n", flush=True)

    audio_q: queue.Queue[np.ndarray] = queue.Queue()
    playing = False

    def mic_callback(indata, frames, time_info, status):
        if status:
            print(f"[mic] {status}", flush=True)
        if not playing:
            # decimate from 48 kHz to 16 kHz (take every 3rd sample)
            downsampled = indata[::DECIMATE, 0].copy()
            audio_q.put(downsampled)

    stream = recognizer.create_stream()

    try:
        with sd.InputStream(
            samplerate=CAPTURE_RATE,
            channels=1,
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
                    print(f"\r[...] {highlight_keyword(partial)}     ", end="", flush=True)

                if recognizer.is_endpoint(stream):
                    text = partial
                    recognizer.reset(stream)

                    if text:
                        keyword_hit = KEYWORD in text.lower()
                        label = f"{GREEN}[KW!]{RESET}" if keyword_hit else "[STT]"
                        print(f"\n{label} {highlight_keyword(text)}", flush=True)
                        print("[TTS] synthesising...", flush=True)
                        playing = True
                        try:
                            result = tts.generate(text, sid=0, speed=1.0)
                            samples = np.array(result.samples, dtype=np.float32)
                            play_via_pipewire(samples, result.sample_rate, target=args.spk_target)
                        except Exception as e:
                            print(f"[ERR] playback: {e}", flush=True)
                        finally:
                            playing = False

                        # discard audio buffered while playing
                        while not audio_q.empty():
                            try:
                                audio_q.get_nowait()
                            except queue.Empty:
                                break

    except KeyboardInterrupt:
        print("\nBye.")


if __name__ == "__main__":
    main()
