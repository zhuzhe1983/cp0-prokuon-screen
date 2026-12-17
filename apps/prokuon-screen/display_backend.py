"""Dual-backend top display driver for Prokuon ILI9341 (320x240) on CardputerZero.

Automatically selects the best available backend without requiring root:
  1. 'drm_wayland': When Prokuon kernel DRM overlay is loaded (/dev/dri/card* SPI-*,
     /dev/fb1, /sys/class/backlight/prokuon_backlight).
     - Native 'desktop' mode leaves SPI-* completely free for Raspberry Pi Desktop
       (labwc / Wayland / XWayland) with configurable wlr-randr scaling & transform!
     - Rendered modes display via a lightweight frameless fullscreen SDL2/Wayland
       window (cursor hidden) backed by 30Hz kernel SPI DMA.
  2. 'spi_userspace': Out-of-the-box zero-root CardputerZero Store mode.
     - Turns on /sys/class/leds/ext_5v_out/brightness (group gpio).
     - Drives DC=GPIO22, RES=GPIO14, BLK=GPIO15 via /dev/gpiochip0 (group gpio).
     - Streams dirty-rect diff RGB565 frames over /dev/spidev0.1 (group spi).
"""
from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image

import config


def _madctl_for(rotation: int, bgr: bool) -> int:
    # Verified on Prokuon clamshell panel:
    #   rotation=0   -> 0x20 (MV=1, upright landscape 320x240)
    #   rotation=180 -> 0xE0 (MV=1 | MX=1 | MY=1, upside-down landscape 320x240)
    #   rotation=90  -> 0x40 (MX=1, portrait 240x320)
    #   rotation=270 -> 0x80 (MY=1, portrait 240x320)
    rot = int(rotation) % 360
    base = {0: 0x20, 180: 0xE0, 90: 0x40, 270: 0x80}.get(rot, 0x20)
    return base | (0x08 if bgr else 0x00)


