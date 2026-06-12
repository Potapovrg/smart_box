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
import re
import subprocess
import sys
import threading
import time

import numpy as np
import sounddevice as sd

from eyes import EyesController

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
GREEN_BOLD = "\033[1;32m"
DIM = "\033[2m"

# --- Yandex Music voice routing -------------------------------------------- #
# "Включи <artist/track>" and synonyms route straight to the player (no LLM).
MUSIC_TRIGGERS = ("включи", "включай", "поставь", "запусти", "сыграй")
MUSIC_PATTERN = re.compile(
    r"^\s*(?:" + "|".join(MUSIC_TRIGGERS) + r")\b[\s,]*(.+)$", re.IGNORECASE
)
# Stop playback (full utterance / typed): "стоп", "останови", "выключи музыку"…
STOP_PATTERN = re.compile(
    r"^\s*(?:стоп|останови(?:сь|ть)?|выключи\s+музык\w*|хватит)\b", re.IGNORECASE
)
# Stop word anywhere in a partial transcript — used to interrupt music fast,
# without waiting for end-of-utterance silence detection.
STOP_WORD_RE = re.compile(r"\b(?:стоп|останови|хватит|выключи)\b", re.IGNORECASE)
YM_TOKEN_FILE = os.path.expanduser("~/.ym_token.json")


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


def speak(tts, text, spk_target):
    """Synthesise text and play it on the speaker (blocking)."""
    result = tts.generate(text, sid=0, speed=1.0)
    samples = np.array(result.samples, dtype=np.float32)
    play_via_pipewire(samples, result.sample_rate, target=spk_target)


def print_user(source, text):
    tag = f"{DIM}(голос){RESET}" if source == "voice" else f"{DIM}(текст){RESET}"
    print(f"\n{CYAN}Вы{RESET} {tag}: {highlight_keyword(text)}", flush=True)


def handle_turn(brain, tts, source, text, spk_target, set_busy, set_phase):
    """Send one utterance to the agent, print the dialog, speak the reply."""
    print_user(source, text)
    set_busy(True)
    set_phase("thinking")  # counterclockwise while the LLM works
    try:
        reply, reasoning, err = brain.ask(text)
        if err:
            print(f"{YELLOW}[agent error]{RESET} {err}", flush=True)
        if reasoning:
            print(f"{DIM}💭 {reasoning}{RESET}", flush=True)
        if not reply:
            reply = "Извините, я не смог ответить."
        print(f"{YELLOW}Джарвис{RESET}: {reply}", flush=True)
        set_phase("speaking")  # clockwise while speaking the answer
        speak(tts, reply, spk_target)
    except Exception as e:
        print(f"{YELLOW}[playback/agent error]{RESET} {e}", flush=True)
    finally:
        set_phase(None)
        set_busy(False)


def stop_music():
    """Kill any running VLC playback started by the music player.

    `cvlc` execs `vlc -I dummy ...`, so the live process is `vlc` — match on
    that (not `cvlc`) or playback never gets killed on command.
    """
    subprocess.run(["pkill", "-f", "vlc.*play-and-exit"], capture_output=True)


def _read_json_line(proc, timeout):
    """Read one line from proc.stdout with a timeout (None if it doesn't arrive)."""
    box = {}

    def reader():
        box["line"] = proc.stdout.readline()

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    t.join(timeout)
    return box.get("line")


def is_music_playing(state):
    """True if the background music player process is still alive."""
    p = state.get("proc")
    return p is not None and p.poll() is None


