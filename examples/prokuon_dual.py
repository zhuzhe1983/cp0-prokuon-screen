"""Reusable CardputerZero + Prokuon 2.8" Dual-Screen Cooperative SDK.

Enables any emulator (NDS / melonDS / DeSmuME), media player (Emby StreamPlayer),
or custom dual-screen game to cleanly take over Prokuon's 320x240 top screen while
keeping CardputerZero's 320x170 bottom screen for controls/HUD/second screen.

Usage:
    from prokuon_dual import DualScreenSession

    with DualScreenSession("my-nds-game", mode="shared_fb") as dual:
        dual.push_top_rgb(top_pil_image)      # 320x240 -> Prokuon Top Screen
        dual.push_bottom_rgb(bot_pil_image)   # 320x170 -> Internal Bottom LCD
        # Or push a single vertical stacked NDS frame (e.g. 256x384):
        dual.push_stacked_dual(stacked_image)
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
from PIL import Image

TOP_W, TOP_H = 320, 240
BOT_W, BOT_H = 320, 170

LEASE_PATH = Path.home() / ".cache" / "prokuon-screen" / "lease.json"


def runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def shared_fb_path() -> str:
    return os.path.join(runtime_dir(), "prokuon-screen.fb")


def internal_fb_path() -> str:
    return "/dev/fb_lcd" if os.path.exists("/dev/fb_lcd") else "/dev/fb0"


def pil_to_rgb565le(img: Image.Image, size: tuple[int, int]) -> bytes:
    if img.size != size:
        img = img.resize(size, Image.BILINEAR)
    arr = np.asarray(img.convert("RGB"), dtype=np.uint16)
    rgb565 = ((arr[..., 0] & 0xF8) << 8) | ((arr[..., 1] & 0xFC) << 3) | (arr[..., 2] >> 3)
    return rgb565.astype("<u2").tobytes()


class DualScreenSession:
    """Context manager that leases Prokuon's top screen cleanly and restores on exit."""

    def __init__(self, app_name: str, mode: str = "shared_fb", scale: float = 1.0):
        self.app_name = app_name
        self.mode = mode  # "wayland" (for mpv/SDL2/Wayland), "fb" (/dev/fb_prokuon), or "shared_fb"
        self.scale = scale
        self._bot_fb = None
        self._bot_stride = BOT_W * 2

    def __enter__(self) -> "DualScreenSession":
        LEASE_PATH.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pid": os.getpid(),
            "app": self.app_name,
            "mode": self.mode,
            "scale": self.scale,
            "ts": time.time(),
        }
        tmp = LEASE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        tmp.replace(LEASE_PATH)
        return self

    def __exit__(self, *_exc) -> None:
        try:
            if LEASE_PATH.exists():
                cur = json.loads(LEASE_PATH.read_text(encoding="utf-8"))
                if int(cur.get("pid") or 0) == os.getpid():
                    LEASE_PATH.unlink()
        except (OSError, ValueError):
            pass
        if self._bot_fb is not None:
            try:
                self._bot_fb.close()
            except OSError:
                pass
            self._bot_fb = None

    def push_top_rgb(self, img: Image.Image) -> None:
        raw = pil_to_rgb565le(img, (TOP_W, TOP_H))
        with open(shared_fb_path(), "wb") as f:
            f.write(raw)

    def push_bottom_rgb(self, img: Image.Image) -> None:
        if self._bot_fb is None:
            p = internal_fb_path()
            fb_name = os.path.basename(os.path.realpath(p))
            try:
                self._bot_stride = int(Path(f"/sys/class/graphics/{fb_name}/stride").read_text().strip())
            except (OSError, ValueError):
                self._bot_stride = BOT_W * 2
            self._bot_fb = open(p, "r+b", buffering=0)
        if img.size != (BOT_W, BOT_H):
            img = img.resize((BOT_W, BOT_H), Image.BILINEAR)
        arr = np.asarray(img.convert("RGB"), dtype=np.uint16)
        rgb565 = ((arr[..., 0] & 0xF8) << 8) | ((arr[..., 1] & 0xFC) << 3) | (arr[..., 2] >> 3)
        cols = self._bot_stride // 2
        if cols == BOT_W:
            raw = rgb565.astype("<u2").tobytes()
        else:
            buf = np.zeros((BOT_H, cols), dtype="<u2")
            buf[:, :BOT_W] = rgb565
            raw = buf.tobytes()
        self._bot_fb.seek(0)
        self._bot_fb.write(raw)

    def push_stacked_dual(self, stacked: Image.Image, swap: bool = False) -> None:
        """Split a vertical NDS-style stacked image (e.g. 256x384) onto Top & Bottom screens."""
        w, h = stacked.size
        mid = h // 2
        top = stacked.crop((0, 0, w, mid))
        bot = stacked.crop((0, mid, w, h))
        if swap:
            top, bot = bot, top
        self.push_top_rgb(top)
        self.push_bottom_rgb(bot)
