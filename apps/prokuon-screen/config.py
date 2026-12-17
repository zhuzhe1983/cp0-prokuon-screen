"""Shared configuration, runtime state, IPC, and hardware discovery for Prokuon Screen.

All settings live in $HOME/.config/prokuon-screen/config.json per CardputerZero guidelines.
Zero root privileges are required for any feature in this package.
"""
from __future__ import annotations

import glob
import json
import os
import signal
import subprocess
import time
from pathlib import Path

APP_NAME = "Prokuon Screen"
PKG_NAME = "prokuon-screen"

TOP_W, TOP_H = 320, 240
BOT_W, BOT_H = 320, 170

PIN_DC = 22
PIN_RES = 14
PIN_BLK = 15
SPI_BUS = 0
SPI_DEV = 1

EXT_5V_PATH = "/sys/class/leds/ext_5v_out/brightness"
LOWER_BL_PATH = "/sys/class/backlight/backlight/brightness"
LOWER_BL_MAX_PATH = "/sys/class/backlight/backlight/max_brightness"
UPPER_BL_PATH = "/sys/class/backlight/prokuon_backlight/brightness"

CONFIG_DIR = Path.home() / ".config" / PKG_NAME
CONFIG_PATH = CONFIG_DIR / "config.json"
CACHE_DIR = Path.home() / ".cache" / PKG_NAME
STATE_PATH = CACHE_DIR / "state.json"
OVERRIDE_PATH = CACHE_DIR / "override.json"
LEASE_PATH = CACHE_DIR / "lease.json"
PID_PATH = CACHE_DIR / "daemon.pid"
LOG_PATH = CACHE_DIR / "daemon.log"
AUTOSTART_DIR = Path.home() / ".config" / "autostart"
AUTOSTART_PATH = AUTOSTART_DIR / f"{PKG_NAME}.desktop"


def runtime_dir() -> str:
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


def shared_fb_path() -> str:
    return os.path.join(runtime_dir(), f"{PKG_NAME}.fb")


# Top screen modes (background persistent + workbench selectable)
TOP_MODES = [
    ("desktop",    "树莓派标准桌面", "Native RPi Desktop (labwc / Wayland / X11)"),
    ("mirror_bar", "内屏镜像+状态栏", "Mirror 320x170 LCD + 70px telemetry bar"),
    ("clock",      "大时钟仪表盘",   "Large clock, date, Wi-Fi & thermal"),
    ("stats",      "系统实时监控",   "CPU history, RAM, temp, battery, disk"),
    ("network",    "网络与SSH信息",  "Wi-Fi SSID, IP, SSH command, traffic"),
    ("terminal",   "独立终端/程序",  "Run foot/htop or any GUI app on top screen"),
    ("command",    "自定义命令输出", "Periodic shell command output"),
    ("text",       "自定义文字看板", "Custom banner / note text"),
    ("image",      "自定义图片壁纸", "Display custom PNG/JPG wallpaper"),
    ("ext_fb",     "共享帧缓冲复用", "Accept raw 320x240 RGB565 frames from apps"),
    ("nds_dual",   "NDS双屏协同模式", "Co-op top screen for Emby/NDS/dual-screen apps"),
    ("test_bars",  "彩条硬件校准",   "6-color bars, 3px border & pin diagnostics"),
]

TOP_MODE_IDS = [m[0] for m in TOP_MODES]
TOP_MODE_LABELS = {m[0]: m[1] for m in TOP_MODES}
TOP_MODE_DESCS = {m[0]: m[2] for m in TOP_MODES}

# Workbench selectable widgets for Top & Bottom screens (can be swapped 1-click!)
WORKBENCH_WIDGETS = [
    ("clock",     "大时钟"),
    ("stats",     "系统监控"),
    ("network",   "网络信息"),
    ("command",   "命令输出"),
    ("text",      "自定义文字"),
    ("image",     "自定义图片"),
    ("test_bars", "校准彩条"),
    ("desktop",   "桌面预览"),
]
WORKBENCH_IDS = [w[0] for w in WORKBENCH_WIDGETS]
WORKBENCH_LABELS = {w[0]: w[1] for w in WORKBENCH_WIDGETS}

LOWER_MIRROR_MODES = [
    ("normal", "保持原样"),
    ("dim",    "调暗省电(20%)"),
    ("off",    "熄灭下屏(0%)"),
]
LOWER_MIRROR_IDS = [m[0] for m in LOWER_MIRROR_MODES]
LOWER_MIRROR_LABELS = {m[0]: m[1] for m in LOWER_MIRROR_MODES}

DESKTOP_SCALES = [
    (1.0,   "100% (320x240)"),
    (0.667, "67% (480x360)"),
    (0.5,   "50% (640x480)"),
]

