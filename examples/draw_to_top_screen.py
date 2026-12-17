#!/usr/bin/env python3
"""Example: how any third-party Raspberry Pi software can reuse Prokuon Top Screen.

Shows all 3 supported reuse interfaces:
  1. Native Wayland / X11 (when kernel DRM companion is installed):
       WAYLAND_DISPLAY=wayland-1 foot
       DISPLAY=:1 xclock
  2. Standard Linux framebuffer (/dev/fb_prokuon -> /dev/fb1, when DRM is active)
  3. Zero-root shared framebuffer (/run/user/<uid>/prokuon-screen.fb, works in
     BOTH Store SPI0.1 mode and DRM mode when top screen is in '共享帧缓冲复用' mode)
"""
from __future__ import annotations

import os
import time
import numpy as np
from PIL import Image, ImageDraw

W, H = 320, 240
FB_PATH = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "prokuon-screen.fb")


def draw_demo_frame(t: float) -> bytes:
    img = Image.new("RGB", (W, H), (14, 20, 34))
    d = ImageDraw.Draw(img)
    cx = int(160 + 90 * np.cos(t * 2.0))
    cy = int(120 + 60 * np.sin(t * 1.5))
    d.ellipse([cx - 24, cy - 24, cx + 24, cy + 24], fill=(64, 210, 150))
    d.text((16, 16), "Third-Party App -> Prokuon Top Screen", fill=(240, 244, 252))
    d.text((16, 36), f"Shared FB: {FB_PATH}", fill=(140, 180, 255))
    arr = np.asarray(img, dtype=np.uint16)
    rgb565 = ((arr[..., 0] & 0xF8) << 8) | ((arr[..., 1] & 0xFC) << 3) | (arr[..., 2] >> 3)
    return rgb565.astype("<u2").tobytes()


def main() -> None:
    print(f"Writing 5 seconds of 320x240 RGB565 animation to {FB_PATH} ...")
    t0 = time.time()
    while time.time() - t0 < 5.0:
        raw = draw_demo_frame(time.time() - t0)
        with open(FB_PATH, "wb") as f:
            f.write(raw)
        time.sleep(0.05)
    print("Done.")


if __name__ == "__main__":
    main()