def handle_music(system_python, player_path, tts, source, text, query, spk_target, set_busy, set_phase, state):
    """Route "Включи <query>" to the Yandex Music player; speak a confirmation.

    The player runs in the background (music keeps playing after we return);
    we only wait for its first JSON event to know what's playing or why not.
    """
    print_user(source, text)
    preview_note = "" if os.path.exists(YM_TOKEN_FILE) else f" {DIM}(демо 30с — нет токена){RESET}"
    print(f"{GREEN_BOLD}♪ музыка:{RESET} {query}{preview_note}", flush=True)
    set_busy(True)
    set_phase("thinking")  # masked by the music state once playback starts (Q2)
    try:
        proc = subprocess.Popen(
            [system_python, player_path, query],
            stdout=subprocess.PIPE, stderr=None, text=True, env=os.environ.copy(),
        )
        state["proc"] = proc
        line = _read_json_line(proc, timeout=30)
        if not line:
            try:
                proc.terminate()
            except Exception:
                pass
            stop_music()
            msg = "Не удалось включить музыку, превышено время ожидания."
            print(f"{YELLOW}Джарвис{RESET}: {msg}", flush=True)
            set_phase("speaking")
            speak(tts, msg, spk_target)
            return

        data = json.loads(line)
        if data.get("ok") and data.get("action") == "playing":
            track = (data.get("track") or "").strip()
            artist = (data.get("artist") or "").strip()
            preview = bool(data.get("preview"))
            prefix = "Включаю демо, тридцать секунд: " if preview else "Включаю "
            msg = prefix + track + (f", {artist}" if artist else "")
            print(f"{YELLOW}Джарвис{RESET}: {msg}", flush=True)
            set_phase("speaking")
            speak(tts, msg, spk_target)
            # music keeps playing in the background process
        else:
            err = data.get("error") or "Не удалось включить музыку."
            print(f"{YELLOW}Джарвис{RESET}: {err}", flush=True)
            set_phase("speaking")
            speak(tts, err, spk_target)
    except Exception as e:
        print(f"{YELLOW}[music error]{RESET} {e}", flush=True)
    finally:
        set_phase(None)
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
    ap.add_argument("--player", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "yandex_music_player.py"),
                    help="Yandex Music player script (runs under --system-python)")
    ap.add_argument("--no-music", action="store_true", help="Disable Yandex Music routing")
    ap.add_argument("--system-python", default="python3",
                    help="Interpreter that has Hermes installed (system python3)")
    ap.add_argument("--eyes-port", default=None,
                    help="ESP32 eyes serial port (default: auto-detect)")
    ap.add_argument("--eyes-baud", type=int, default=115200, help="ESP32 eyes baud rate")
    ap.add_argument("--no-eyes", action="store_true", help="Disable the ESP32 eyes display")
    args = ap.parse_args()
    music_on = not args.no_music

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

    print(f"\nReady. Говорите в микрофон или печатайте команду и жмите Enter.", flush=True)
    if music_on:
        print(f"{DIM}  Музыка: «Включи <исполнитель/трек>», стоп — «Стоп».{RESET}", flush=True)
    print(f"{DIM}  Выход: /quit{RESET}\n", flush=True)

    audio_q: queue.Queue = queue.Queue()
    text_q: queue.Queue = queue.Queue()
    stop_evt = threading.Event()
    busy = {"flag": False}

    def set_busy(v):
        busy["flag"] = v

    music_state = {"proc": None}
    # User-speech activity, for the ESP32 eyes (horizontal while speaking).
    hear = {"active": False, "ts": 0.0}
    # Agent activity phase: None | "thinking" (CCW) | "speaking" (CW).
    agent_phase = {"v": None}

    def set_phase(p):
        agent_phase["v"] = p

    eyes = EyesController(port=args.eyes_port, baud=args.eyes_baud,
                          enabled=not args.no_eyes)

    def eyes_poller():
        """Map pipeline state to eye animation.

        Priority: user speaking > music > assistant speaking > thinking > idle.
        """
        while not stop_evt.is_set():
            speaking = hear["active"] and (time.monotonic() - hear["ts"] < 2.0)
            if speaking:
                eyes.set_state("listening")          # horizontal
            elif is_music_playing(music_state):
                eyes.set_state("music")              # vertical
            elif agent_phase["v"] == "speaking":
                eyes.set_state("speaking")           # clockwise
            elif agent_phase["v"] == "thinking":
                eyes.set_state("thinking")           # counterclockwise
            else:
                eyes.set_state("idle")               # center
            time.sleep(0.1)

    def do_stop(source, text, confirm=True):
        print_user(source, text)
        hear["active"] = False
        stop_music()
        music_state["proc"] = None
        print(f"{YELLOW}Джарвис{RESET}: Останавливаю.", flush=True)
        if confirm:
            set_busy(True)
            set_phase("speaking")  # clockwise while saying "Останавливаю." (music already gone)
            try:
                speak(tts, "Останавливаю.", args.spk_target)
            finally:
                set_phase(None)
                set_busy(False)

    def route(source, text):
        """Dispatch one utterance: stop music / play music / agent chat."""
        if music_on and STOP_PATTERN.match(text):
            do_stop(source, text)
            return
        if music_on:
            m = MUSIC_PATTERN.match(text)
            if m and m.group(1).strip():
                handle_music(args.system_python, args.player, tts, source, text,
                             m.group(1).strip(), args.spk_target, set_busy, set_phase, music_state)
                return
        handle_turn(brain, tts, source, text, args.spk_target, set_busy, set_phase)

    def mic_callback(indata, frames, time_info, status):
        if status:
            print(f"[mic] {status}", flush=True)
        if not busy["flag"]:
            audio_q.put(indata[::DECIMATE, 0].copy())

    reader = threading.Thread(target=stdin_reader, args=(text_q, stop_evt), daemon=True)
    reader.start()

    eyes_thread = threading.Thread(target=eyes_poller, daemon=True)
    eyes_thread.start()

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
                    route("text", typed)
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
                    hear["active"] = True
                    hear["ts"] = time.monotonic()
                    print(f"\r{DIM}[...] {highlight_keyword(partial)}{RESET}     ",
                          end="", flush=True)

                # Interrupt music as soon as a stop word appears in the partial,
                # without waiting for end-of-utterance silence detection.
                if music_on and partial and is_music_playing(music_state) \
                        and STOP_WORD_RE.search(partial):
                    recognizer.reset(stream)
                    do_stop("voice", "стоп")
                    while not audio_q.empty():
                        audio_q.get_nowait()
                    continue

                if recognizer.is_endpoint(stream):
                    text = partial
                    recognizer.reset(stream)
                    hear["active"] = False
                    if text:
                        route("voice", text)
                        while not audio_q.empty():
                            audio_q.get_nowait()

    except KeyboardInterrupt:
        pass
    finally:
        stop_evt.set()
        if music_on:
            stop_music()
        eyes.set_state("idle")
        eyes.close()
        brain.close()
        print("\nBye.")


if __name__ == "__main__":
    main()