TERMINAL_PRESETS = [
    ("htop 系统监视器", "foot -f 'DejaVu Sans Mono:size=8' htop"),
    ("Bash 终端",       "foot -f 'DejaVu Sans Mono:size=8'"),
    ("实时系统日志",    "foot -f 'DejaVu Sans Mono:size=7' journalctl -f -n 30"),
    ("网络连接监控",    "foot -f 'DejaVu Sans Mono:size=8' watch -n 2 'ip -br a; echo; ss -tulpn'"),
]

DEFAULTS = {
    "enabled": True,
    "top_mode": "desktop",
    "lower_mirror_mode": "normal",
    "workbench_top": "stats",
    "workbench_bottom": "clock",
    "backlight_on": True,
    "brightness": 100,          # 10..100 software brightness
    "rotation": 0,              # 0, 90, 180, 270 relative to standard landscape (MADCTL=0x28)
    "bgr": True,                # ILI9341 BGR order (True verified on Prokuon panel)
    "invert": False,            # INVOFF (False verified on Prokuon panel)
    "fps": 15,                  # 5, 10, 15, 20, 30
    "spi_mhz": 32,              # SPI clock in userspace mode (16, 24, 32, 40)
    "desktop_scale": 0.667,     # Wayland scale on SPI-X desktop mode (1.0, 0.667, 0.5)
    "terminal_command": "foot -f 'DejaVu Sans Mono:size=8' htop",
    "terminal_scale": 1,        # 1 = 320x240, 2 = 640x480 (cage mode)
    "command": "uptime -p && echo && df -h /",
    "text": "CardputerZero\nProkuon Top Screen",
    "image": "~/Pictures/prokuon.png",
    "rotate_cycle": False,      # Optional auto-cycle between clock/stats/network
    "rotate_seconds": 15,
}


def ensure_dirs() -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    try:
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(user, dict):
            for k, v in user.items():
                if k in cfg:
                    cfg[k] = v
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: dict) -> None:
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(CONFIG_PATH)


def read_state() -> dict:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_state(data: dict) -> None:
    ensure_dirs()
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def write_override(data: dict | None) -> None:
    ensure_dirs()
    if data is None:
        try:
            OVERRIDE_PATH.unlink()
        except FileNotFoundError:
            pass
        return
    tmp = OVERRIDE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(OVERRIDE_PATH)


