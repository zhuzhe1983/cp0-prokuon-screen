#!/usr/bin/env python3
"""Prokuon Screen — Dual-Screen Initialization & Layout Manager for CardputerZero.

Full-screen 320x170 GUI (Terminal=false) following official CardputerZero guidelines:
- Renders directly to the internal ST7789V LCD (/dev/fb_lcd or /dev/fb0).
- Reads the built-in keyboard via /dev/input/cardputer-zero-internal.
- Soft-key bar aligned to hardware keys 4, 5, 6, 7, 8 (X = 49, 105, 161, 217, 273).
- Also supports arrow keys, F/Z/X/C navigation, Enter, Space, Tab, and Esc.
- 100% non-root: works both with the optional kernel DRM standard display overlay
  (/dev/dri/card* + /dev/fb1 + labwc) and out of the box over /dev/spidev0.1.
"""
from __future__ import annotations

import os
import select
import signal
import sys
import time
from pathlib import Path

import evdev
from evdev import ecodes as E
import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import renderers  # noqa: E402

W, H = config.BOT_W, config.BOT_H

SOFT_KEYS = [E.KEY_4, E.KEY_5, E.KEY_6, E.KEY_7, E.KEY_8]
SOFT_X = [49, 105, 161, 217, 273]
SOFT_COLORS = [
    (248, 178, 52),
    (56, 178, 255),
    (82, 224, 138),
    (176, 120, 255),
    (255, 136, 72),
]

BG = renderers.BG
CARD = renderers.CARD
BORDER = renderers.BORDER
ACCENT = renderers.ACCENT
GREEN = renderers.GREEN
AMBER = renderers.AMBER
RED = renderers.RED
PURPLE = renderers.PURPLE
TEXT = renderers.TEXT
MUTED = renderers.MUTED

CHARS: dict[int, tuple[str, str]] = {}
for _c in "abcdefghijklmnopqrstuvwxyz":
    CHARS[getattr(E, "KEY_" + _c.upper())] = (_c, _c.upper())
for _d, _s in zip("1234567890", "!@#$%^&*()"):
    CHARS[getattr(E, "KEY_" + _d)] = (_d, _s)
CHARS.update(
    {
        E.KEY_SPACE: (" ", " "),
        E.KEY_MINUS: ("-", "_"),
        E.KEY_EQUAL: ("=", "+"),
        E.KEY_LEFTBRACE: ("[", "{"),
        E.KEY_RIGHTBRACE: ("]", "}"),
        E.KEY_BACKSLASH: ("\\", "|"),
        E.KEY_SEMICOLON: (";", ":"),
        E.KEY_APOSTROPHE: ("'", '"'),
        E.KEY_GRAVE: ("`", "~"),
        E.KEY_COMMA: (",", "<"),
        E.KEY_DOT: (".", ">"),
        E.KEY_SLASH: ("/", "?"),
    }
)


class InternalFramebuffer:
    def __init__(self) -> None:
        self.path = config.find_internal_fb()
        self.fb_name = os.path.basename(os.path.realpath(self.path))
        try:
            self.stride = int(Path(f"/sys/class/graphics/{self.fb_name}/stride").read_text().strip())
        except (OSError, ValueError):
            self.stride = W * 2
        self.f = open(self.path, "r+b", buffering=0)

    def show(self, img: Image.Image) -> None:
        if img.size != (W, H):
            img = img.resize((W, H), Image.BILINEAR)
        arr = np.asarray(img.convert("RGB"), dtype=np.uint16)
        rgb565 = ((arr[..., 0] & 0xF8) << 8) | ((arr[..., 1] & 0xFC) << 3) | (arr[..., 2] >> 3)
        cols = self.stride // 2
        if cols == W:
            raw = rgb565.astype("<u2").tobytes()
        else:
            buf = np.zeros((H, cols), dtype="<u2")
            buf[:, :W] = rgb565
            raw = buf.tobytes()
        self.f.seek(0)
        self.f.write(raw)

    def close(self) -> None:
        try:
            self.f.close()
        except OSError:
            pass


