# klipper-dwin

The Creality Ender-3 V2's stock DWIN T5UIC1 screen and knob, brought back under [Klipper](https://www.klipper3d.org/). It runs over the existing LCD ribbon: no rewiring, no extra board, and the screen keeps working through the printer's own MCU.

![All screens](screenshots/sheet.png)

The screenshots are not mock-ups. They come from a byte-level emulator that decodes the exact packet stream the panel receives. Letterforms are Terminus at the panel's font-cell sizes, so the real panel's ROM font looks slightly different with the same metrics.

## Features

- **Print status:** G-code thumbnail, progress, layer, elapsed / remaining / ETA, temperatures, speed / flow / fan.
  - Remaining time blends the slicer estimate with file-position extrapolation.
  - While heating, the big number shows the heater furthest from its target.
- **Tune while printing:** speed, flow, nozzle / bed targets, fan, Z offset (baby-stepping), pause / resume, cancel with confirmation.
- **Home menu:**
  - print a file, with thumbnail and slicer details;
  - preheat PLA;
  - set nozzle and bed targets;
  - cool down;
  - your Klipper macros;
  - restart / firmware restart.
- **Manual motion:**
  - home all;
  - live X / Y / Z jogging, where every detent moves; push cycles 10 / 1 / 0.1 mm, and moves stay within the axis limits;
  - extrude (cold-extrusion guarded);
  - motors off.
- **Feedback on every action**, including Klipper's own errors in red (`MUST HOME AXIS FIRST`).
- **Works when things are broken.** The MCU draws its own *waiting for host* screen at power-on and an *MCU shutdown* screen from its shutdown path, even if the host is dead.
- **Fast.** A knob turn redraws immediately. A print-progress update is about 60–150 bytes, and screens are painted over each other rather than cleared, because the panel has no back buffer.

## Hardware

Tested on:
- Ender-3 V2 with the Creality 4.2.x board (STM32F103, USART3 PB10/PB11);
- Ender-3 S1 with the Creality V24S1_301F4 board (STM32F401, USART2 PA2/PA3);
- Klipper v0.14.0 (`c9559fa`), Moonraker, Python 3.12.

Notes for other boards:
- GD32F303 boards take the STM32F1 build.
- HC32F460 boards are **not** supported.
- The panel uses USART3 (PB10 / PB11) on 4.2.x / F1 boards, or USART2 (PA2 / PA3) on S1 / F4 boards. Both boards share the same knob pins: PB15 / PB12, with the push button on PB14.

## How it fits together

```mermaid
flowchart LR
    subgraph front["Printer front"]
        panel["<b>DWIN T5UIC1</b><br/>272×480 panel"]
        knob(["<b>Knob</b><br/>PB15 / PB12 / PB14"])
    end

    subgraph mcu["Printer MCU · STM32F103"]
        bridge["<b>dwin_bridge.c</b><br/>512 B ring + credits<br/>boot / shutdown screens"]
        buttons["Klipper buttons"]
    end

    subgraph host["Klipper host"]
        extra["<b>dwin_bridge.py</b><br/>klippy extra<br/>dwin/send · dwin/subscribe"]
        dwinui["<b>dwinui</b><br/>state → widgets → diff"]
        moonraker["<b>Moonraker</b><br/>files · thumbnails"]
    end

    panel <-->|"USART3<br/>115200 baud"| bridge
    knob --> buttons
    bridge <-->|"USB serial<br/>250000 baud"| extra
    buttons -->|"key events"| extra
    extra <-->|"klippy.sock"| dwinui
    moonraker -->|"HTTP"| dwinui
```

- **Firmware module** (`klipper/src/stm32/dwin_bridge.c`, about 1.7 KB of flash):
  - Passes bytes between the host and the panel.
  - The MCU hands out credits as its 512-byte TX ring drains, so the host can never overrun the 115200-baud panel.
  - Its commands work during an MCU shutdown, so the host can still draw a detailed error screen.
- **Klipper extra** (`klipper/klippy/extras/dwin_bridge.py`):
  - Owns the bridge and the knob.
  - Exposes `dwin/send`, `dwin/subscribe` and `dwin/status` on Klipper's API socket.
  - While printing, caps screen traffic at `print_rate` so it never competes with step data.
  - It draws nothing itself. This follows the direction Klipper's maintainers gave for display bridges: keep the UI in a separate program.