def read_active_override() -> dict | None:
    try:
        data = json.loads(OVERRIDE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = int(data.get("pid") or 0)
    if pid <= 0 or not os.path.exists(f"/proc/{pid}"):
        try:
            OVERRIDE_PATH.unlink()
        except OSError:
            pass
        return None
    # Also guard against stale overrides older than 30s without heartbeat
    ts = float(data.get("ts") or 0)
    if ts and time.time() - ts > 30:
        return None
    return data


def write_lease(data: dict | None) -> None:
    """Acquire or release a cooperative Top-Screen lease for external apps (Emby/NDS/games)."""
    ensure_dirs()
    if data is None:
        try:
            LEASE_PATH.unlink()
        except FileNotFoundError:
            pass
        return
    tmp = LEASE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(LEASE_PATH)


def read_active_lease() -> dict | None:
    """Return active cooperative lease if its owner PID is still alive."""
    try:
        data = json.loads(LEASE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid = int(data.get("pid") or 0)
    if pid <= 0 or not os.path.exists(f"/proc/{pid}"):
        try:
            LEASE_PATH.unlink()
        except OSError:
            pass
        return None
    return data


def read_lower_backlight() -> int | None:
    try:
        return int(Path(LOWER_BL_PATH).read_text().strip())
    except (OSError, ValueError):
        return None


def write_lower_backlight(val: int) -> bool:
    try:
        max_v = 100
        try:
            max_v = int(Path(LOWER_BL_MAX_PATH).read_text().strip())
        except (OSError, ValueError):
            pass
        clamped = max(0, min(max_v, int(val)))
        Path(LOWER_BL_PATH).write_text(f"{clamped}\n")
        return True
    except OSError:
        return False


def find_internal_fb() -> str:
    """Locate CardputerZero's internal 320x170 ST7789V framebuffer reliably."""
    if os.path.exists("/dev/fb_lcd"):
        return "/dev/fb_lcd"
    try:
        for line in Path("/proc/fb").read_text().splitlines():
            parts = line.split(None, 1)
            if len(parts) == 2 and "st7789" in parts[1].lower():
                return f"/dev/fb{parts[0]}"
    except OSError:
        pass
    return "/dev/fb0"


def find_prokuon_drm_info() -> dict:
    """Detect whether the Prokuon ILI9341 kernel DRM/fbdev standard display is active."""
    info = {
        "drm_card": None,
        "fb_dev": None,
        "backlight": UPPER_BL_PATH if os.path.exists(UPPER_BL_PATH) else None,
        "wayland_display": find_desktop_wayland_socket(),
        "x11_display": find_desktop_x11_display(),
        "wayland_output": None,
        "spidev_available": os.path.exists(f"/dev/spidev{SPI_BUS}.{SPI_DEV}"),
        "ext_5v": None,
    }
    try:
        info["ext_5v"] = int(Path(EXT_5V_PATH).read_text().strip()) > 0
    except (OSError, ValueError):
        pass

    by_path = "/dev/dri/by-path/platform-3f204000.spi-cs-1-card"
    if os.path.exists(by_path):
        info["drm_card"] = os.path.realpath(by_path)

    # Identify fb device backing spi0.1 (distinct from internal fb_lcd)
    internal_real = os.path.realpath(find_internal_fb())
    for fb_dir in sorted(glob.glob("/sys/class/graphics/fb*")):
        fb_name = os.path.basename(fb_dir)
        dev_path = f"/dev/{fb_name}"
        if os.path.realpath(dev_path) == internal_real:
            continue
        try:
            dev_real = os.path.realpath(os.path.join(fb_dir, "device"))
            if "spi0.1" in dev_real:
                info["fb_dev"] = dev_path
                break
        except OSError:
            pass
    if info["fb_dev"] is None and os.path.exists("/dev/fb_prokuon"):
        info["fb_dev"] = "/dev/fb_prokuon"

    if info["wayland_display"]:
        info["wayland_output"] = find_wayland_spi_output(info["wayland_display"])

    return info


def find_desktop_wayland_socket() -> str | None:
    rt = runtime_dir()
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            if comm not in ("wf-panel-pi", "pcmanfm-pi", "labwc"):
                continue
            raw = Path(f"/proc/{pid}/environ").read_bytes()
            for item in raw.split(b"\0"):
                if item.startswith(b"WAYLAND_DISPLAY="):
                    sock = item.split(b"=", 1)[1].decode("utf-8", "ignore")
                    if sock and os.path.exists(os.path.join(rt, sock)):
                        return sock
        except OSError:
            continue
    for cand in ("wayland-1", "wayland-0"):
        if os.path.exists(os.path.join(rt, cand)):
            return cand
    return None


def find_desktop_x11_display() -> str | None:
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            comm = Path(f"/proc/{pid}/comm").read_text().strip()
            if comm not in ("wf-panel-pi", "pcmanfm-pi", "labwc"):
                continue
            raw = Path(f"/proc/{pid}/environ").read_bytes()
            for item in raw.split(b"\0"):
                if item.startswith(b"DISPLAY="):
                    val = item.split(b"=", 1)[1].decode("utf-8", "ignore")
                    if val:
                        return val
        except OSError:
            continue
    return None


def find_wayland_spi_output(wayland_display: str) -> str | None:
    env = dict(os.environ, XDG_RUNTIME_DIR=runtime_dir(), WAYLAND_DISPLAY=wayland_display)
    try:
        r = subprocess.run(["wlr-randr"], env=env, capture_output=True, text=True, timeout=3)
        if r.returncode != 0:
            return None
        for line in r.stdout.splitlines():
            if not line or line[0].isspace():
                continue
            name = line.split()[0]
            if name.startswith("SPI-"):
                return name
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def daemon_pid() -> int | None:
    try:
        pid = int(PID_PATH.read_text().strip())
        if pid > 1 and os.path.exists(f"/proc/{pid}"):
            cmd = Path(f"/proc/{pid}/cmdline").read_bytes().decode("utf-8", "ignore")
            if "daemon.py" in cmd and PKG_NAME in cmd:
                return pid
    except (OSError, ValueError):
        pass
    return None


def start_daemon(app_dir: str | None = None) -> bool:
    if daemon_pid() is not None:
        return True
    ensure_dirs()
    base = app_dir or os.path.dirname(os.path.abspath(__file__))
    daemon_py = os.path.join(base, "daemon.py")
    log_f = open(LOG_PATH, "a", encoding="utf-8")
    env = dict(os.environ, XDG_RUNTIME_DIR=runtime_dir())
    subprocess.Popen(
        ["/usr/bin/python3", daemon_py],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log_f,
        stderr=log_f,
        start_new_session=True,
    )
    for _ in range(20):
        time.sleep(0.1)
        if daemon_pid() is not None:
            return True
    return False


def stop_daemon() -> bool:
    pid = daemon_pid()
    if pid is None:
        return True
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return True
    for _ in range(30):
        time.sleep(0.1)
        if not os.path.exists(f"/proc/{pid}"):
            return True
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return True


def is_autostart_enabled() -> bool:
    return AUTOSTART_PATH.is_file()


def set_autostart(enabled: bool, app_dir: str | None = None) -> None:
    if not enabled:
        try:
            AUTOSTART_PATH.unlink()
        except FileNotFoundError:
            pass
        return
    AUTOSTART_DIR.mkdir(parents=True, exist_ok=True)
    base = app_dir or os.path.dirname(os.path.abspath(__file__))
    daemon_py = os.path.join(base, "daemon.py")
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Prokuon Screen Daemon\n"
        "Comment=Initialize and drive Prokuon ILI9341 top extension screen\n"
        f"Exec=/usr/bin/python3 {daemon_py}\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    AUTOSTART_PATH.write_text(content, encoding="utf-8")