def open_keyboards() -> list[evdev.InputDevice]:
    devs: list[evdev.InputDevice] = []
    seen = set()
    preferred = [
        "/dev/input/cardputer-zero-internal",
        "/dev/input/by-path/platform-3f804000.i2c-event",
    ]
    for p in preferred:
        if os.path.exists(p):
            real = os.path.realpath(p)
            if real not in seen:
                try:
                    devs.append(evdev.InputDevice(real))
                    seen.add(real)
                except OSError:
                    pass
    if not devs:
        for p in evdev.list_devices():
            try:
                d = evdev.InputDevice(p)
                caps = d.capabilities().get(E.EV_KEY, [])
                if E.KEY_ENTER in caps and E.KEY_ESC in caps:
                    devs.append(d)
            except OSError:
                pass
    return devs


def draw_soft_bar(draw: ImageDraw.ImageDraw, labels: list[str]) -> None:
    y0 = 144
    draw.rectangle([0, y0, W - 1, H - 1], fill=(16, 21, 32))
    draw.line([0, y0, W - 1, y0], fill=BORDER)
    f = renderers.get_font(11, bold=True)
    for idx, (cx, col, lbl) in enumerate(zip(SOFT_X, SOFT_COLORS, labels)):
        if not lbl:
            continue
        tw = draw.textlength(lbl, font=f)
        draw.text((cx - tw / 2, y0 + 5), lbl, font=f, fill=TEXT)
        draw.rectangle([cx - 10, H - 3, cx + 10, H - 1], fill=col)
        draw.line([cx, H - 5, cx, H - 1], fill=col, width=2)


