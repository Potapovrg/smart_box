#!/usr/bin/env python3
"""Voice agent pipeline: USB mic → STT → Hermes(DeepSeek) → TTS → JBL speaker.

- Speech is transcribed and sent to the Hermes agent sidecar; the reply is
  printed and spoken back through the Bluetooth speaker.
- You can also TYPE a line in the console and press Enter to send it to the
  agent exactly like a spoken utterance.
- The full Вы/Джарвис dialog is shown in the console (keyword in green).

The Hermes brain runs as a separate process under the SYSTEM python3
(see hermes_sidecar.py), so it does not need to share this venv.
"""

import argparse
import json
import os
import queue
import subprocess
import sys
import threading

import sounddevice as sd

# Reuse the building blocks from the working echo pipeline.
from echo_pipeline import (
    CAPTURE_BLOCK,
    CAPTURE_RATE,
    DECIMATE,
    GREEN,
    KEYWORD,
    RESET,
    STT_RATE,
    build_recognizer,
    build_tts,
    find_usb_mic,
    highlight_keyword,
    play_via_pipewire,
)

CYAN = "\033[36m"
YELLOW = "\033[33m"
DIM = "\033[2m"


class Brain:
    """Wraps the Hermes sidecar subprocess (system python3) over stdin/stdout."""

    def __init__(self, sidecar, backend, mode, system_python):
        self.proc = subprocess.Popen(
            [system_python, sidecar, "--backend", backend, "--mode", mode],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,  # let sidecar diagnostics flow to our stderr
            text=True,
            bufsize=1,
            env=os.environ.copy(),
        )
        self._lock = threading.Lock()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("sidecar exited before signalling readiness")
        msg = json.loads(line)
        if not msg.get("ready"):
            raise RuntimeError(f"sidecar init failed: {msg.get('error')}")

    def ask(self, text):
        with self._lock:
            self.proc.stdin.write(json.dumps({"text": text}, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
            line = self.proc.stdout.readline()
        if not line:
            return "", "", "sidecar closed"
        msg = json.loads(line)
        return msg.get("response", ""), msg.get("reasoning", ""), msg.get("error")

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.terminate()
        except Exception:
            pass


QUIT_TOKENS = ("/quit", "/q", "/exit")


def stdin_reader(text_q, stop_evt):
    """Read typed lines from the console and enqueue them as agent requests.

    Quit commands are enqueued (not acted on directly) so any text typed
    before them is still processed in order by the main loop.
    """
    for line in sys.stdin:
        if stop_evt.is_set():
            break
        line = line.strip()
        if not line:
            continue
        text_q.put(line)
        if line.lower() in QUIT_TOKENS:
            break


def handle_turn(brain, tts, source, text, spk_target, set_busy):
    """Send one utterance to the agent, print the dialog, speak the reply."""
    tag = f"{DIM}(голос){RESET}" if source == "voice" else f"{DIM}(текст){RESET}"
    print(f"\n{CYAN}Вы{RESET} {tag}: {highlight_keyword(text)}", flush=True)

    set_busy(True)
    try:
        reply, reasoning, err = brain.ask(text)
        if err:
            print(f"{YELLOW}[agent error]{RESET} {err}", flush=True)
        if reasoning:
            print(f"{DIM}💭 {reasoning}{RESET}", flush=True)
        if not reply:
            reply = "Извините, я не смог ответить."
        print(f"{YELLOW}Джарвис{RESET}: {reply}", flush=True)

        result = tts.generate(reply, sid=0, speed=1.0)
        import numpy as np
        samples = np.array(result.samples, dtype=np.float32)
        play_via_pipewire(samples, result.sample_rate, target=spk_target)
    except Exception as e:
        print(f"{YELLOW}[playback/agent error]{RESET} {e}", flush=True)
    finally:
        set_busy(False)


def main():
    ap = argparse.ArgumentParser(description="Voice agent: mic/typed → Hermes → speaker")
    ap.add_argument("--stt-model", required=True)
    ap.add_argument("--tts-model", required=True)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--mic-device", default=None)
    ap.add_argument("--spk-target", default=None)
    ap.add_argument("--backend", choices=["hermes", "direct"], default="hermes")
    ap.add_argument("--agent-mode", choices=["minimal", "full"], default="minimal",
                    help="Hermes capability level (ignored for --backend direct)")
    ap.add_argument("--sidecar", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "hermes_sidecar.py"))
    ap.add_argument("--system-python", default="python3",
                    help="Interpreter that has Hermes installed (system python3)")
    args = ap.parse_args()

    mic_device = args.mic_device
    if mic_device is None:
        mic_device = find_usb_mic()
        if mic_device is not None:
            print(f"Mic: {sd.query_devices(mic_device)['name']} (idx {mic_device}, "
                  f"{CAPTURE_RATE} Hz → {STT_RATE} Hz)")

    print("Loading STT recognizer...", flush=True)
    recognizer = build_recognizer(args.stt_model, args.threads)
    print("Loading TTS engine...", flush=True)
    tts = build_tts(args.tts_model, max(1, args.threads // 2))

    print(f"Starting Hermes brain (backend={args.backend}, mode={args.agent_mode})...", flush=True)
    brain = Brain(args.sidecar, args.backend, args.agent_mode, args.system_python)

    print(f"\nReady. Говорите в микрофон или печатайте команду и жмите Enter "
          f"({DIM}/quit — выход{RESET}).\n", flush=True)

    audio_q: queue.Queue = queue.Queue()
    text_q: queue.Queue = queue.Queue()
    stop_evt = threading.Event()
    busy = {"flag": False}

    def set_busy(v):
        busy["flag"] = v

    def mic_callback(indata, frames, time_info, status):
        if status:
            print(f"[mic] {status}", flush=True)
        if not busy["flag"]:
            audio_q.put(indata[::DECIMATE, 0].copy())

    reader = threading.Thread(target=stdin_reader, args=(text_q, stop_evt), daemon=True)
    reader.start()

    stream = recognizer.create_stream()

    try:
        with sd.InputStream(
            samplerate=CAPTURE_RATE, channels=1, dtype="float32",
            blocksize=CAPTURE_BLOCK, device=mic_device, callback=mic_callback,
        ):
            while not stop_evt.is_set():
                # 1) Typed commands take priority.
                try:
                    typed = text_q.get_nowait()
                    if typed.lower() in QUIT_TOKENS:
                        stop_evt.set()
                        break
                    handle_turn(brain, tts, "text", typed, args.spk_target, set_busy)
                    while not audio_q.empty():
                        audio_q.get_nowait()
                    continue
                except queue.Empty:
                    pass

                # 2) Microphone audio → STT.
                try:
                    chunk = audio_q.get(timeout=0.3)
                except queue.Empty:
                    continue

                stream.accept_waveform(STT_RATE, chunk)
                while recognizer.is_ready(stream):
                    recognizer.decode_stream(stream)

                _r = recognizer.get_result(stream)
                partial = (_r.text if hasattr(_r, "text") else _r).strip()
                if partial:
                    print(f"\r{DIM}[...] {highlight_keyword(partial)}{RESET}     ",
                          end="", flush=True)

                if recognizer.is_endpoint(stream):
                    text = partial
                    recognizer.reset(stream)
                    if text:
                        handle_turn(brain, tts, "voice", text, args.spk_target, set_busy)
                        while not audio_q.empty():
                            audio_q.get_nowait()

    except KeyboardInterrupt:
        pass
    finally:
        stop_evt.set()
        brain.close()
        print("\nBye.")


if __name__ == "__main__":
    main()
