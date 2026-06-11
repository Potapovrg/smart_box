#!/usr/bin/env bash
# Setup script for the speech echo pipeline on Raspberry Pi.
# Creates ~/echo_app/ with venv, installs sherpa-onnx, and downloads both models.
set -euo pipefail

APP_DIR="$HOME/echo_app"
MODEL_DIR="$APP_DIR/models"

STT_NAME="sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
STT_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${STT_NAME}.tar.bz2"

TTS_NAME="vits-piper-ru_RU-ruslan-medium"
TTS_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/${TTS_NAME}.tar.bz2"

echo "==> Creating app directory: $APP_DIR"
mkdir -p "$MODEL_DIR"

echo "==> Creating Python venv..."
python3 -m venv "$APP_DIR/.venv"
# shellcheck disable=SC1091
source "$APP_DIR/.venv/bin/activate"

echo "==> Installing Python packages..."
pip install --upgrade pip
pip install sherpa-onnx sounddevice numpy

echo "==> Downloading STT model (~70 MB)..."
if [ ! -d "$MODEL_DIR/$STT_NAME" ]; then
    wget -c --tries=3 --timeout=60 -O "/tmp/${STT_NAME}.tar.bz2" "$STT_URL"
    tar xjf "/tmp/${STT_NAME}.tar.bz2" -C "$MODEL_DIR"
    rm -f "/tmp/${STT_NAME}.tar.bz2"
    echo "   STT model ready: $MODEL_DIR/$STT_NAME"
else
    echo "   STT model already present."
fi

echo "==> Downloading TTS model (~70 MB)..."
if [ ! -d "$MODEL_DIR/$TTS_NAME" ]; then
    wget -c --tries=3 --timeout=60 -O "/tmp/${TTS_NAME}.tar.bz2" "$TTS_URL"
    tar xjf "/tmp/${TTS_NAME}.tar.bz2" -C "$MODEL_DIR"
    rm -f "/tmp/${TTS_NAME}.tar.bz2"
    echo "   TTS model ready: $MODEL_DIR/$TTS_NAME"
else
    echo "   TTS model already present."
fi

echo ""
echo "==> Done! Run the echo app with:"
echo "   source $APP_DIR/.venv/bin/activate"
echo "   python3 $APP_DIR/echo_pipeline.py \\"
echo "       --stt-model $MODEL_DIR/$STT_NAME \\"
echo "       --tts-model $MODEL_DIR/$TTS_NAME"
