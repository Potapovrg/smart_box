#!/usr/bin/env bash
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$APP_DIR/.venv"
STT_MODEL="$APP_DIR/models/sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"

if [ ! -d "$VENV" ]; then
    echo "ERROR: venv not found at $VENV — run ./install.sh first"
    exit 1
fi

# shellcheck disable=SC1091
source "$VENV/bin/activate"

exec python3 "$APP_DIR/xvf3800_stt.py" \
    --stt-model "$STT_MODEL" \
    --threads 4 \
    "$@"
