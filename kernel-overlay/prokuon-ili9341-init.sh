#!/bin/sh
# Boot-order-safe loader for Prokuon ILI9341 standard Raspberry Pi DRM display.
# Ensures internal ST7789V LCD claims /dev/fb0 first and ext_5v_out is powered
# before probing spi0.1 as /dev/fb1 + /dev/dri/card2 + Wayland SPI-* output.
set -eu

# 1. Wait for internal LCD (/dev/fb_lcd) and M5IOE1 ext_5v_out LED interface
i=0
while [ $i -lt 60 ]; do
    if [ -e /dev/fb_lcd ] && [ -e /sys/class/leds/ext_5v_out/brightness ]; then
        break
    fi
    sleep 0.5
    i=$((i + 1))
done

# 2. Power on 5V OUT rail for the 14-pin EXT expansion header
if [ -w /sys/class/leds/ext_5v_out/brightness ]; then
    echo 1 > /sys/class/leds/ext_5v_out/brightness
    sleep 0.2
fi

# 3. Compact memory so order-6 DMA framebuffer allocation succeeds reliably on 512MB CM0
if [ -w /proc/sys/vm/compact_memory ]; then
    echo 1 > /proc/sys/vm/compact_memory 2>/dev/null || true
fi

# 4. Dynamically load prokuon-ili9341 overlay if not already loaded
if ! /usr/bin/dtoverlay -l 2>/dev/null | grep -q 'prokuon-ili9341'; then
    /usr/bin/dtoverlay /boot/firmware/overlays/prokuon-ili9341.dtbo
fi
