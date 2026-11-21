# Reviving the stock DWIN screen under Klipper (research, 2026-11-21)

Implementation: [README](../README.md). This is the research that led to the design.

## Hardware

- Panel: DWIN T5UIC1, 272×480, serial command protocol (`AA … CC 33 C3 3C` frames), 115200 baud by default.
- It hangs off the mainboard's 10-pin LCD header, so it can stay on its stock cable:
  - UART: **USART3, PB10 (TX) / PB11 (RX)**. Klipper's own `printer-creality-ender3-v2-2020.cfg` notes this too.
  - Encoder A/B: PB12 / PB15. Click: PB14. Beeper: PB13. Taken from Marlin `pins_CREALITY_V4.h` (`HAS_DWIN_E3V2`).
- Panel limits that matter:
  - 32 KiB of volatile SRAM (`0x31` writes it). `0x24` draws a JPEG straight from SRAM, which is how Marlin ProUI shows G-code thumbnails (`gcode_preview.cpp`).
  - Picture flash holds slots 0–15 (`0x33`, for boot art and icons).
  - The main UART baud is set in `T5UIC1.CFG` at offsets 0x08–0x09: `baud = 7,833,600 / divisor`. 460800 (divisor 17) is exact. Source: Petrel's `docs/t5uic1-reference.md`.

## What exists

| Project | How it works | State |
|---|---|---|
| [odwdinc/DWIN_T5UIC1_LCD](https://github.com/odwdinc/DWIN_T5UIC1_LCD) | Python on a Pi. You rewire the panel to the Pi's UART/GPIO. Polls Moonraker over HTTP with `requests` and uses `sleep`s. | Dead since 2021. Every later project grew out of it. |
| [jpcurti/ender3-v3-se-klipper-with-display](https://github.com/jpcurti/ender3-v3-se-klipper-with-display) | Klipper fork. An MCU `serial_bridge` passes the panel UART through the printer MCU, and a 4.5k-line `klippy/extras` UI runs **inside klippy**. The encoder uses Klipper `buttons`. No rewiring. | Active (2026-07). Built for the V3 SE: USART2, TJC panel. |
| [sezgynus/Petrel](https://github.com/sezgynus/Petrel) | Python service (about 39k lines) plus a native C broker. Talks to Moonraker over a WebSocket subscription. Has thumbnails, tune, bed mesh, a UI emulator and documentation of T5UIC1 quirks. | Very active (2026-11-20). Expects the panel wired to a **Pi's** UART/GPIO. |
| Klipper PR [#6444](https://github.com/Klipper3d/klipper/pull/6444) `serial_bridge` | The MCU UART bridge the jpcurti fork uses. | Not merged. Kevin wants the bridge exposed through the API server, with the screen in a **separate program**. |
| Desuuuu/klipper `t5uid1` | For the touch T5UID1 (CR-6 etc.), a different panel. | Stopped in 2023. |

Mainline Klipper (v0.14.0, `c9559fa`) has no DWIN or serial-bridge code. Its `display` stack only drives ST7920/HD44780/UC1701/SSD1306 framebuffers. That model (the host pushes pixel/glyph diffs) does not suit a command-driven panel like the T5UIC1.

## Constraints on the MCU route

- The host↔MCU link is 250000 baud, about 25 KB/s raw. Klipper messages max out at 64 bytes, so each bridge packet carries roughly 50 bytes of payload.
- The panel link is 115200 baud, about 11.5 KB/s. A status screen redraw is a few hundred bytes. A 230×180 baseline JPEG thumbnail is about 6–12 KB, which is about 1 s of wire time. Only send thumbnails when idle or at print start, and rate-limit while printing so step queues don't starve.
- The PR's bridge has no flow control back to the host, and its RX buffer is 192 B. We need credit/ack-based pacing so the 115200 side can't overrun.
- The F103 build has 20 KiB of RAM. The bridge's needs are tiny.

## Proposed design (what upstream asked for)

1. **MCU:** port `serial_bridge` to STM32F1 USART3 (PB10/PB11) and add TX credits. About 300 lines of C.
2. **klippy extra `dwin_bridge`** (small, no UI):
   - Owns the bridge and the encoder/click (`buttons.register_rotary_encoder`) and the beeper.
   - Exposes API-server endpoints `dwin/send` and `dwin/subscribe`, carrying RX bytes and key events.
3. **Renderer daemon on the Klipper host** (systemd):
   - Subscribes to `print_stats`, `virtual_sdcard`, `display_status`, heaters and toolhead.
   - Gets file metadata and estimates from Moonraker.
   - Diff-renders: only changed fields go over the wire.
   - Thumbnails: Moonraker's extracted PNG is re-encoded to a baseline JPEG at layout size, written to SRAM, then drawn with `0x24`.
   - Base the UI on Petrel's renderer, swapping its serial/GPIO transport for the API bridge, rather than on odwdinc.

Still to verify:
- MCU silicon (STM32F103 vs GD32F303; an HC32F460 board would need its own bridge port).
- Whether Petrel's input/transport layers are cleanly swappable.
- Whether raising the panel baud is worth it given the 250k host link.
