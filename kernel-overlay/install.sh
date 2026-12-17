#!/bin/bash
set -euo pipefail
# Optional companion installer: enables Prokuon ILI9341 as a native Linux DRM/KMS
# + /dev/fb1 + Wayland (labwc) standard Raspberry Pi extended display at 30 Hz.
# NOTE: This companion is NOT bundled inside the CardputerZero App Store .deb so
# the Store package stays 100% non-root compliant.

DIR="$(cd "$(dirname "$0")" && pwd)"
STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP_DIR="/var/backups/prokuon-ili9341-$STAMP"

echo "[1/5] Backing up existing files (if any) to $BACKUP_DIR..."
sudo mkdir -p "$BACKUP_DIR"
for f in \
    /lib/firmware/prokuon,ili9341_lcd.bin \
    /boot/firmware/overlays/prokuon-ili9341.dtbo \
    /usr/local/sbin/prokuon-ili9341-init.sh \
    /etc/systemd/system/prokuon-ili9341.service \
    /etc/udev/rules.d/99-prokuon-ili9341.rules; do
    [ -e "$f" ] && sudo cp -a "$f" "$BACKUP_DIR/" || true
done

echo "[2/5] Building MIPI DBI init firmware and Device Tree Overlay..."
sudo python3 "$DIR/build_firmware.py" /lib/firmware/prokuon,ili9341_lcd.bin
sudo dtc -@ -I dts -O dtb -o /boot/firmware/overlays/prokuon-ili9341.dtbo "$DIR/prokuon-ili9341.dts"

echo "[3/5] Installing udev symlinks and boot-order-safe loader service..."
sudo install -m 0644 "$DIR/99-prokuon-ili9341.rules" /etc/udev/rules.d/99-prokuon-ili9341.rules
sudo install -m 0755 "$DIR/prokuon-ili9341-init.sh" /usr/local/sbin/prokuon-ili9341-init.sh
sudo install -m 0644 "$DIR/prokuon-ili9341.service" /etc/systemd/system/prokuon-ili9341.service

echo "[4/5] Reloading udev and enabling systemd service..."
sudo udevadm control --reload-rules
sudo systemctl daemon-reload
sudo systemctl enable prokuon-ili9341.service

echo "[5/5] Activating Prokuon ILI9341 standard display now..."
sudo dtoverlay -r prokuon-ili9341 2>/dev/null || true
sleep 0.3
sudo /usr/local/sbin/prokuon-ili9341-init.sh
sleep 1.0
sudo udevadm trigger --subsystem-match=drm --subsystem-match=graphics

echo "=== Verification ==="
ls -la /dev/fb* /dev/dri/prokuon-ext /sys/class/backlight/prokuon_backlight 2>/dev/null || true
cat /proc/fb
echo "Done! Prokuon ILI9341 is now active as a standard Raspberry Pi extended display."
