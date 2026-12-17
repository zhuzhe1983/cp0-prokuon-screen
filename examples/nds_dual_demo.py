#!/usr/bin/env python3
"""Interactive NDS-style dual-screen collaboration demo for CardputerZero + Prokuon 2.8".

- Top Screen (320x240, exact 4:3 NDS aspect ratio): Live game viewport.
- Bottom Screen (320x170): Synchronized tactical radar map, HP/score HUD, controls.
- Works automatically via DualScreenSession cooperative lease!
"""
from __future__ import annotations

import math
import time
from PIL import Image, ImageDraw

from prokuon_dual import DualScreenSession, TOP_W, TOP_H, BOT_W, BOT_H


def render_top_game(t: float) -> Image.Image:
    img = Image.new("RGB", (TOP_W, TOP_H), (10, 14, 26))
    d = ImageDraw.Draw(img)
    # Horizon grid
    for y in range(120, TOP_H, 18):
        d.line([(0, y), (TOP_W, y)], fill=(24, 52, 86))
    for i in range(-6, 7):
        d.line([(160 + i * 16, 120), (160 + i * 52, TOP_H)], fill=(24, 52, 86))
    # Moving spaceship target
    sx = int(160 + 95 * math.sin(t * 1.4))
    sy = int(95 + 32 * math.cos(t * 2.1))
    d.polygon([(sx, sy - 16), (sx - 20, sy + 12), (sx + 20, sy + 12)], fill=(56, 200, 255), outline=(255, 255, 255))
    d.text((12, 10), "NDS TOP SCREEN (320x240 4:3)", fill=(72, 224, 136))
    d.text((12, 26), f"POS: ({sx:03d}, {sy:03d})  SCORE: {int(t * 120):05d}", fill=(240, 244, 252))
    return img


def render_bottom_hud(t: float) -> Image.Image:
    img = Image.new("RGB", (BOT_W, BOT_H), (16, 20, 32))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, BOT_W - 1, 22], fill=(24, 34, 54))
    d.text((10, 5), "NDS BOTTOM HUD / MAP (320x170)", fill=(250, 190, 56))
    # Synchronized mini radar
    d.rounded_rectangle([12, 30, 146, 156], radius=6, fill=(10, 26, 22), outline=(72, 224, 136))
    rx = int(79 + 45 * math.sin(t * 1.4))
    ry = int(93 + 35 * math.cos(t * 2.1))
    d.ellipse([rx - 5, ry - 5, rx + 5, ry + 5], fill=(56, 200, 255))
    d.line([(79, 32), (79, 154)], fill=(24, 72, 56))
    d.line([(14, 93), (144, 93)], fill=(24, 72, 56))
    # Status bars
    d.text((160, 36), "SHIELD", fill=(200, 212, 232))
    d.rounded_rectangle([160, 52, 304, 66], radius=4, fill=(34, 44, 64))
    d.rounded_rectangle([160, 52, 286, 66], radius=4, fill=(72, 224, 136))
    d.text((160, 78), "BOOST", fill=(200, 212, 232))
    bw = 160 + int(144 * (0.5 + 0.5 * math.sin(t * 2.5)))
    d.rounded_rectangle([160, 94, 304, 108], radius=4, fill=(34, 44, 64))
    d.rounded_rectangle([160, 94, bw, 108], radius=4, fill=(56, 178, 255))
    d.text((160, 126), "Hardware: Prokuon", fill=(176, 120, 255))
    d.text((160, 142), "Lease: prokuon-screen", fill=(146, 158, 180))
    return img


def main() -> None:
    print("Running 5-second NDS dual-screen collaboration demo...")
    with DualScreenSession("nds-dual-demo", mode="shared_fb") as dual:
        t0 = time.time()
        while time.time() - t0 < 5.0:
            dt = time.time() - t0
            dual.push_top_rgb(render_top_game(dt))
            dual.push_bottom_rgb(render_bottom_hud(dt))
            time.sleep(0.05)
    print("Demo finished; Prokuon daemon restored automatically.")


if __name__ == "__main__":
    main()
