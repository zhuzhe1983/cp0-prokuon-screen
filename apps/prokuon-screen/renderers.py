"""Adaptive renderers for both Prokuon Top Screen (320x240) and CardputerZero Bottom Screen (320x170).

All widgets adapt cleanly to either (320, 240) or (320, 170) so they can be placed
on either screen and swapped instantaneously in Dual-Screen Workbench mode.
"""
from __future__ import annotations

import io
import os
import socket
import subprocess
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

import config

FONT_CJK_REG = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_CJK_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_SANS_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}

BG = (12, 16, 24)
CARD = (22, 29, 43)
BORDER = (46, 59, 82)
ACCENT = (56, 178, 255)
GREEN = (72, 224, 136)
AMBER = (250, 190, 56)
RED = (248, 102, 102)
PURPLE = (176, 120, 255)
TEXT = (240, 244, 252)
MUTED = (146, 158, 180)


def get_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    key = ("m" if mono else ("b" if bold else "r"), size)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    candidates = (
        [FONT_MONO, FONT_CJK_REG]
        if mono
        else ([FONT_CJK_BOLD, FONT_SANS_BOLD, FONT_CJK_REG] if bold else [FONT_CJK_REG, FONT_MONO])
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                f = ImageFont.truetype(path, size)
                _FONT_CACHE[key] = f
                return f
            except OSError:
                continue
    f = ImageFont.load_default()
    _FONT_CACHE[key] = f
    return f


class Telemetry:
    """Lightweight non-blocking system metrics sampler."""

    def __init__(self) -> None:
        self._last_cpu = None
        self._cpu_pct = 0.0
        self.cpu_history: list[float] = [0.0] * 40
        self._last_net = None
        self._net_rx_kbs = 0.0
        self._net_tx_kbs = 0.0
        self._last_slow_t = 0.0
        self._ssid = ""
        self._ip = ""
        self._cmd_cache: dict[str, tuple[float, str]] = {}

    def sample(self) -> dict:
        now = time.time()
        # CPU %
        try:
            parts = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:8]]
            idle = parts[3] + parts[4]
            total = sum(parts)
            if self._last_cpu is not None:
                dt = total - self._last_cpu[0]
                di = idle - self._last_cpu[1]
                if dt > 0:
                    self._cpu_pct = max(0.0, min(100.0, 100.0 * (1.0 - di / dt)))
            self._last_cpu = (total, idle)
        except OSError:
            pass
        self.cpu_history.append(self._cpu_pct)
        if len(self.cpu_history) > 48:
            self.cpu_history.pop(0)

        # Memory
        mem_total, mem_avail = 1, 0
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if line.startswith("MemTotal:"):
                    mem_total = max(1, int(line.split()[1]))
                elif line.startswith("MemAvailable:"):
                    mem_avail = int(line.split()[1])
        except OSError:
            pass
        mem_used_mb = (mem_total - mem_avail) / 1024.0
        mem_total_mb = mem_total / 1024.0
        mem_pct = 100.0 * (mem_total - mem_avail) / mem_total

        # Temp
        temp_c = None
        try:
            temp_c = int(Path("/sys/class/thermal/thermal_zone0/temp").read_text().strip()) / 1000.0
        except (OSError, ValueError):
            pass

        # Battery (graceful when running USB-only)
        batt_pct = None
        batt_status = "USB"
        for ps in sorted(Path("/sys/class/power_supply").glob("*")):
            try:
                cap = (ps / "capacity").read_text().strip()
                if cap:
                    batt_pct = int(cap)
                    batt_status = (ps / "status").read_text().strip() or "BAT"
                    break
            except (OSError, ValueError):
                continue

        # Disk root
        disk_pct = 0.0
        try:
            st = os.statvfs("/")
            total_b = st.f_blocks * st.f_frsize
            free_b = st.f_bavail * st.f_frsize
            if total_b > 0:
                disk_pct = 100.0 * (total_b - free_b) / total_b
        except OSError:
            pass

        # Network throughput
        try:
            rx, tx = 0, 0
            for line in Path("/proc/net/dev").read_text().splitlines()[2:]:
                if ":" not in line:
                    continue
                iface, rest = line.split(":", 1)
                if iface.strip() == "lo":
                    continue
                cols = rest.split()
                if len(cols) >= 9:
                    rx += int(cols[0])
                    tx += int(cols[8])
            if self._last_net is not None:
                dt = max(0.05, now - self._last_net[0])
                self._net_rx_kbs = max(0.0, (rx - self._last_net[1]) / 1024.0 / dt)
                self._net_tx_kbs = max(0.0, (tx - self._last_net[2]) / 1024.0 / dt)
            self._last_net = (now, rx, tx)
        except OSError:
            pass

        # Slow queries (SSID / IP) every 5s
        if now - self._last_slow_t >= 5.0:
            self._last_slow_t = now
            self._ip = self._detect_ip()
            self._ssid = self._detect_ssid()

        # Uptime
        uptime_s = 0
        try:
            uptime_s = int(float(Path("/proc/uptime").read_text().split()[0]))
        except (OSError, ValueError):
            pass

        return {
            "cpu": self._cpu_pct,
            "cpu_hist": list(self.cpu_history),
            "mem_used_mb": mem_used_mb,
            "mem_total_mb": mem_total_mb,
            "mem_pct": mem_pct,
            "temp_c": temp_c,
            "batt_pct": batt_pct,
            "batt_status": batt_status,
            "disk_pct": disk_pct,
            "ip": self._ip,
            "ssid": self._ssid,
            "rx_kbs": self._net_rx_kbs,
            "tx_kbs": self._net_tx_kbs,
            "hostname": socket.gethostname(),
            "uptime_s": uptime_s,
        }

    def run_command_cached(self, cmd: str, ttl: float = 3.0) -> str:
        now = time.time()
        hit = self._cmd_cache.get(cmd)
        if hit and now - hit[0] < ttl:
            return hit[1]
        try:
            r = subprocess.run(
                ["sh", "-c", cmd],
                capture_output=True,
                text=True,
                timeout=2.5,
            )
            out = (r.stdout or r.stderr or "(无输出)").strip()
        except Exception as e:
            out = f"执行失败: {e}"
        self._cmd_cache[cmd] = (now, out)
        return out

    @staticmethod
    def _detect_ip() -> str:
        try:
            r = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=2)
            ips = [x for x in r.stdout.split() if ":" not in x]
            if ips:
                return ips[0]
        except Exception:
            pass
        return "离线"

    @staticmethod
    def _detect_ssid() -> str:
        try:
            r = subprocess.run(["iwgetid", "-r"], capture_output=True, text=True, timeout=2)
            s = r.stdout.strip()
            if s:
                return s
        except Exception:
            pass
        return "未连接"


