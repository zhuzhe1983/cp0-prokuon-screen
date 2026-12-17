#!/bin/bash
set -euo pipefail
echo "Removing Prokuon ILI9341 kernel DRM companion and restoring /dev/spidev0.1..."
sudo systemctl disable --now prokuon-ili9341.service 2>/dev/null || true
sudo dtoverlay -r prokuon-ili9341 2>/dev/null || true
sudo rm -f \
    /etc/systemd/system/prokuon-ili9341.service \
    /usr/local/sbin/prokuon-ili9341-init.sh \
    /etc/udev/rules.d/99-prokuon-ili9341.rules \
    /boot/firmware/overlays/prokuon-ili9341.dtbo \
    /lib/firmware/prokuon,ili9341_lcd.bin
sudo systemctl daemon-reload
sudo udevadm control --reload-rules
ls -la /dev/spidev0.1 /dev/fb* 2>/dev/null || true
echo "Uninstalled cleanly."