class ProkuonApp:
    def __init__(self) -> None:
        self.app_dir = os.path.dirname(os.path.abspath(__file__))
        self.fb = InternalFramebuffer()
        self.keyboards = open_keyboards()
        self.cfg = config.load_config()
        self.telemetry = renderers.Telemetry()
        self.tel = self.telemetry.sample()
        self.drm_info = config.find_prokuon_drm_info()
        self.state = config.read_state()

        self.running = True
        self.tab = 0  # 0: 上下屏编排, 1: 显示与初始化, 2: 扩展屏复用
        self.sel = [0, 0, 0]
        self.scroll = [0, 0, 0]

        # Sub-views: None (main tabs), "workbench", "editor"
        self.subview: str | None = None
        self.wb_show_bar = True
        self.editor_key = ""
        self.editor_title = ""
        self.editor_buf = ""
        self.shift_held = False

        self.toast_msg = ""
        self.toast_until = 0.0
        self.reinit_token = 0.0
        self._last_hb = 0.0
        self._last_tel = 0.0
        self._dirty = True

        # Ensure lower backlight is readable when settings UI opens
        cur_bl = config.read_lower_backlight()
        if cur_bl is not None and cur_bl < 30:
            config.write_lower_backlight(80)

        # Auto-start daemon on launch so user gets immediate live preview on top screen
        if config.daemon_pid() is None:
            if config.start_daemon(self.app_dir):
                self.toast("已自动启动 Prokuon 扩展屏服务")
        self._push_override()

    def toast(self, msg: str, dur: float = 2.0) -> None:
        self.toast_msg = msg
        self.toast_until = time.time() + dur
        self._dirty = True

    def _save(self) -> None:
        config.save_config(self.cfg)
        self._dirty = True

    def _push_override(self) -> None:
        data = {
            "pid": os.getpid(),
            "ui_open": True,
            "reinit_token": self.reinit_token,
            "ts": time.time(),
        }
        if self.subview == "workbench":
            data["top_mode"] = self.cfg.get("workbench_top", "stats")
        config.write_override(data)
        self._last_hb = time.time()

    # -- Menu definitions ---------------------------------------------------
    def _items_tab0(self) -> list[dict]:
        top_id = self.cfg.get("top_mode", "desktop")
        low_id = self.cfg.get("lower_mirror_mode", "normal")
        wb_top = config.WORKBENCH_LABELS.get(self.cfg.get("workbench_top", "stats"), "系统监控")
        wb_bot = config.WORKBENCH_LABELS.get(self.cfg.get("workbench_bottom", "clock"), "大时钟")
        daemon_on = config.daemon_pid() is not None
        return [
            {"id": "top_mode", "label": "上屏显示内容", "val": config.TOP_MODE_LABELS.get(top_id, top_id), "accent": ACCENT},
            {"id": "workbench", "label": "双屏工作台 (上下互换)", "val": f"上:{wb_top}/下:{wb_bot}", "accent": GREEN},
            {"id": "lower_mirror", "label": "镜像时下屏背光", "val": config.LOWER_MIRROR_LABELS.get(low_id, low_id), "accent": AMBER},
            {"id": "backlight_on", "label": "上屏背光开关", "val": "开启" if self.cfg.get("backlight_on", True) else "关闭", "accent": GREEN if self.cfg.get("backlight_on", True) else RED},
            {"id": "daemon", "label": "后台扩展屏服务", "val": "运行中" if daemon_on else "已停止", "accent": GREEN if daemon_on else RED},
            {"id": "reinit", "label": "立即重新初始化上屏", "val": "执行 >", "accent": PURPLE},
        ]

    def _items_tab1(self) -> list[dict]:
        sc = float(self.cfg.get("desktop_scale", 0.667))
        sc_lbl = next((lbl for v, lbl in config.DESKTOP_SCALES if abs(v - sc) < 0.05), f"{int(sc*100)}%")
        tcmd = str(self.cfg.get("terminal_command") or "")
        preset_lbl = next((name for name, c in config.TERMINAL_PRESETS if c == tcmd), "自定义")
        return [
            {"id": "autostart", "label": "开机自动初始化", "val": "已开启" if config.is_autostart_enabled() else "已关闭", "accent": GREEN if config.is_autostart_enabled() else MUTED},
            {"id": "desktop_scale", "label": "桌面缩放分辨率", "val": sc_lbl, "accent": ACCENT},
            {"id": "rotation", "label": "画面旋转方向", "val": f"{int(self.cfg.get('rotation', 0))}°", "accent": ACCENT},
            {"id": "brightness", "label": "上屏软件亮度", "val": f"{int(self.cfg.get('brightness', 100))}%", "accent": AMBER},
            {"id": "fps", "label": "动态刷新帧率", "val": f"{int(self.cfg.get('fps', 15))} FPS", "accent": ACCENT},
            {"id": "bgr", "label": "色彩顺序 (ILI9341)", "val": "BGR (默认)" if self.cfg.get("bgr", True) else "RGB", "accent": PURPLE},
            {"id": "invert", "label": "画面反色 (INV)", "val": "开" if self.cfg.get("invert", False) else "关 (默认)", "accent": PURPLE},
            {"id": "term_preset", "label": "独立终端预设", "val": preset_lbl, "accent": GREEN},
            {"id": "edit_text", "label": "编辑自定义文字", "val": str(self.cfg.get("text", "")).replace("\n", " ")[:12], "accent": TEXT},
            {"id": "edit_cmd", "label": "编辑自定义命令", "val": str(self.cfg.get("command", ""))[:12], "accent": TEXT},
            {"id": "edit_term", "label": "编辑终端启动命令", "val": tcmd[:12], "accent": TEXT},
        ]

    def _current_items(self) -> list[dict]:
        if self.tab == 0:
            return self._items_tab0()
        if self.tab == 1:
            return self._items_tab1()
        return []

    def _activate_item(self, item_id: str, delta: int = 1) -> None:
        if item_id == "top_mode":
            cur = self.cfg.get("top_mode", "desktop")
            idx = (config.TOP_MODE_IDS.index(cur) + delta) % len(config.TOP_MODE_IDS) if cur in config.TOP_MODE_IDS else 0
            self.cfg["top_mode"] = config.TOP_MODE_IDS[idx]
            self._save()
            if config.daemon_pid() is None:
                config.start_daemon(self.app_dir)
            self.toast(f"上屏 -> {config.TOP_MODE_LABELS[self.cfg['top_mode']]}")
        elif item_id == "workbench":
            if config.daemon_pid() is None:
                config.start_daemon(self.app_dir)
            self.subview = "workbench"
            self.wb_show_bar = True
            self._push_override()
            self._dirty = True
        elif item_id == "lower_mirror":
            cur = self.cfg.get("lower_mirror_mode", "normal")
            idx = (config.LOWER_MIRROR_IDS.index(cur) + delta) % len(config.LOWER_MIRROR_IDS) if cur in config.LOWER_MIRROR_IDS else 0
            self.cfg["lower_mirror_mode"] = config.LOWER_MIRROR_IDS[idx]
            self._save()
        elif item_id == "backlight_on":
            self.cfg["backlight_on"] = not bool(self.cfg.get("backlight_on", True))
            self._save()
            self.toast("上屏背光: " + ("开" if self.cfg["backlight_on"] else "关"))
        elif item_id == "daemon":
            if config.daemon_pid() is not None:
                config.stop_daemon()
                self.toast("后台服务已停止")
            else:
                ok = config.start_daemon(self.app_dir)
                self.toast("后台服务已启动" if ok else "启动失败")
        elif item_id == "reinit":
            if config.daemon_pid() is None:
                config.start_daemon(self.app_dir)
            self.reinit_token = time.time()
            self._push_override()
            self.toast("已触发上屏硬件重新初始化")
        elif item_id == "autostart":
            en = not config.is_autostart_enabled()
            config.set_autostart(en, self.app_dir)
            self.toast("开机自动初始化: " + ("已开启" if en else "已关闭"))
        elif item_id == "desktop_scale":
            vals = [v for v, _ in config.DESKTOP_SCALES]
            cur = float(self.cfg.get("desktop_scale", 0.667))
            ci = min(range(len(vals)), key=lambda i: abs(vals[i] - cur))
            self.cfg["desktop_scale"] = vals[(ci + delta) % len(vals)]
            self._save()
        elif item_id == "rotation":
            rots = [0, 90, 180, 270]
            cur = int(self.cfg.get("rotation", 0))
            ci = rots.index(cur) if cur in rots else 0
            self.cfg["rotation"] = rots[(ci + delta) % len(rots)]
            self._save()
        elif item_id == "brightness":
            vals = [100, 80, 60, 40, 20]
            cur = int(self.cfg.get("brightness", 100))
            ci = min(range(len(vals)), key=lambda i: abs(vals[i] - cur))
            self.cfg["brightness"] = vals[(ci + delta) % len(vals)]
            self._save()
        elif item_id == "fps":
            vals = [5, 10, 15, 20, 30]
            cur = int(self.cfg.get("fps", 15))
            ci = min(range(len(vals)), key=lambda i: abs(vals[i] - cur))
            self.cfg["fps"] = vals[(ci + delta) % len(vals)]
            self._save()
        elif item_id == "bgr":
            self.cfg["bgr"] = not bool(self.cfg.get("bgr", True))
            self._save()
        elif item_id == "invert":
            self.cfg["invert"] = not bool(self.cfg.get("invert", False))
            self._save()
        elif item_id == "term_preset":
            cmds = [c for _, c in config.TERMINAL_PRESETS]
            cur = str(self.cfg.get("terminal_command") or "")
            ci = cmds.index(cur) if cur in cmds else -1
            name, cmd = config.TERMINAL_PRESETS[(ci + delta) % len(config.TERMINAL_PRESETS)]
            self.cfg["terminal_command"] = cmd
            self._save()
            self.toast(f"终端: {name}")
        elif item_id == "edit_text":
            self._open_editor("text", "编辑自定义文字 (\\n换行)")
        elif item_id == "edit_cmd":
            self._open_editor("command", "编辑自定义命令")
        elif item_id == "edit_term":
            self._open_editor("terminal_command", "编辑终端/程序启动命令")

    def _open_editor(self, key: str, title: str) -> None:
        self.editor_key = key
        self.editor_title = title
        self.editor_buf = str(self.cfg.get(key) or "").replace("\n", "\\n")
        self.subview = "editor"
        self._dirty = True

    # -- Input handling -----------------------------------------------------
    def handle_key(self, code: int, value: int) -> None:
        if code in (E.KEY_LEFTSHIFT, E.KEY_RIGHTSHIFT):
            self.shift_held = value > 0
            return
        if value not in (1, 2):  # press or repeat
            return

        if self.subview == "editor":
            self._handle_editor_key(code)
            return
        if self.subview == "workbench":
            self._handle_workbench_key(code)
            return

        # Main tabs navigation
        if code in (E.KEY_ESC, E.KEY_4):
            self.running = False
            return
        if code in (E.KEY_8, E.KEY_TAB):
            self.tab = (self.tab + 1) % 3
            self.drm_info = config.find_prokuon_drm_info()
            self.state = config.read_state()
            self._dirty = True
            return

        items = self._current_items()
        if not items:
            if code in (E.KEY_7, E.KEY_ENTER, E.KEY_SPACE):
                self.drm_info = config.find_prokuon_drm_info()
                self.state = config.read_state()
                self.toast("已刷新硬件状态")
            return

        if code in (E.KEY_UP, E.KEY_F, E.KEY_5):
            self.sel[self.tab] = (self.sel[self.tab] - 1) % len(items)
            self._dirty = True
        elif code in (E.KEY_DOWN, E.KEY_X, E.KEY_6):
            self.sel[self.tab] = (self.sel[self.tab] + 1) % len(items)
            self._dirty = True
        elif code in (E.KEY_LEFT, E.KEY_Z):
            self._activate_item(items[self.sel[self.tab]]["id"], delta=-1)
            self._dirty = True
        elif code in (E.KEY_RIGHT, E.KEY_C, E.KEY_7, E.KEY_ENTER, E.KEY_SPACE):
            self._activate_item(items[self.sel[self.tab]]["id"], delta=1)
            self._dirty = True

    def _handle_workbench_key(self, code: int) -> None:
        if code in (E.KEY_ESC, E.KEY_4):
            self.subview = None
            self._push_override()
            self._dirty = True
            return
        if code in (E.KEY_5, E.KEY_UP, E.KEY_F):
            cur = self.cfg.get("workbench_top", "stats")
            idx = (config.WORKBENCH_IDS.index(cur) + 1) % len(config.WORKBENCH_IDS) if cur in config.WORKBENCH_IDS else 0
            self.cfg["workbench_top"] = config.WORKBENCH_IDS[idx]
            self._save()
            self._push_override()
            self.toast(f"上屏: {config.WORKBENCH_LABELS[self.cfg['workbench_top']]}", 1.2)
        elif code in (E.KEY_6, E.KEY_SPACE, E.KEY_ENTER):
            # Swap Top <-> Bottom instantly!
            t = self.cfg.get("workbench_top", "stats")
            b = self.cfg.get("workbench_bottom", "clock")
            self.cfg["workbench_top"], self.cfg["workbench_bottom"] = b, t
            self._save()
            self._push_override()
            self.toast(
                f"已互换! 上:{config.WORKBENCH_LABELS.get(b, b)} 下:{config.WORKBENCH_LABELS.get(t, t)}",
                1.5,
            )
        elif code in (E.KEY_7, E.KEY_DOWN, E.KEY_X):
            cur = self.cfg.get("workbench_bottom", "clock")
            idx = (config.WORKBENCH_IDS.index(cur) + 1) % len(config.WORKBENCH_IDS) if cur in config.WORKBENCH_IDS else 0
            self.cfg["workbench_bottom"] = config.WORKBENCH_IDS[idx]
            self._save()
            self.toast(f"下屏: {config.WORKBENCH_LABELS[self.cfg['workbench_bottom']]}", 1.2)
        elif code == E.KEY_8:
            self.wb_show_bar = not self.wb_show_bar
            self._dirty = True

    def _handle_editor_key(self, code: int) -> None:
        if code == E.KEY_ESC:
            self.subview = None
            self._dirty = True
        elif code == E.KEY_ENTER:
            val = self.editor_buf.replace("\\n", "\n") if self.editor_key == "text" else self.editor_buf.strip()
            if val:
                self.cfg[self.editor_key] = val
                self._save()
                self.toast("已保存设置")
            self.subview = None
            self._dirty = True
        elif code == E.KEY_BACKSPACE:
            self.editor_buf = self.editor_buf[:-1]
            self._dirty = True
        elif code in CHARS:
            ch = CHARS[code][1] if self.shift_held else CHARS[code][0]
            if len(self.editor_buf) < 120:
                self.editor_buf += ch
                self._dirty = True

    # -- Rendering ----------------------------------------------------------
    def render(self) -> Image.Image:
        if self.subview == "workbench":
            return self._render_workbench()
        if self.subview == "editor":
            return self._render_editor()

        img = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(img)

        # Top tab bar (24px)
        draw.rectangle([0, 0, W - 1, 23], fill=CARD)
        draw.line([0, 23, W - 1, 23], fill=BORDER)
        tabs = ["上下屏", "显示设置", "复用/诊断"]
        tx = 6
        for i, name in enumerate(tabs):
            f = renderers.get_font(11, bold=(i == self.tab))
            tw = draw.textlength(name, font=f)
            if i == self.tab:
                draw.rounded_rectangle([tx - 3, 3, tx + tw + 5, 20], radius=4, fill=(32, 64, 108))
                draw.text((tx + 1, 4), name, font=f, fill=TEXT)
            else:
                draw.text((tx + 1, 4), name, font=f, fill=MUTED)
            tx += int(tw) + 14

        # Live backend badge on top right
        is_drm = bool(self.drm_info.get("drm_card") and self.drm_info.get("wayland_output"))
        badge = "DRM标准屏" if is_drm else "SPI0.1直驱"
        bcol = GREEN if is_drm else AMBER
        fb = renderers.get_font(10, bold=True)
        bw = draw.textlength(badge, font=fb)
        draw.rounded_rectangle([W - bw - 12, 4, W - 4, 19], radius=4, fill=(20, 42, 34) if is_drm else (48, 38, 18), outline=bcol)
        draw.text((W - bw - 8, 5), badge, font=fb, fill=bcol)

        if self.tab == 0:
            self._render_tab0(draw)
        elif self.tab == 1:
            self._render_list_tab(draw, self._items_tab1(), y_start=27, max_rows=5)
        else:
            self._render_tab2(draw)

        # Toast overlay
        if self.toast_msg and time.time() < self.toast_until:
            f = renderers.get_font(11, bold=True)
            tw = draw.textlength(self.toast_msg, font=f)
            px0 = max(6, int((W - tw) / 2) - 8)
            draw.rounded_rectangle([px0, 121, min(W - 6, px0 + int(tw) + 16), 141], radius=5, fill=(24, 58, 96), outline=ACCENT)
            draw.text((px0 + 8, 124), self.toast_msg, font=f, fill=TEXT)

        if self.tab == 2:
            draw_soft_bar(draw, ["4 退出", "", "", "7 刷新", "8 切页"])
        else:
            draw_soft_bar(draw, ["4 退出", "5 上移", "6 下移", "7 切换", "8 切页"])
        return img

    def _render_tab0(self, draw: ImageDraw.ImageDraw) -> None:
        # Mini clamshell visual preview card (Y = 26..58)
        draw.rounded_rectangle([6, 26, W - 6, 56], radius=5, fill=CARD, outline=BORDER)
        top_lbl = config.TOP_MODE_LABELS.get(self.cfg.get("top_mode", "desktop"), "")
        low_mode = self.cfg.get("lower_mirror_mode", "normal")
        bot_lbl = "原生系统" if self.cfg.get("top_mode") != "mirror_bar" else f"原生({config.LOWER_MIRROR_LABELS.get(low_mode, '')})"
        # Mini icons for Top & Bottom screens
        draw.rounded_rectangle([12, 30, 38, 44], radius=2, fill=(28, 72, 118), outline=ACCENT)
        draw.text((19, 31), "上", font=renderers.get_font(10, bold=True), fill=TEXT)
        draw.text((44, 30), f"上屏: {top_lbl}", font=renderers.get_font(11, bold=True), fill=ACCENT)

        draw.rounded_rectangle([12, 46, 38, 54], radius=2, fill=(30, 56, 44), outline=GREEN)
        draw.text((44, 43), f"下屏: {bot_lbl}", font=renderers.get_font(10), fill=MUTED)

        self._render_list_tab(draw, self._items_tab0(), y_start=60, max_rows=4)

    def _render_list_tab(self, draw: ImageDraw.ImageDraw, items: list[dict], y_start: int, max_rows: int) -> None:
        sel = self.sel[self.tab]
        if sel >= len(items):
            sel = self.sel[self.tab] = 0
        sc = self.scroll[self.tab]
        if sel < sc:
            sc = sel
        elif sel >= sc + max_rows:
            sc = sel - max_rows + 1
        self.scroll[self.tab] = sc

        row_h = 20 if max_rows >= 5 else 20
        y = y_start
        for i in range(sc, min(len(items), sc + max_rows)):
            it = items[i]
            active = i == sel
            if active:
                draw.rounded_rectangle([6, y, W - 6, y + row_h - 1], radius=4, fill=(30, 48, 74), outline=ACCENT)
            draw.text((12, y + 3), it["label"], font=renderers.get_font(11, bold=active), fill=TEXT if active else (210, 218, 232))
            fv = renderers.get_font(11, bold=active)
            val = str(it["val"])
            vw = draw.textlength(val, font=fv)
            draw.text((W - vw - 12, y + 3), val, font=fv, fill=it.get("accent", ACCENT))
            y += row_h + 1

        # Scrollbar indicator if needed
        if len(items) > max_rows:
            bar_h = max_rows * (row_h + 1) - 2
            thumb_h = max(12, int(bar_h * max_rows / len(items)))
            thumb_y = y_start + int((bar_h - thumb_h) * sc / max(1, len(items) - max_rows))
            draw.rectangle([W - 3, thumb_y, W - 1, thumb_y + thumb_h], fill=ACCENT)

    def _render_tab2(self, draw: ImageDraw.ImageDraw) -> None:
        d = self.drm_info
        st = self.state
        y = 28
        f_k = renderers.get_font(10, bold=True)
        f_v = renderers.get_font(10)
        is_drm = bool(d.get("drm_card") and d.get("wayland_output"))
        lease = config.read_active_lease()
        lease_txt = f"{lease.get('app')} ({lease.get('mode')})" if lease else "空闲 (Emby/NDS自动接管)"
        lines = [
            ("驱动模式", f"标准内核DRM ({d.get('wayland_output')})" if is_drm else "非root SPI0.1直驱", GREEN if is_drm else AMBER),
            ("协同租约", lease_txt, GREEN if lease else MUTED),
            ("DRM / FB", f"{d.get('drm_card') or '-'} | {d.get('fb_dev') or '/dev/spidev0.1'}", ACCENT),
            ("Wayland",  f"WAYLAND={d.get('wayland_display') or '-'}  X11={d.get('x11_display') or '-'}", TEXT),
            ("共享帧缓冲", config.shared_fb_path(), GREEN),
            ("硬件引脚", "DC=G22 CLK=G11 MO=G10 CS1=G7 R14 B15", MUTED),
            ("硬件作者", "github.com/Prokuon (2.8\" ILI9341)", PURPLE),
        ]
        for k, v, col in lines:
            draw.text((8, y), k, font=f_k, fill=MUTED)
            draw.text((78, y), v[:36], font=f_v, fill=col)
            y += 16

    def _render_workbench(self) -> Image.Image:
        bot_mode = self.cfg.get("workbench_bottom", "clock")
        draw_h = 144 if self.wb_show_bar else H
        widget_img = renderers.render_widget(
            bot_mode,
            (W, draw_h),
            self.cfg,
            self.tel,
            self.telemetry,
            backend_kind=str(self.state.get("backend") or ""),
        )
        img = Image.new("RGB", (W, H), BG)
        img.paste(widget_img, (0, 0))
        draw = ImageDraw.Draw(img)
        if self.wb_show_bar:
            draw_soft_bar(draw, ["4 返回", "5 上屏", "6 互换", "7 下屏", "8 隐栏"])
        if self.toast_msg and time.time() < self.toast_until:
            f = renderers.get_font(11, bold=True)
            tw = draw.textlength(self.toast_msg, font=f)
            px0 = max(6, int((W - tw) / 2) - 8)
            draw.rounded_rectangle([px0, 4, min(W - 6, px0 + int(tw) + 16), 24], radius=5, fill=(20, 52, 88), outline=ACCENT)
            draw.text((px0 + 8, 7), self.toast_msg, font=f, fill=TEXT)
        return img

    def _render_editor(self) -> Image.Image:
        img = Image.new("RGB", (W, H), BG)
        draw = ImageDraw.Draw(img)
        renderers._header(draw, W, self.editor_title, "Enter保存", ACCENT)
        draw.rounded_rectangle([8, 34, W - 8, 114], radius=6, fill=CARD, outline=ACCENT)
        f = renderers.get_font(12, mono=True)
        txt = self.editor_buf + "_"
        y = 42
        for i in range(0, len(txt), 34):
            draw.text((14, y), txt[i : i + 34], font=f, fill=TEXT)
            y += 16
            if y > 100:
                break
        draw.text((10, 122), "键盘直接输入  Backspace删除  Enter保存  Esc取消", font=renderers.get_font(10), fill=MUTED)
        draw_soft_bar(draw, ["Esc 取消", "", "", "Enter 保存", ""])
        return img

    def run(self) -> None:
        try:
            while self.running:
                now = time.time()
                if now - self._last_hb >= 3.0:
                    self._push_override()
                    self.state = config.read_state()
                if now - self._last_tel >= 1.0:
                    self.tel = self.telemetry.sample()
                    self._last_tel = now
                    if self.subview == "workbench" or self.tab == 2:
                        self._dirty = True
                if self.toast_msg and now >= self.toast_until:
                    self.toast_msg = ""
                    self._dirty = True

                if self._dirty:
                    self.fb.show(self.render())
                    self._dirty = False

                if self.keyboards:
                    r, _, _ = select.select(self.keyboards, [], [], 0.12)
                    for dev in r:
                        try:
                            for ev in dev.read():
                                if ev.type == E.EV_KEY:
                                    self.handle_key(ev.code, ev.value)
                        except OSError:
                            pass
                else:
                    time.sleep(0.15)
        finally:
            config.write_override(None)
            self.fb.close()
            for dev in self.keyboards:
                try:
                    dev.close()
                except OSError:
                    pass


def main() -> int:
    app = ProkuonApp()

    def _stop(_sig, _frame):
        app.running = False

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
