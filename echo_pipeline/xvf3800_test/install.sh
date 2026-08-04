#!/usr/bin/env bash
# Setup script for the XVF3800 mic array test app.
# Creates ./.venv, installs sherpa-onnx/sounddevice/pyusb, downloads the
# Russian STT model, and installs a udev rule so the (already `plugdev`)
# user can talk to the mic array's USB control interface without sudo.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$APP_DIR/.venv"
MODEL_DIR="$APP_DIR/models"

STT_NAME="sherpa-onnx-streaming-zipformer-small-ru-vosk-int8-2025-08-16"
STT_URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/${STT_NAME}.tar.bz2"

VID="2886"
PID="001a"
UDEV_RULE="/etc/udev/rules.d/99-xvf3800.rules"

echo "==> Checking for the XVF3800 (VID:PID $VID:$PID)..."
if ! lsusb -d "${VID}:${PID}" >/dev/null 2>&1; then
    echo "WARNING: device not found via lsusb — plug it in before running the app."
fi

echo "==> Installing system packages (python3-venv, python3-pip)..."
sudo apt-get update -qq
sudo apt-get install -y python3.12-venv python3-pip

echo "==> Creating Python venv at $VENV..."
python3 -m venv "$VENV"
# shellcheck disable=SC1091
source "$VENV/bin/activate"

echo "==> Installing Python packages..."
pip install --upgrade pip
pip install sherpa-onnx sounddevice numpy pyusb libusb-package

echo "==> Downloading STT model (~70 MB)..."
mkdir -p "$MODEL_DIR"
if [ ! -d "$MODEL_DIR/$STT_NAME" ]; then
    wget -c --tries=3 --timeout=60 -O "/tmp/${STT_NAME}.tar.bz2" "$STT_URL"
    tar xjf "/tmp/${STT_NAME}.tar.bz2" -C "$MODEL_DIR"
    rm -f "/tmp/${STT_NAME}.tar.bz2"
    echo "   STT model ready: $MODEL_DIR/$STT_NAME"
else
    echo "   STT model already present."
fi

echo "==> Installing udev rule ($UDEV_RULE) for USB control access..."
sudo tee "$UDEV_RULE" >/dev/null <<EOF
SUBSYSTEM=="usb", ATTR{idVendor}=="${VID}", ATTR{idProduct}=="${PID}", GROUP="plugdev", MODE="0660"
EOF
sudo udevadm control --reload-rules
sudo udevadm trigger

echo ""
echo "==> Verifying..."
lsusb -d "${VID}:${PID}" || echo "   (still not seen — check the cable/port)"
arecord -l 2>/dev/null | grep -i "xvf3800\|Array" || echo "   (audio card not seen yet — try replugging)"

echo ""
echo "==> Done! Run the app with:"
echo "   ./run.sh"
echo "   (or, without the LED ring: ./run.sh --no-leds)"
