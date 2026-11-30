#!/usr/bin/env bash
# Install the DWIN screen on the Klipper host. Run as the user that runs Klipper.
#   ./install.sh firmware   patch ~/klipper and build out/klipper.bin (flash it by SD card)
#   ./install.sh host       klippy extra + dwinui service (after the new firmware is flashed)
#   ./install.sh flash [bin] write firmware to the printer's SD card over USB and reflash (no card swap)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
KLIPPER="${KLIPPER:-$HOME/klipper}"

firmware() {
    cd "$KLIPPER"
    local patch="$HERE/klipper/kconfig-makefile.patch"
    if git apply --reverse --check "$patch" 2>/dev/null; then
        echo "Kconfig/Makefile already patched"
    else
        git apply "$patch"  # fails loudly if Klipper moved under the patch
    fi
    cp "$HERE/klipper/src/stm32/dwin_bridge.c" "$HERE/klipper/src/stm32/dwin_fallback.h" src/stm32/
    cp "${FIRMWARE_CONFIG:-$HERE/config/ender3v2-firmware.config}" .config
    echo 'CONFIG_DWIN_BRIDGE=y' >> .config
    make olddefconfig >/dev/null
    make -j"$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4)"
    grep -q 'dwin_send data' out/klipper.dict || { echo "Build lacks the DWIN bridge" >&2; exit 1; }
    echo "Built $KLIPPER/out/klipper.bin - copy to SD as a new name (e.g. klipper-dwin-$(date +%Y%m%d).bin)."
}

host() {
    ln -sf "$HERE/klipper/klippy/extras/dwin_bridge.py" "$KLIPPER/klippy/extras/dwin_bridge.py"
    command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | sh
    export PATH="$HOME/.local/bin:$PATH"
    # dwinui needs 3.11+; uv fetches a managed interpreter if the system one is older.
    uv venv --allow-existing --python 3.12 "$HOME/dwinui-env"
    uv pip install --python "$HOME/dwinui-env" "$HERE/host"
    sed -e "s|@USER@|$USER|g" -e "s|@HOME@|$HOME|g" "$HERE/dwinui.service.in" \
        | sudo tee /etc/systemd/system/dwinui.service >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable --now dwinui.service
    grep -q '^\[dwin_bridge\]' "$HOME/printer_data/config/printer.cfg" \
        || echo "Add the [dwin_bridge] section (see README) to printer.cfg, then FIRMWARE_RESTART."
}

flash() {
    local bin="${1:-$KLIPPER/out/klipper.bin}"
    local serial board="${BOARD:-creality-v4.2.2}"  # 4.2.7 uses the same definition
    serial="$(sed -n 's/^serial: *//p' "$HOME/printer_data/config/printer.cfg" | head -1)"
    state="$(curl -s localhost:7125/printer/objects/query?print_stats=state | grep -o '"state": *"[a-z]*"' || true)"
    case "$state" in *printing*|*paused*) echo "Printer is busy ($state); not flashing."; exit 1 ;; esac
    sudo systemctl stop klipper
    trap 'sudo systemctl start klipper' EXIT
    # Klipper's own firmware writes the file to the SD card, then the Creality
    # bootloader flashes it on reset. The card must be in the printer.
    "$KLIPPER/scripts/flash-sdcard.sh" -f "$bin" "$serial" "$board"
}

case "${1:-}" in
    firmware) firmware ;;
    host) host ;;
    flash) flash "${2:-}" ;;
    *) sed -n 2,5p "$0"; exit 1 ;;
esac
