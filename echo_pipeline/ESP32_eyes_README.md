# ESP32 Round LCD Eyes

Inspired by [esp32-eyes](https://github.com/playfultechnology/esp32-eyes) by playfultechnology — reimplemented with procedural LVGL rendering for a round GC9A01 display.

Animated expressive eyes on a 240×240 round LCD (GC9A01) driven by an ESP32-C3. Eyes respond to touch gestures and can be controlled remotely via UART commands.

## Features

- Procedurally rendered eyes using LVGL canvas primitives — no image assets
- 25 emotion presets (Normal, Happy, Sad, Angry, Surprised, …) with smooth 300 ms transitions
- Auto-blink every 3.5 s; touch-triggered blink on tap
- Touch-to-look: pupil tracks finger position on screen
- Swipe gestures cycle through emotion presets
- UART command interface over the built-in USB Serial/JTAG port

## UART Commands

Connect via any serial monitor at 115200 baud (the same port used for flashing):

| Key | Action |
|-----|--------|
| `1` | Continuous left ↔ right eye oscillation |
| `2` | Continuous up ↔ down eye oscillation |
| `0` | Stop oscillation, return to center |

## Hardware

| Component | Details |
|-----------|---------|
| MCU | ESP32-C3 |
| Display | GC9A01 — 240×240 round SPI LCD |
| Touch | CST816S — I2C capacitive touch |

### Pin Connections

| Signal | GPIO |
|--------|------|
| SPI SCLK | 6 |
| SPI MOSI | 7 |
| LCD CS | 10 |
| LCD DC | 2 |
| Backlight | 3 |
| I2C SCL (touch) | 5 |
| I2C SDA (touch) | 4 |

## Build & Flash

```bash
idf.py -p PORT build flash monitor
```

Requires ESP-IDF v5.3+.

## Project Structure

```
main/           — app entry point, LVGL task, UART console
ui/
  eye_animation.c  — animation state machine (blink, look-at, oscillation)
  eye_renderer.c   — geometric eye drawing on LVGL canvas
  eye_config.h     — 25 emotion preset configs
  ui.c             — canvas setup, touch/gesture event handlers
```