- **dwinui** (`host/`): a small Python service.
  - Subscribes to Klipper status and renders keyed widgets, re-encoding only what changed.
  - Thumbnails go to panel SRAM once, as baseline JPEGs, in pieces that never hold up a knob frame. After that they're redrawn with a 13-byte command.

## Install

Run everything on the Klipper host, as the user that runs Klipper, from a clone of this repo. Klipper is expected in `~/klipper` and its config in `~/printer_data`.

1. **Build and flash the firmware.**
   ```sh
   ./install.sh firmware
   ```
   This patches `~/klipper` (adding a Kconfig option and the module) and builds `out/klipper.bin` from [`config/ender3v2-firmware.config`](config/ender3v2-firmware.config) with `CONFIG_DWIN_BRIDGE=y`. To use your own config, set `FIRMWARE_CONFIG=path`.

   Flash it one of two ways:
   - **SD card:** copy `out/klipper.bin` to the card under a name the board hasn't flashed before, then power-cycle.
   - **Over USB, with the card left in the printer:**
     ```sh
     ./install.sh flash            # or: ./install.sh flash path/to/klipper.bin
     ```
     This uses Klipper's `scripts/flash-sdcard.sh` (board `creality-v4.2.2`, which also covers 4.2.7) and refuses to run mid-print. The Creality bootloader only checks the card at power-on, so **power-cycle afterwards**.

   After about 30 s the screen should show **WAITING FOR HOST**. That confirms the wiring and the bridge before anything else is installed.

2. **Add the section to `printer.cfg`**, but only after flashing. Older firmware lacks the commands, and Klipper will refuse to start.
   ```ini
   [dwin_bridge]
   #encoder_pins: ^PB15, ^PB12     # swap if the knob turns the wrong way
   #click_pin: ^!PB14
   #encoder_steps_per_detent: 4
   #print_rate: 3000               # bytes/s to the screen while printing
   ```
   Remove any `[display]` section that uses these pins.

3. **Install the extra and the service.**
   ```sh
   ./install.sh host
   sudo systemctl restart klipper   # FIRMWARE_RESTART alone keeps an old copy of the extra loaded
   ```
   Then run `FIRMWARE_RESTART`. The service runs as your user, from `~/dwinui-env`. [uv](https://docs.astral.sh/uv/) is installed if missing, and it fetches Python 3.12 if the system Python is older than 3.11.

### Updating

- **After a Klipper update:** re-run `./install.sh firmware` and reflash. The MCU and host must match anyway.
- **After changing `dwin_bridge.py`:** restart the `klipper` service, as in step 3.
- **Moonraker's update manager** will report `~/klipper` as dirty. The patch causes that, and so does the extra's symlink on its own.

## Using it

Turn to move, push to choose, hold (0.6 s) to go back.

- Menus return to the status screen after 60 s idle.
- The backlight dims after 10 minutes idle when not printing. The first touch only wakes it.

## Develop without a printer

```sh
cd host
uv run pytest                                      # protocol, renderer, UI, motion; every screen-to-screen change
uv run python tools/screenshots.py ../screenshots  # regenerate the images above
uv run dwinui --moonraker http://printer.local:7125 --emulate /tmp/dwin   # live state → /tmp/dwin/live.png
```

In `--emulate` mode, typing `j` / `k` + Enter turns the knob, a bare Enter pushes, and `l` holds.

The MCU's fallback screens are generated from Python. After changing `dwinui/fallback.py`, regenerate the header (a test fails if it drifts):

```sh
uv run python -m dwinui.fallback > ../klipper/src/stm32/dwin_fallback.h
```

[`docs/research.md`](docs/research.md) covers the panel protocol, the existing projects, and why the design looks the way it does.

## Credits

- Panel protocol details: Marlin's `lcd/dwin/common/dwin_api.cpp`, and the T5UIC1 reference notes in [Petrel](https://github.com/sezgynus/Petrel).
- Earlier Klipper work on this panel: [odwdinc/DWIN_T5UIC1_LCD](https://github.com/odwdinc/DWIN_T5UIC1_LCD), [jpcurti/ender3-v3-se-klipper-with-display](https://github.com/jpcurti/ender3-v3-se-klipper-with-display), and Klipper PR [#6444](https://github.com/Klipper3d/klipper/pull/6444) (`serial_bridge`).

## License

[GPLv3](LICENSE), the same license as Klipper, which the firmware module and the extra are built into.
