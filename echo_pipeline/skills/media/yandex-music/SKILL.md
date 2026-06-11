---
name: yandex-music
description: "Play music from Yandex Music via voice commands on Raspberry Pi. Trigger: 'Включи <artist/track>'."
version: 1.0.0
platforms: [linux]
tags: [yandex-music, music, voice, raspberry-pi, audio, vlc]
---

# Yandex Music Voice Player

Voice-controlled Yandex Music playback on Raspberry Pi with JBL Bluetooth speaker.
Says "Включи <название>" into the microphone and the track plays instantly.

## Trigger Words

Any of these Russian trigger words followed by an artist or track name:

| Trigger | Example |
|---------|---------|
| включи  | Включи Imagine Dragons |
| включай | Включай Король и Шут |
| поставь | Поставь Цой спокойная ночь |
| запусти | Запусти радио джаз |
| сыграй  | Сыграй что-нибудь из 80х |

## Architecture

```
Microphone → STT (sherpa-onnx) → agent_pipeline.py
                                    ↓
                            MUSIC_PATTERN match?
                           /         \
                         YES          NO
                          ↓            ↓
              yandex_music_player.py   LLM (Hermes/DeepSeek)
                    ↓                       ↓
              Yandex Music API         TTS response
                    ↓
              cvlc (VLC headless) → JBL speaker
```

## Files

| File | Purpose |
|------|---------|
| `echo_app/yandex_music_player.py` | Standalone search + play via VLC |
| `echo_app/agent_pipeline.py` | Voice pipeline with music command routing |
| `echo_app/yandex_api.md` | Yandex Music API reference |

## Authentication (one-time)

First run requires OAuth device flow — no browser needed on Pi:

```bash
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --auth
```

1. The script prints a URL and code
2. Open the URL on your phone/PC
3. Enter the code
4. Confirm on Yandex page
5. Token saved to `~/.ym_token.json` (permission 0600)

Verify:

```bash
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --status
```

Re-authenticate (token expired / new account):

```bash
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --auth
```

## Standalone Usage

```bash
# Play best match
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py "Imagine Dragons Believer"

# List top 5 results (no playback)
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --list --top 5 "Кино"

# Check auth status
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --status
```

Output is line-delimited JSON on stdout:
```json
{"ok": true, "track": "Believer", "artist": "Imagine Dragons", "action": "playing"}
```

## Voice Pipeline Integration

`agent_pipeline.py` detects `MUSIC_KEYWORDS` at the start of any utterance and routes directly to the player — no LLM call. The player is launched as a background process; TTS confirmation speaks immediately while music starts.

The keywords are defined in the `MUSIC_PATTERN` regex and matched case-insensitively.

If the player fails (no auth, search error, network), the pipeline falls through to the normal LLM path for a graceful error response.

## Playback Control (Planned)

```bash
# Stop current playback
pkill -f "cvlc.*--play-and-exit"

# Volume control
XDG_RUNTIME_DIR=/run/user/1000 wpctl set-volume @DEFAULT_SINK@ 0.8
```

## Troubleshooting

### "Не удалось получить ссылку"
Token expired. Re-auth:
```bash
/usr/bin/python3 /home/pi/echo_app/yandex_music_player.py --auth
```

### No sound / wrong device
Check PipeWire routing:
```bash
XDG_RUNTIME_DIR=/run/user/1000 wpctl status
```
Ensure JBL sink is default.

### yandex-music not found
Install system-wide (Debian 13 PEP 668):
```bash
pip install --break-system-packages yandex-music
```

### Player hangs / timeout
First auth blocks until you confirm on another device. Check `~/.ym_token.json` exists with valid content.

## Dependencies

| Package | Install |
|---------|---------|
| yandex-music 3.0.0+ | `pip install --break-system-packages yandex-music` |
| cvlc (VLC) | `apt install vlc` |
| PipeWire | Pre-installed on Debian 13 |

## Known Limitations

- Direct links expire after ~1 hour — re-fetched on each play
- Token expires ~1 year — re-auth when needed
- No playlist/album support yet (only single track search)
- No playback queue (one track at a time)
- Region-locked tracks may fail
- 30s preview without Yandex Plus subscription