class SpiUserspaceBackend:
    """Pure non-root SPI0.1 + gpiod ILI9341 driver with dirty-rect diffing."""

    kind = "spi_userspace"

    def __init__(self, cfg: dict):
        import gpiod
        from gpiod.line import Direction, Value
        import spidev

        self._gpiod = gpiod
        self._Direction = Direction
        self._Value = Value
        self._cfg = dict(cfg)
        self._prev_rgb565: np.ndarray | None = None
        self._backlight_on = True

        # 1. Power on 5V OUT (non-root gpio group)
        self._enable_5v(True)
        time.sleep(0.12)

        # 2. Request GPIO22 (DC), GPIO14 (RES), GPIO15 (BLK)
        self._req = gpiod.request_lines(
            "/dev/gpiochip0",
            consumer="prokuon-screen",
            config={
                config.PIN_DC: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.INACTIVE),
                config.PIN_RES: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
                config.PIN_BLK: gpiod.LineSettings(direction=Direction.OUTPUT, output_value=Value.ACTIVE),
            },
        )

        # 3. Open /dev/spidev0.1 (CS1 = GPIO7)
        self._spi = spidev.SpiDev()
        self._spi.open(config.SPI_BUS, config.SPI_DEV)
        self._spi.mode = 0
        mhz = max(8, min(48, int(cfg.get("spi_mhz") or 32)))
        self._spi.max_speed_hz = mhz * 1_000_000

        self.reinit(cfg)

    def _enable_5v(self, on: bool) -> None:
        try:
            Path(config.EXT_5V_PATH).write_text("1\n" if on else "0\n")
        except OSError:
            pass

    def _set_pin(self, pin: int, high: bool) -> None:
        self._req.set_value(pin, self._Value.ACTIVE if high else self._Value.INACTIVE)

    def _cmd(self, c: int, data=None) -> None:
        self._set_pin(config.PIN_DC, False)
        self._spi.xfer2([c])
        if data:
            self._set_pin(config.PIN_DC, True)
            self._spi.xfer3(list(data))

    def set_backlight(self, on: bool) -> None:
        self._backlight_on = bool(on)
        self._set_pin(config.PIN_BLK, self._backlight_on)

    def apply_settings(self, cfg: dict) -> None:
        need_reinit = (
            bool(cfg.get("bgr", True)) != bool(self._cfg.get("bgr", True))
            or bool(cfg.get("invert", False)) != bool(self._cfg.get("invert", False))
            or int(cfg.get("rotation", 0)) != int(self._cfg.get("rotation", 0))
            or int(cfg.get("spi_mhz", 32)) != int(self._cfg.get("spi_mhz", 32))
        )
        self._cfg = dict(cfg)
        if need_reinit:
            mhz = max(8, min(48, int(cfg.get("spi_mhz") or 32)))
            self._spi.max_speed_hz = mhz * 1_000_000
            self._cmd(0x36, [_madctl_for(0 if int(cfg.get("rotation", 0)) in (90, 270) else int(cfg.get("rotation", 0)),
                                         bool(cfg.get("bgr", True)))])
            self._cmd(0x21 if cfg.get("invert") else 0x20)
            self._prev_rgb565 = None
        self.set_backlight(bool(cfg.get("backlight_on", True)))

    def reinit(self, cfg: dict) -> None:
        self._cfg = dict(cfg)
        self._enable_5v(True)
        # Hardware reset
        self._set_pin(config.PIN_RES, True)
        time.sleep(0.015)
        self._set_pin(config.PIN_RES, False)
        time.sleep(0.04)
        self._set_pin(config.PIN_RES, True)
        time.sleep(0.12)

        self._cmd(0x01)  # SWRESET
        time.sleep(0.12)
        self._cmd(0x28)  # DISPOFF

        self._cmd(0xEF, [0x03, 0x80, 0x02])
        self._cmd(0xCF, [0x00, 0xC1, 0x30])
        self._cmd(0xED, [0x64, 0x03, 0x12, 0x81])
        self._cmd(0xE8, [0x85, 0x00, 0x78])
        self._cmd(0xCB, [0x39, 0x2C, 0x00, 0x34, 0x02])
        self._cmd(0xF7, [0x20])
        self._cmd(0xEA, [0x00, 0x00])
        self._cmd(0xC0, [0x23])
        self._cmd(0xC1, [0x10])
        self._cmd(0xC5, [0x3E, 0x28])
        self._cmd(0xC7, [0x86])

        rot = int(cfg.get("rotation", 0)) % 360
        hw_rot = 180 if rot == 180 else 0
        self._cmd(0x36, [_madctl_for(hw_rot, bool(cfg.get("bgr", True)))])
        self._cmd(0x3A, [0x55])  # RGB565
        self._cmd(0xB1, [0x00, 0x18])
        self._cmd(0xB6, [0x08, 0x82, 0x27])
        self._cmd(0xF2, [0x00])
        self._cmd(0x26, [0x01])
        self._cmd(0xE0, [0x0F, 0x31, 0x2B, 0x0C, 0x0E, 0x08, 0x4E, 0xF1, 0x37, 0x07, 0x10, 0x03, 0x0E, 0x09, 0x00])
        self._cmd(0xE1, [0x00, 0x0E, 0x14, 0x03, 0x11, 0x07, 0x31, 0xC1, 0x48, 0x08, 0x0F, 0x0C, 0x31, 0x36, 0x0F])
        self._cmd(0x21 if cfg.get("invert") else 0x20)
        self._cmd(0x11)  # SLPOUT
        time.sleep(0.12)
        self._cmd(0x29)  # DISPON
        time.sleep(0.03)
        self._prev_rgb565 = None
        self.set_backlight(bool(cfg.get("backlight_on", True)))

    def show_image(self, img: Image.Image) -> None:
        if img.size != (config.TOP_W, config.TOP_H):
            img = img.resize((config.TOP_W, config.TOP_H), Image.BILINEAR)
        if img.mode != "RGB":
            img = img.convert("RGB")

        rot = int(self._cfg.get("rotation", 0)) % 360
        if rot in (90, 270):
            img = img.rotate(rot, expand=False)

        arr = np.asarray(img, dtype=np.uint16)
        b = max(10, min(100, int(self._cfg.get("brightness", 100))))
        if b < 100:
            arr = (arr * b) // 100

        rgb565 = ((arr[..., 0] & 0xF8) << 8) | ((arr[..., 1] & 0xFC) << 3) | (arr[..., 2] >> 3)
        if self._prev_rgb565 is None:
            x0, y0, x1, y1 = 0, 0, config.TOP_W - 1, config.TOP_H - 1
        else:
            diff = rgb565 != self._prev_rgb565
            rows = np.any(diff, axis=1)
            if not np.any(rows):
                return
            ys = np.flatnonzero(rows)
            y0, y1 = int(ys[0]), int(ys[-1])
            cols = np.any(diff[y0 : y1 + 1], axis=0)
            xs = np.flatnonzero(cols)
            x0, x1 = int(xs[0]), int(xs[-1])

        self._prev_rgb565 = rgb565
        sub = np.ascontiguousarray(rgb565[y0 : y1 + 1, x0 : x1 + 1], dtype=">u2")
        raw = sub.tobytes()

        self._cmd(0x2A, [x0 >> 8, x0 & 0xFF, x1 >> 8, x1 & 0xFF])
        self._cmd(0x2B, [y0 >> 8, y0 & 0xFF, y1 >> 8, y1 & 0xFF])
        self._cmd(0x2C)
        self._set_pin(config.PIN_DC, True)
        chunk = 4096
        for i in range(0, len(raw), chunk):
            self._spi.writebytes2(raw[i : i + chunk])

    def release_to_desktop(self, cfg: dict) -> None:
        # In userspace SPI mode, desktop is rendered via grim capture, not released.
        pass

    def close(self) -> None:
        try:
            self._spi.close()
        except Exception:
            pass
        try:
            self._req.release()
        except Exception:
            pass


