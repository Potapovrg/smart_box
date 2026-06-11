#!/usr/bin/env python3
"""Hermes brain sidecar — runs under the SYSTEM python3 (where Hermes is installed).

Protocol (newline-delimited JSON over stdin/stdout):
  stdin  : {"text": "<user utterance>"}        one request per line
  stdout : {"ready": true}                      emitted once after init
           {"response": "<reply>", "error": null}   one reply per request
All diagnostics go to stderr so stdout stays a clean JSON channel.

Backends:
  --backend hermes  : use Hermes AIAgent (default).  --mode minimal|full
  --backend direct  : call DeepSeek directly via the openai client (fallback,
                      no Hermes — useful for testing the audio loop).
"""

import argparse
import inspect
import json
import os
import sys

VOICE_SYSTEM_PROMPT = (
    "Ты — голосовой ассистент по имени Джарвис. "
    "Отвечай очень кратко, одним-двумя предложениями, простым разговорным русским языком. "
    "Не используй списки, заголовки, разметку, эмодзи, ссылки и спецсимволы — "
    "твой ответ будет озвучен синтезатором речи и должен звучать естественно вслух."
)

MODEL = os.environ.get("DEEPSEEK_MODEL", "deepseek-v4-flash")
BASE_URL = os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
API_KEY = os.environ.get("DEEPSEEK_API_KEY", "")


def log(*a):
    print("[sidecar]", *a, file=sys.stderr, flush=True)


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


# --------------------------------------------------------------------------- #
# Backend: direct DeepSeek via openai client
# --------------------------------------------------------------------------- #
class DirectBackend:
    def __init__(self):
        from openai import OpenAI
        self.client = OpenAI(api_key=API_KEY, base_url=BASE_URL)
        self.history = []  # list of {"role","content"}

    def ask(self, text):
        msgs = [{"role": "system", "content": VOICE_SYSTEM_PROMPT}]
        msgs += self.history[-10:]
        msgs.append({"role": "user", "content": text})
        resp = self.client.chat.completions.create(
            model=MODEL, messages=msgs, max_tokens=512,
        )
        msg = resp.choices[0].message
        reply = (msg.content or "").strip()
        reasoning = (getattr(msg, "reasoning_content", "") or "").strip()
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": reply})
        return reply, reasoning


# --------------------------------------------------------------------------- #
# Backend: Hermes AIAgent
# --------------------------------------------------------------------------- #
class HermesBackend:
    def __init__(self, mode):
        # Allow an explicit Hermes source path on sys.path if needed.
        extra = os.environ.get("HERMES_PATH")
        if extra and extra not in sys.path:
            sys.path.insert(0, extra)

        from run_agent import AIAgent  # noqa: E402

        self.mode = mode
        self.history = []

        wanted = dict(
            base_url=BASE_URL,
            api_key=API_KEY or None,
            provider="deepseek",
            model=MODEL,
            quiet_mode=True,
            verbose_logging=False,
        )
        if mode == "minimal":
            wanted.update(
                enabled_toolsets=[],
                disabled_toolsets=["all"],
                skip_memory=True,
                skip_context_files=True,
                load_soul_identity=False,
                max_iterations=1,
            )
        else:  # full
            wanted.update(
                skip_context_files=False,
                load_soul_identity=True,
                max_iterations=20,
            )

        # Pass only kwargs this AIAgent build actually accepts.
        sig = inspect.signature(AIAgent.__init__)
        kwargs = {k: v for k, v in wanted.items() if k in sig.parameters}
        log(f"AIAgent kwargs: {sorted(kwargs)}")
        self.agent = AIAgent(**kwargs)

        rc_sig = inspect.signature(self.agent.run_conversation)
        self._supports_history = "conversation_history" in rc_sig.parameters
        self._supports_sysmsg = "system_message" in rc_sig.parameters

    def _extract(self, result):
        if isinstance(result, dict):
            if result.get("final_response"):
                return str(result["final_response"]).strip()
            for m in reversed(result.get("messages", []) or []):
                if m.get("role") == "assistant" and m.get("content"):
                    return str(m["content"]).strip()
            return ""
        return str(result).strip()

    def ask(self, text):
        kwargs = {"user_message": text}
        if self._supports_sysmsg:
            kwargs["system_message"] = VOICE_SYSTEM_PROMPT
        if self._supports_history and self.mode == "minimal":
            kwargs["conversation_history"] = self.history[-10:]

        result = self.agent.run_conversation(**kwargs)
        reply = self._extract(result)
        reasoning = ""
        if isinstance(result, dict):
            reasoning = (result.get("last_reasoning") or "").strip()

        if self.mode == "minimal":
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": reply})
        return reply, reasoning


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["hermes", "direct"], default="hermes")
    ap.add_argument("--mode", choices=["minimal", "full"], default="minimal")
    args = ap.parse_args()

    if not API_KEY:
        log("WARNING: DEEPSEEK_API_KEY is empty in environment")

    try:
        if args.backend == "direct":
            backend = DirectBackend()
        else:
            backend = HermesBackend(args.mode)
        log(f"backend={args.backend} mode={args.mode} model={MODEL} ready")
    except Exception as e:
        emit({"ready": False, "error": f"init failed: {e!r}"})
        log(f"INIT FAILED: {e!r}")
        raise

    emit({"ready": True})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            text = (req.get("text") or "").strip()
            if not text:
                emit({"response": "", "error": "empty text"})
                continue
            reply, reasoning = backend.ask(text)
            emit({"response": reply, "reasoning": reasoning, "error": None})
        except Exception as e:
            log(f"request error: {e!r}")
            emit({"response": "", "reasoning": "", "error": repr(e)})


if __name__ == "__main__":
    main()