def _header(draw: ImageDraw.ImageDraw, w: int, title: str, right: str = "", accent=ACCENT) -> None:
    draw.rectangle([0, 0, w - 1, 24], fill=CARD)
    draw.rectangle([0, 0, 3, 24], fill=accent)
    draw.line([0, 24, w - 1, 24], fill=BORDER)
    draw.text((10, 4), title, font=get_font(12, bold=True), fill=TEXT)
    if right:
        f = get_font(11, mono=right.isascii())
        tw = draw.textlength(right, font=f)
        draw.text((w - tw - 8, 5), right, font=f, fill=MUTED)


def _bar(draw: ImageDraw.ImageDraw, x: int, y: int, bw: int, bh: int, pct: float, color) -> None:
    draw.rounded_rectangle([x, y, x + bw, y + bh], radius=3, fill=(32, 40, 56))
    fill_w = int(bw * max(0.0, min(100.0, pct)) / 100.0)
    if fill_w > 2:
        draw.rounded_rectangle([x, y, x + fill_w, y + bh], radius=3, fill=color)


def capture_internal_fb() -> Image.Image | None:
    """Read CardputerZero's internal 320x170 RGB565 framebuffer."""
    fb_path = config.find_internal_fb()
    try:
        fb_name = os.path.basename(os.path.realpath(fb_path))
        stride = int(Path(f"/sys/class/graphics/{fb_name}/stride").read_text().strip())
    except (OSError, ValueError):
        stride = config.BOT_W * 2
    try:
        with open(fb_path, "rb") as f:
            raw = f.read(stride * config.BOT_H)
        if len(raw) < stride * config.BOT_H:
            return None
        arr = np.frombuffer(raw, dtype="<u2").reshape((config.BOT_H, stride // 2))[:, : config.BOT_W]
        r = ((arr >> 11) & 0x1F) * 255 // 31
        g = ((arr >> 5) & 0x3F) * 255 // 63
        b = (arr & 0x1F) * 255 // 31
        rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
        return Image.fromarray(rgb, mode="RGB")
    except OSError:
        return None


def capture_wayland_screen(sock: str | None) -> Image.Image | None:
    if not sock:
        return None
    env = dict(os.environ, XDG_RUNTIME_DIR=config.runtime_dir(), WAYLAND_DISPLAY=sock)
    try:
        r = subprocess.run(["grim", "-c", "-t", "ppm", "-"], env=env, capture_output=True, timeout=3)
        if r.returncode == 0 and r.stdout:
            return Image.open(io.BytesIO(r.stdout)).convert("RGB")
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def fit_image(src: Image.Image, size: tuple[int, int], bg=(0, 0, 0)) -> Image.Image:
    im = src.copy()
    im.thumbnail(size, Image.BILINEAR)
    out = Image.new("RGB", size, bg)
    out.paste(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2))
    return out


def render_mirror_bar(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    fb = capture_internal_fb()
    if fb is not None:
        if h >= 240:
            # 320x170 exact 1:1 at top + crisp 70px telemetry deck at bottom!
            img.paste(fb, (0, 0))
            draw = ImageDraw.Draw(img)
            y0 = 170
            draw.rectangle([0, y0, w - 1, h - 1], fill=(14, 19, 30))
            draw.line([0, y0, w - 1, y0], fill=ACCENT, width=2)

            now_str = time.strftime("%H:%M:%S")
            date_str = time.strftime("%m-%d %a")
            draw.text((10, y0 + 8), now_str, font=get_font(22, bold=True, mono=True), fill=TEXT)
            draw.text((12, y0 + 40), date_str, font=get_font(12), fill=MUTED)

            # Right side telemetry pills
            rx = 148
            temp_s = f"{tel['temp_c']:.0f}°C" if tel["temp_c"] is not None else "--°C"
            batt_s = f"{tel['batt_pct']}%" if tel["batt_pct"] is not None else "USB"
            draw.text((rx, y0 + 8), f"CPU {tel['cpu']:4.0f}%  {temp_s}", font=get_font(12, mono=True), fill=GREEN)
            draw.text((rx, y0 + 26), f"RAM {tel['mem_pct']:4.0f}%  PWR {batt_s}", font=get_font(12, mono=True), fill=AMBER)
            draw.text((rx, y0 + 45), f"IP  {tel['ip']}", font=get_font(11, mono=True), fill=ACCENT)
        else:
            img = fit_image(fb, (w, h), bg=BG)
    else:
        draw = ImageDraw.Draw(img)
        _header(draw, w, "内屏镜像")
        draw.text((20, h // 2 - 10), "无法读取内屏 /dev/fb0", font=get_font(14), fill=RED)
    return img


def render_clock(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    big = h >= 200

    _header(draw, w, "PROKUON CLOCK", tel["hostname"], ACCENT)
    t_str = time.strftime("%H:%M")
    s_str = time.strftime(":%S")
    wday = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][time.localtime().tm_wday]
    d_str = time.strftime(f"%Y-%m-%d  {wday}")

    f_big = get_font(62 if big else 48, bold=True, mono=True)
    f_sec = get_font(26 if big else 20, bold=True, mono=True)
    tw = draw.textlength(t_str, font=f_big)
    sw = draw.textlength(s_str, font=f_sec)
    x0 = int((w - (tw + sw + 2)) / 2)
    y0 = 48 if big else 32
    draw.text((x0, y0), t_str, font=f_big, fill=TEXT)
    draw.text((x0 + tw + 2, y0 + (28 if big else 20)), s_str, font=f_sec, fill=ACCENT)

    f_date = get_font(15 if big else 13)
    dw = draw.textlength(d_str, font=f_date)
    draw.text(((w - dw) / 2, y0 + (78 if big else 58)), d_str, font=f_date, fill=MUTED)

    # Bottom info strip
    by = h - (44 if big else 32)
    draw.rounded_rectangle([10, by, w - 10, h - 8], radius=6, fill=CARD, outline=BORDER)
    temp_s = f"{tel['temp_c']:.1f}°C" if tel["temp_c"] is not None else "--"
    batt_s = f"{tel['batt_pct']}%" if tel["batt_pct"] is not None else "USB"
    info = f"CPU {tel['cpu']:.0f}%  {temp_s}  {batt_s}  {tel['ip']}"
    fi = get_font(12 if big else 11, mono=info.isascii())
    iw = draw.textlength(info, font=fi)
    draw.text(((w - iw) / 2, by + (10 if big else 5)), info, font=fi, fill=GREEN)
    return img


def render_stats(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    big = h >= 200

    up_h = tel["uptime_s"] // 3600
    up_m = (tel["uptime_s"] % 3600) // 60
    _header(draw, w, "系统实时监控", f"UP {up_h}h{up_m:02d}m", GREEN)

    y = 32
    f_lbl = get_font(12, bold=True)
    f_val = get_font(12, mono=True)

    # CPU + RAM + DISK bars
    rows = [
        ("CPU", tel["cpu"], f"{tel['cpu']:4.1f}%", ACCENT),
        ("RAM", tel["mem_pct"], f"{tel['mem_used_mb']:.0f}/{tel['mem_total_mb']:.0f}M", PURPLE),
        ("DSK", tel["disk_pct"], f"{tel['disk_pct']:4.1f}%", AMBER),
    ]
    for label, pct, txt, col in rows:
        draw.text((10, y), label, font=f_lbl, fill=TEXT)
        _bar(draw, 50, y + 3, 165, 11, pct, col)
        draw.text((222, y), txt, font=f_val, fill=col)
        y += 23 if big else 20

    # Extra row: Temp + Power
    temp_s = f"{tel['temp_c']:.1f}°C" if tel["temp_c"] is not None else "N/A"
    batt_s = f"{tel['batt_pct']}% ({tel['batt_status']})" if tel["batt_pct"] is not None else "USB 供电"
    draw.text((10, y + 2), f"温度: {temp_s}", font=get_font(12), fill=AMBER)
    draw.text((140, y + 2), f"电源: {batt_s}", font=get_font(12), fill=GREEN)
    y += 24 if big else 20

    # CPU sparkline graph
    gx0, gy0, gx1, gy1 = 10, y + 4, w - 10, h - 10
    if gy1 - gy0 >= 28:
        draw.rounded_rectangle([gx0, gy0, gx1, gy1], radius=5, fill=CARD, outline=BORDER)
        hist = tel["cpu_hist"]
        if len(hist) >= 2:
            pts = []
            gw = gx1 - gx0 - 8
            gh = gy1 - gy0 - 12
            for i, val in enumerate(hist):
                px = gx0 + 4 + int(gw * i / (len(hist) - 1))
                py = gy1 - 5 - int(gh * max(0.0, min(100.0, val)) / 100.0)
                pts.append((px, py))
            draw.line(pts, fill=ACCENT, width=2)
        draw.text((gx0 + 6, gy0 + 2), "CPU 历史曲线", font=get_font(10), fill=MUTED)
    return img


def render_network(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    big = h >= 200

    _header(draw, w, "网络与连接", tel["hostname"], PURPLE)
    y = 34
    items = [
        ("Wi-Fi", tel["ssid"], TEXT),
        ("IPv4",  tel["ip"], ACCENT),
        ("SSH",   f"ssh pi@{tel['ip']}" if tel["ip"] != "离线" else "--", GREEN),
        ("下载",  f"{tel['rx_kbs']:6.1f} KB/s", AMBER),
        ("上传",  f"{tel['tx_kbs']:6.1f} KB/s", PURPLE),
    ]
    step = 34 if big else 24
    for lbl, val, col in items:
        if y + 18 > h - 4:
            break
        draw.rounded_rectangle([10, y, w - 10, y + (28 if big else 20)], radius=5, fill=CARD, outline=BORDER)
        draw.text((18, y + (5 if big else 2)), lbl, font=get_font(12, bold=True), fill=MUTED)
        draw.text((74, y + (5 if big else 2)), val[:26], font=get_font(12, mono=val.isascii()), fill=col)
        y += step
    return img


def render_command(size: tuple[int, int], cfg: dict, tel: dict, telemetry: Telemetry) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (8, 12, 18))
    draw = ImageDraw.Draw(img)
    cmd = str(cfg.get("command") or "uptime -p").strip()
    _header(draw, w, f"$ {cmd[:28]}", time.strftime("%H:%M:%S"), GREEN)
    out = telemetry.run_command_cached(cmd, ttl=3.0)
    f = get_font(11, mono=out.isascii())
    y = 30
    for raw_line in out.splitlines():
        line = raw_line
        while len(line) > 42:
            draw.text((8, y), line[:42], font=f, fill=(196, 240, 206))
            line = line[42:]
            y += 14
            if y > h - 14:
                return img
        draw.text((8, y), line, font=f, fill=(196, 240, 206))
        y += 14
        if y > h - 14:
            break
    return img


def render_text(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    _header(draw, w, "自定义看板", time.strftime("%H:%M"), AMBER)
    text = str(cfg.get("text") or "CardputerZero\nProkuon Top Screen")
    lines = [ln for ln in text.replace("\\n", "\n").splitlines() if ln.strip()] or ["Prokuon Screen"]
    fsize = 24 if len(lines) <= 2 and h >= 200 else 18
    f = get_font(fsize, bold=True)
    total_h = len(lines) * (fsize + 10)
    y = max(32, (h + 24 - total_h) // 2)
    for idx, line in enumerate(lines[:6]):
        tw = draw.textlength(line, font=f)
        col = ACCENT if idx == 0 else TEXT
        draw.text((max(8, (w - tw) / 2), y), line, font=f, fill=col)
        y += fsize + 10
    return img


def render_image_page(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    path = os.path.expanduser(str(cfg.get("image") or "~/Pictures/prokuon.png"))
    try:
        src = Image.open(path).convert("RGB")
        return fit_image(src, (w, h), bg=(0, 0, 0))
    except OSError:
        img = Image.new("RGB", (w, h), BG)
        draw = ImageDraw.Draw(img)
        _header(draw, w, "自定义图片", "", PURPLE)
        draw.text((16, h // 2 - 20), "未找到图片文件:", font=get_font(13, bold=True), fill=AMBER)
        draw.text((16, h // 2 + 4), path[-34:], font=get_font(11, mono=True), fill=MUTED)
        return img


def render_ext_fb(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    w, h = size
    fb_file = config.shared_fb_path()
    expected = config.TOP_W * config.TOP_H * 2
    try:
        st = os.stat(fb_file)
        if st.st_size >= expected and (time.time() - st.st_mtime) < 30:
            raw = Path(fb_file).read_bytes()[:expected]
            arr = np.frombuffer(raw, dtype="<u2").reshape((config.TOP_H, config.TOP_W))
            r = ((arr >> 11) & 0x1F) * 255 // 31
            g = ((arr >> 5) & 0x3F) * 255 // 63
            b = (arr & 0x1F) * 255 // 31
            rgb = np.stack([r, g, b], axis=-1).astype(np.uint8)
            im = Image.fromarray(rgb, mode="RGB")
            return im if (w, h) == (config.TOP_W, config.TOP_H) else fit_image(im, (w, h), BG)
    except OSError:
        pass

    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    _header(draw, w, "共享帧缓冲等待写入", "RGB565", ACCENT)
    draw.text((12, 38), "第三方软件可直接写入 320x240 RGB565:", font=get_font(12), fill=TEXT)
    draw.rounded_rectangle([10, 62, w - 10, 92], radius=5, fill=CARD, outline=ACCENT)
    draw.text((16, 70), fb_file, font=get_font(11, mono=True), fill=GREEN)
    if h >= 200:
        draw.text((12, 108), "如已安装内核扩展屏驱动，也可直接使用:", font=get_font(12), fill=MUTED)
        draw.text((16, 132), "• WAYLAND_DISPLAY=wayland-1", font=get_font(11, mono=True), fill=AMBER)
        draw.text((16, 152), "• DISPLAY=:1  (X11 / XWayland)", font=get_font(11, mono=True), fill=AMBER)
        draw.text((16, 172), "• /dev/fb_prokuon  (/dev/fb1)", font=get_font(11, mono=True), fill=AMBER)
        draw.text((16, 192), "• /dev/dri/prokuon-ext", font=get_font(11, mono=True), fill=AMBER)
    return img


def render_test_bars(size: tuple[int, int], cfg: dict, tel: dict, backend_kind: str = "") -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (18, 22, 34))
    draw = ImageDraw.Draw(img)
    bars = [
        ("RED",   (255, 0, 0)),
        ("GREEN", (0, 255, 0)),
        ("BLUE",  (0, 0, 255)),
        ("WHITE", (255, 255, 255)),
        ("YELLO", (255, 255, 0)),
        ("CYAN",  (0, 255, 255)),
    ]
    bar_h = h // 2
    bw = w // len(bars)
    for i, (lbl, col) in enumerate(bars):
        x0 = i * bw
        x1 = (i + 1) * bw if i < len(bars) - 1 else w
        draw.rectangle([x0, 0, x1 - 1, bar_h], fill=col)
        tc = (0, 0, 0) if sum(col) > 380 else (255, 255, 255)
        draw.text((x0 + 6, bar_h // 2 - 6), lbl, font=get_font(11, bold=True), fill=tc)

    draw.rectangle([0, 0, w - 1, h - 1], outline=(255, 255, 255), width=3)
    draw.text((8, 6), "TL", font=get_font(11, bold=True), fill=(0, 0, 0))
    draw.text((w - 26, 6), "TR", font=get_font(11, bold=True), fill=(0, 0, 0))
    draw.text((8, h - 18), "BL", font=get_font(11, bold=True), fill=TEXT)
    draw.text((w - 26, h - 18), "BR", font=get_font(11, bold=True), fill=TEXT)

    y = bar_h + 10
    draw.text((18, y), f"Prokuon ILI9341 {w}x{h}", font=get_font(18 if h >= 200 else 15, bold=True), fill=TEXT)
    mode_tag = "DRM标准屏" if backend_kind == "drm_wayland" else "SPI0.1直驱"
    draw.text((18, y + 28), f"驱动: {mode_tag}  旋转:{cfg.get('rotation', 0)}°  BGR:{'开' if cfg.get('bgr', True) else '关'}",
              font=get_font(12), fill=GREEN)
    if h >= 200:
        draw.text((18, y + 50), "DC=G22 CLK=G11 MO=G10 CS1=G7", font=get_font(11, mono=True), fill=MUTED)
        draw.text((18, y + 68), "RES=G14 BLK=G15 5V=ext_5v_out", font=get_font(11, mono=True), fill=MUTED)
    return img


def render_nds_dual_standby(size: tuple[int, int], cfg: dict, tel: dict, backend_kind: str = "") -> Image.Image:
    """Standby/ready screen for NDS-style dual-screen games and StreamPlayer Emby playback."""
    w, h = size
    # If a third-party app recently wrote to shared_fb, show it immediately!
    fb_file = config.shared_fb_path()
    expected = config.TOP_W * config.TOP_H * 2
    try:
        st = os.stat(fb_file)
        if st.st_size >= expected and (time.time() - st.st_mtime) < 10:
            return render_ext_fb(size, cfg, tel)
    except OSError:
        pass

    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    _header(draw, w, "NDS / Emby 双屏协同就绪", "320x240 4:3", GREEN)

    # Stylized NDS clamshell dual-screen diagram
    draw.rounded_rectangle([14, 34, 152, 128], radius=6, fill=CARD, outline=ACCENT, width=2)
    draw.text((24, 42), "上屏 2.8\" (320x240)", font=get_font(11, bold=True), fill=ACCENT)
    draw.text((24, 62), "• Emby 大屏视频播放", font=get_font(11), fill=TEXT)
    draw.text((24, 80), "• NDS 主画面 (4:3 满屏)", font=get_font(11), fill=TEXT)
    draw.text((24, 98), "• 30Hz DRM / Wayland", font=get_font(10), fill=GREEN)

    draw.rounded_rectangle([166, 34, w - 14, 128], radius=6, fill=CARD, outline=GREEN, width=2)
    draw.text((176, 42), "下屏 1.9\" (320x170)", font=get_font(11, bold=True), fill=GREEN)
    draw.text((176, 62), "• 播放进度 & 控制条", font=get_font(11), fill=TEXT)
    draw.text((176, 80), "• NDS 副屏 / 地图栏", font=get_font(11), fill=TEXT)
    draw.text((176, 98), "• 实体键盘实时操控", font=get_font(10), fill=AMBER)

    if h >= 200:
        draw.rounded_rectangle([14, 140, w - 14, h - 12], radius=6, fill=(18, 25, 38), outline=BORDER)
        draw.text((22, 148), "打开 StreamPlayer 播放 Emby 自动接管上屏", font=get_font(11, bold=True), fill=AMBER)
        draw.text((22, 168), "协议租约: ~/.cache/prokuon-screen/lease.json", font=get_font(10), fill=MUTED)
        draw.text((22, 186), f"共享FB: {fb_file}", font=get_font(10), fill=ACCENT)
        draw.text((22, 204), "Hardware & 3D Shell: github.com/Prokuon", font=get_font(10), fill=GREEN)
    return img


def render_desktop_preview(size: tuple[int, int], cfg: dict, tel: dict) -> Image.Image:
    sock = config.find_desktop_wayland_socket()
    shot = capture_wayland_screen(sock)
    if shot is not None:
        return fit_image(shot, size, bg=(0, 0, 0))
    w, h = size
    img = Image.new("RGB", (w, h), BG)
    draw = ImageDraw.Draw(img)
    _header(draw, w, "树莓派桌面", "", ACCENT)
    draw.text((18, h // 2 - 8), "未检测到 labwc Wayland 会话", font=get_font(13), fill=RED)
    return img


def render_widget(
    mode: str,
    size: tuple[int, int],
    cfg: dict,
    tel: dict,
    telemetry: Telemetry,
    backend_kind: str = "",
    cage_socket: str | None = None,
) -> Image.Image:
    if mode == "mirror_bar":
        return render_mirror_bar(size, cfg, tel)
    if mode == "clock":
        return render_clock(size, cfg, tel)
    if mode == "stats":
        return render_stats(size, cfg, tel)
    if mode == "network":
        return render_network(size, cfg, tel)
    if mode == "command":
        return render_command(size, cfg, tel, telemetry)
    if mode == "text":
        return render_text(size, cfg, tel)
    if mode == "image":
        return render_image_page(size, cfg, tel)
    if mode == "ext_fb":
        return render_ext_fb(size, cfg, tel)
    if mode == "nds_dual":
        return render_nds_dual_standby(size, cfg, tel, backend_kind=backend_kind)
    if mode == "test_bars":
        return render_test_bars(size, cfg, tel, backend_kind=backend_kind)
    if mode == "desktop":
        return render_desktop_preview(size, cfg, tel)
    if mode == "terminal":
        shot = capture_wayland_screen(cage_socket)
        if shot is not None:
            return fit_image(shot, size, bg=(0, 0, 0))
        w, h = size
        img = Image.new("RGB", (w, h), BG)
        draw = ImageDraw.Draw(img)
        _header(draw, w, "独立终端/程序", "启动中", ACCENT)
        draw.text((16, h // 2 - 8), str(cfg.get("terminal_command") or "")[:36], font=get_font(11, mono=True), fill=GREEN)
        return img
    return render_clock(size, cfg, tel)
