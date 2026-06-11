#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$HOME/echo_app/.venv"
MODEL_DIR="$HOME/echo_app/models"
STT_MODEL="$MODEL_DIR/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
TTS_MODEL="$MODEL_DIR/vits-piper-ru_RU-ruslan-medium"

if [ ! -d "$VENV" ]; then
    echo "ERROR: venv not found at $VENV — run setup_echo.sh first"
    exit 1
fi

source "$VENV/bin/activate"

# Reconnect JBL if not connected
BT_MAC="C8:2B:6B:67:0A:E0"
if ! bluetoothctl info "$BT_MAC" 2>/dev/null | grep -q "Connected: yes"; then
    echo "Connecting JBL TUNE125BT..."
    bluetoothctl connect "$BT_MAC" || echo "WARNING: BT connect failed, continuing anyway"
    sleep 2
fi

exec python3 "$APP_DIR/echo_pipeline.py" \
    --stt-model "$STT_MODEL" \
    --tts-model "$TTS_MODEL" \
    --threads 4 \
    "$@"