class DrmWaylandBackend:
    """Native Raspberry Pi standard extended display backend (panel-mipi-dbi + labwc).

    Uses a persistent, lightweight GTK3 + Cairo fullscreen Wayland window:
    - Instant (<30 ms) show/hide when switching between Raspberry Pi Desktop,
      Emby StreamPlayer cooperative lease, and custom dashboards / mirror / NDS modes.
    - When hidden (Desktop / Terminal / Lease), labwc owns SPI-* directly at 30 Hz DMA
      with 0% daemon CPU.
    """

    kind = "drm_wayland"

    def __init__(self, cfg: dict, drm_info: dict):
        self._cfg = dict(cfg)
        self._drm = dict(drm_info)
        self._wayland_display = drm_info.get("wayland_display") or "wayland-1"
        self._output = drm_info.get("wayland_output")
        self._last_scale = None
        self._last_transform = None

        os.environ["XDG_RUNTIME_DIR"] = config.runtime_dir()
        os.environ["WAYLAND_DISPLAY"] = self._wayland_display
        os.environ["GDK_BACKEND"] = "wayland"

        import cairo
        import gi

        gi.require_version("Gtk", "3.0")
        from gi.repository import Gdk, Gtk

        self._cairo = cairo
        self._Gdk = Gdk
        self._Gtk = Gtk
        self._buf = bytearray(config.TOP_W * config.TOP_H * 4)
        self._surf = cairo.ImageSurface.create_for_data(
            self._buf, cairo.FORMAT_RGB24, config.TOP_W, config.TOP_H, config.TOP_W * 4
        )
        self._win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self._win.set_title("Prokuon Screen")
        self._win.set_decorated(False)
        self._win.set_accept_focus(False)
        self._area = Gtk.DrawingArea()
        self._area.connect("draw", self._on_draw)
        self._win.add(self._area)
        self._win.connect("realize", self._on_realize)
        self._visible = False
        self.set_backlight(bool(cfg.get("backlight_on", True)))

    def _on_realize(self, widget) -> None:
        try:
            gdk_win = widget.get_window()
            if gdk_win is not None:
                cursor = self._Gdk.Cursor.new_from_name(gdk_win.get_display(), "none")
                if cursor is not None:
                    gdk_win.set_cursor(cursor)
        except Exception:
            pass

    def _on_draw(self, widget, cr) -> bool:
        aw = max(1, widget.get_allocated_width())
        ah = max(1, widget.get_allocated_height())
        if aw != config.TOP_W or ah != config.TOP_H:
            cr.scale(aw / float(config.TOP_W), ah / float(config.TOP_H))
        cr.set_source_surface(self._surf, 0, 0)
        cr.paint()
        return False

    def _pump_gtk(self) -> None:
        while self._Gtk.events_pending():
            self._Gtk.main_iteration_do(False)

    def _wl_env(self) -> dict:
        return dict(
            os.environ,
            XDG_RUNTIME_DIR=config.runtime_dir(),
            WAYLAND_DISPLAY=self._wayland_display,
        )

    def _refresh_output_name(self) -> str | None:
        out = config.find_wayland_spi_output(self._wayland_display)
        if out:
            self._output = out
        return self._output

    def _apply_randr(self, scale: float, rotation: int) -> None:
        out = self._output or self._refresh_output_name()
        if not out:
            return
        transform = {0: "normal", 90: "90", 180: "180", 270: "270"}.get(int(rotation) % 360, "normal")
        scale_val = round(float(scale), 3)
        if scale_val == self._last_scale and transform == self._last_transform:
            return
        try:
            subprocess.run(
                ["wlr-randr", "--output", out, "--scale", str(scale_val), "--transform", transform],
                env=self._wl_env(),
                capture_output=True,
                timeout=3,
            )
            self._last_scale = scale_val
            self._last_transform = transform
        except (OSError, subprocess.SubprocessError):
            pass

    def set_backlight(self, on: bool) -> None:
        bl = self._drm.get("backlight") or config.UPPER_BL_PATH
        try:
            Path(bl).write_text("1\n" if on else "0\n")
        except OSError:
            pass

    def apply_settings(self, cfg: dict) -> None:
        self._cfg = dict(cfg)
        self.set_backlight(bool(cfg.get("backlight_on", True)))

    def reinit(self, cfg: dict) -> None:
        self._cfg = dict(cfg)
        for p in ("/sys/class/graphics/fb1/device/reset",):
            try:
                Path(p).write_text("1\n")
            except OSError:
                pass
        self._last_scale = None
        self._last_transform = None
        self.set_backlight(bool(cfg.get("backlight_on", True)))

    def _ensure_surface(self) -> None:
        self._apply_randr(1.0, int(self._cfg.get("rotation", 0)))
        if not self._visible:
            self._win.show_all()
            self._win.fullscreen()
            self._visible = True
            self._pump_gtk()

    def _close_surface(self) -> None:
        if not self._visible:
            return
        self._win.hide()
        self._visible = False
        self._pump_gtk()

    def show_image(self, img: Image.Image) -> None:
        self._ensure_surface()
        if img.size != (config.TOP_W, config.TOP_H):
            img = img.resize((config.TOP_W, config.TOP_H), Image.BILINEAR)
        if img.mode != "RGB":
            img = img.convert("RGB")

        arr = np.asarray(img, dtype=np.uint8)
        b = max(10, min(100, int(self._cfg.get("brightness", 100))))
        if b < 100:
            arr = ((arr.astype(np.uint16) * b) // 100).astype(np.uint8)
        if self._cfg.get("invert"):
            arr = 255 - arr

        # Cairo FORMAT_RGB24 on little-endian stores bytes as B, G, R, X
        bgrx = np.empty((config.TOP_H, config.TOP_W, 4), dtype=np.uint8)
        if self._cfg.get("bgr", True):
            bgrx[..., 0] = arr[..., 2]
            bgrx[..., 1] = arr[..., 1]
            bgrx[..., 2] = arr[..., 0]
        else:
            bgrx[..., 0] = arr[..., 0]
            bgrx[..., 1] = arr[..., 1]
            bgrx[..., 2] = arr[..., 2]
        bgrx[..., 3] = 255

        self._buf[:] = bgrx.tobytes()
        self._surf.mark_dirty()
        self._area.queue_draw()
        self._pump_gtk()

    def release_to_desktop(self, cfg: dict, scale: float | None = None) -> None:
        self._close_surface()
        sc = float(scale if scale is not None else cfg.get("desktop_scale", 0.667))
        self._apply_randr(sc, int(cfg.get("rotation", 0)))

    def close(self) -> None:
        self._close_surface()
        try:
            self._win.destroy()
            self._pump_gtk()
        except Exception:
            pass


def open_best_backend(cfg: dict):
    """Auto-select DRM/Wayland standard display if loaded, else zero-root SPI0.1."""
    drm = config.find_prokuon_drm_info()
    if drm.get("drm_card") and drm.get("wayland_display") and drm.get("wayland_output"):
        return DrmWaylandBackend(cfg, drm)
    if drm.get("spidev_available"):
        return SpiUserspaceBackend(cfg)
    raise RuntimeError("未检测到 Prokuon 扩展屏（/dev/dri/card* SPI 与 /dev/spidev0.1 均不可用）")
