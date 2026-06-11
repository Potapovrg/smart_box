#!/usr/bin/env bash
# Launch the voice agent pipeline (STT → Hermes/DeepSeek → TTS).
#
# Usage:
#   ./run_agent.sh                       # Hermes, minimal mode (default)
#   ./run_agent.sh --agent-mode full     # Hermes with tools + memory
#   ./run_agent.sh --backend direct      # bypass Hermes, call DeepSeek directly
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$HOME/echo_app/.venv"
MODEL_DIR="$HOME/echo_app/models"
STT_MODEL="$MODEL_DIR/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
TTS_MODEL="$MODEL_DIR/vits-piper-ru_RU-ruslan-medium"

# Interpreter that has Hermes installed (the smart_box venv on this Pi).
SYSTEM_PYTHON="${SYSTEM_PYTHON:-/home/pi/smart_box/venv/bin/python3}"

# DeepSeek credentials/model: prefer ~/.hermes/.env, allow env override.
if [ -f "$HOME/.hermes/.env" ]; then
    set -a
    # shellcheck disable=SC1091
    source "$HOME/.hermes/.env"
    set +a
fi
export DEEPSEEK_MODEL="${DEEPSEEK_MODEL:-deepseek-v4-flash}"
export DEEPSEEK_BASE_URL="${DEEPSEEK_BASE_URL:-https://api.deepseek.com/v1}"

if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    echo "WARNING: DEEPSEEK_API_KEY not set (put it in ~/.hermes/.env)" >&2
fi

if [ ! -d "$VENV" ]; then
    echo "ERROR: venv not found at $VENV — run setup_echo.sh first" >&2
    exit 1
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"

# Reconnect JBL if needed.
BT_MAC="C8:2B:6B:67:0A:E0"
if ! bluetoothctl info "$BT_MAC" 2>/dev/null | grep -q "Connected: yes"; then
    echo "Connecting JBL TUNE125BT..."
    bluetoothctl connect "$BT_MAC" || echo "WARNING: BT connect failed, continuing"
    sleep 2
fi

exec python3 "$APP_DIR/agent_pipeline.py" \
    --stt-model "$STT_MODEL" \
    --tts-model "$TTS_MODEL" \
    --threads 4 \
    --system-python "$SYSTEM_PYTHON" \
    --sidecar "$APP_DIR/hermes_sidecar.py" \
    "$@"
