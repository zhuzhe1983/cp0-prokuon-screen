#!/usr/bin/env python3
"""Background daemon for Prokuon ILI9341 top extension screen on CardputerZero.

- Runs 100% as non-root user (started via ~/.config/autostart/prokuon-screen.desktop
  or directly from the launcher settings app).
- Auto-detects standard kernel DRM/Wayland extended display vs zero-root SPI0.1.
- Supports instant live config reload and Dual-Screen Workbench overrides.
- Safely restores lower built-in screen backlight on mode change or exit.
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
import display_backend  # noqa: E402
import renderers  # noqa: E402


class TerminalRunner:
    """Runs a terminal or GUI command either natively on labwc SPI-* or in headless cage."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.key = None
        self.cage_socket: str | None = None
        self.next_try = 0.0

    def ensure(self, wanted: bool, cmd: str, native_wayland: str | None, scale: int = 1) -> None:
        cmd = (cmd or "").strip()
        key = (cmd, native_wayland, scale)
        if not wanted or not cmd:
            self.stop()
            return
        if self.proc is not None and self.proc.poll() is None and key == self.key:
            return
        if self.proc is not None and self.proc.poll() is not None:
            self.proc = None
            self.cage_socket = None
            self.next_try = time.time() + 3.0
        if self.proc is not None and key != self.key:
            self.stop()
        if self.proc is None and time.time() >= self.next_try:
            self._start(cmd, native_wayland, scale)

    def _start(self, cmd: str, native_wayland: str | None, scale: int) -> None:
        rt = config.runtime_dir()
        self.key = (cmd, native_wayland, scale)
        self.cage_socket = None
        if native_wayland:
            # Launch directly on the real Wayland SPI-* extended screen!
            launch_cmd = cmd
            if launch_cmd.startswith("foot ") and "--fullscreen" not in launch_cmd and "-F" not in launch_cmd:
                launch_cmd = launch_cmd.replace("foot ", "foot -F ", 1)
            elif launch_cmd == "foot":
                launch_cmd = "foot -F"
            env = dict(os.environ, XDG_RUNTIME_DIR=rt, WAYLAND_DISPLAY=native_wayland)
            x11 = config.find_desktop_x11_display()
            if x11:
                env["DISPLAY"] = x11
            try:
                self.proc = subprocess.Popen(
                    ["sh", "-c", launch_cmd],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
            except OSError:
                self.next_try = time.time() + 5.0
            return

        # Userspace SPI mode: run inside headless cage compositor
        env = dict(
            os.environ,
            XDG_RUNTIME_DIR=rt,
            WLR_BACKENDS="headless",
            WLR_LIBINPUT_NO_DEVICES="1",
            WLR_RENDERER="pixman",
        )
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("DISPLAY", None)
        try:
            self.proc = subprocess.Popen(
                ["cage", "--", "sh", "-c", cmd],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            self.next_try = time.time() + 5.0
            return

        # Discover cage's Wayland socket from child environ
        deadline = time.time() + 5.0
        while time.time() < deadline and self.cage_socket is None and self.proc.poll() is None:
            time.sleep(0.15)
            for child in self._children(self.proc.pid):
                try:
                    raw = Path(f"/proc/{child}/environ").read_bytes()
                    for item in raw.split(b"\0"):
                        if item.startswith(b"WAYLAND_DISPLAY="):
                            self.cage_socket = item.split(b"=", 1)[1].decode("utf-8", "ignore")
                            break
                except OSError:
                    continue
        if self.cage_socket:
            w = config.TOP_W * (2 if scale >= 2 else 1)
            h = config.TOP_H * (2 if scale >= 2 else 1)
            renv = dict(os.environ, XDG_RUNTIME_DIR=rt, WAYLAND_DISPLAY=self.cage_socket)
            try:
                subprocess.run(
                    ["wlr-randr", "--output", "HEADLESS-1", "--custom-mode", f"{w}x{h}"],
                    env=renv,
                    capture_output=True,
                    timeout=3,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    @staticmethod
    def _children(pid: int) -> list[int]:
        out: list[int] = []
        task_dir = f"/proc/{pid}/task"
        if not os.path.isdir(task_dir):
            return out
        for t in os.listdir(task_dir):
            try:
                out.extend(int(x) for x in Path(f"{task_dir}/{t}/children").read_text().split())
            except (OSError, ValueError):
                pass
        return out

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            try:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            except OSError:
                try:
                    self.proc.terminate()
                except OSError:
                    pass
            try:
                self.proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                except OSError:
                    pass
        self.proc = None
        self.cage_socket = None
        self.key = None


class LowerBacklightGuard:
    """Dims or turns off the lower built-in LCD only while mirroring (and not inside settings UI)."""

    def __init__(self) -> None:
        self._saved: int | None = None
        self._applied_mode: str = "normal"

    def update(self, want_mode: str) -> None:
        if want_mode == self._applied_mode:
            return
        if want_mode == "normal":
            self.restore()
            return
        if self._saved is None:
            cur = config.read_lower_backlight()
            if cur is not None and cur > 0:
                self._saved = cur
        target = 20 if want_mode == "dim" else 0
        if config.write_lower_backlight(target):
            self._applied_mode = want_mode

    def restore(self) -> None:
        if self._saved is not None:
            config.write_lower_backlight(self._saved)
            self._saved = None
        self._applied_mode = "normal"


class ProkuonDaemon:
    def __init__(self) -> None:
        self.running = True
        self.cfg = config.load_config()
        self.cfg_mtime = self._mtime(config.CONFIG_PATH)
        self.telemetry = renderers.Telemetry()
        self.term = TerminalRunner()
        self.lower_bl = LowerBacklightGuard()
        self.backend = None
        self._last_reinit_token = 0.0
        self._last_state_t = 0.0
        self._last_tel_t = 0.0
        self._tel = self.telemetry.sample()
        self._last_draw_t = 0.0
        self._last_mode = None
        self._last_shared_fb_mtime = 0.0
        self._fps_actual = 0.0
        self._frame_count = 0
        self._fps_t0 = time.time()

    @staticmethod
    def _mtime(path: Path) -> float:
        try:
            return path.stat().st_mtime
        except OSError:
            return 0.0

    def _reload_config(self) -> bool:
        mt = self._mtime(config.CONFIG_PATH)
        if mt != self.cfg_mtime:
            self.cfg_mtime = mt
            self.cfg = config.load_config()
            if self.backend is not None:
                self.backend.apply_settings(self.cfg)
            return True
        return False

    def _ensure_shared_fb_file(self) -> None:
        fb_path = Path(config.shared_fb_path())
        expected = config.TOP_W * config.TOP_H * 2
        try:
            if not fb_path.exists() or fb_path.stat().st_size != expected:
                fb_path.write_bytes(b"\x00" * expected)
                os.chmod(fb_path, 0o660)
                os.utime(fb_path, (0, 0))
        except OSError:
            pass

    def _write_heartbeat(self, ok: bool, mode: str, err: str = "") -> None:
        drm = config.find_prokuon_drm_info()
        config.write_state(
            {
                "running": True,
                "pid": os.getpid(),
                "ok": ok,
                "backend": self.backend.kind if self.backend else "none",
                "active_mode": mode,
                "fps_actual": round(self._fps_actual, 1),
                "drm_card": drm.get("drm_card"),
                "fb_dev": drm.get("fb_dev"),
                "wayland_display": drm.get("wayland_display"),
                "wayland_output": drm.get("wayland_output"),
                "x11_display": drm.get("x11_display"),
                "shared_fb": config.shared_fb_path(),
                "error": err,
                "ts": time.time(),
            }
        )

    def _active_mode_and_ui_open(self) -> tuple[str, bool, float]:
        ov = config.read_active_override()
        ui_open = bool(ov and ov.get("ui_open"))
        reinit_tok = float(ov.get("reinit_token") or 0.0) if ov else 0.0
        if ov and ov.get("top_mode"):
            return str(ov["top_mode"]), ui_open, reinit_tok
        return str(self.cfg.get("top_mode") or "desktop"), ui_open, reinit_tok

    def run(self) -> None:
        config.ensure_dirs()
        config.PID_PATH.write_text(f"{os.getpid()}\n", encoding="utf-8")
        self._ensure_shared_fb_file()

        try:
            while self.running:
                if self.backend is None:
                    try:
                        self.backend = display_backend.open_best_backend(self.cfg)
                        print(f"[prokuon-daemon] opened backend: {self.backend.kind}", flush=True)
                        self._write_heartbeat(True, str(self.cfg.get("top_mode") or "desktop"))
                    except Exception as e:
                        print(f"[prokuon-daemon] waiting for screen: {e}", flush=True)
                        self._write_heartbeat(False, "none", str(e))
                        time.sleep(2.5)
                        continue

                try:
                    self._tick()
                except Exception as e:
                    print(f"[prokuon-daemon] backend error: {e}", flush=True)
                    self._write_heartbeat(False, "error", str(e))
                    try:
                        self.backend.close()
                    except Exception:
                        pass
                    self.backend = None
                    self.term.stop()
                    time.sleep(1.5)
        finally:
            self.lower_bl.restore()
            self.term.stop()
            if self.backend is not None:
                try:
                    self.backend.close()
                except Exception:
                    pass
            try:
                config.write_state({"running": False, "ts": time.time()})
            except Exception:
                pass
            try:
                if config.PID_PATH.exists() and config.PID_PATH.read_text().strip() == str(os.getpid()):
                    config.PID_PATH.unlink()
            except OSError:
                pass

    def _tick(self) -> None:
        now = time.time()
        cfg_changed = self._reload_config()
        lease = config.read_active_lease()
        if lease is not None:
            self._handle_lease(lease, now)
            return

        mode, ui_open, reinit_tok = self._active_mode_and_ui_open()

        # Check if backend topology changed (e.g., user loaded/unloaded kernel DRM overlay live!)
        if int(now) % 3 == 0 and now - self._last_state_t >= 2.5:
            drm = config.find_prokuon_drm_info()
            want_drm = bool(drm.get("drm_card") and drm.get("wayland_display") and drm.get("wayland_output"))
            if want_drm and self.backend.kind != "drm_wayland":
                raise RuntimeError("Switching to kernel DRM standard display")
            if not want_drm and self.backend.kind == "drm_wayland" and drm.get("spidev_available"):
                raise RuntimeError("Switching to userspace SPI0.1 display")

        # Handle explicit reinit request from settings UI
        if reinit_tok > self._last_reinit_token:
            self._last_reinit_token = reinit_tok
            self.backend.reinit(self.cfg)
            self._last_draw_t = 0.0

        # Refresh telemetry at 1 Hz
        if now - self._last_tel_t >= 1.0:
            self._tel = self.telemetry.sample()
            self._last_tel_t = now

        # Lower screen backlight dimming during mirror_bar when settings UI is closed
        if mode == "mirror_bar" and not ui_open and self.cfg.get("backlight_on", True):
            self.lower_bl.update(str(self.cfg.get("lower_mirror_mode") or "normal"))
        else:
            self.lower_bl.update("normal")

        # Handle backlight OFF cleanly
        if not self.cfg.get("backlight_on", True):
            self.backend.set_backlight(False)
            self.term.stop()
            if now - self._last_state_t >= 2.0:
                self._write_heartbeat(True, "off")
                self._last_state_t = now
            time.sleep(0.25)
            return

        self.backend.set_backlight(True)

        # Native DRM/Wayland passthrough modes: desktop & native terminal
        if self.backend.kind == "drm_wayland" and mode == "desktop":
            mode_changed = (self._last_mode != mode)
            self.term.stop()
            self.backend.release_to_desktop(self.cfg)
            self._last_mode = mode
            if cfg_changed or mode_changed or now - self._last_state_t >= 2.0:
                self._fps_actual = 30.0
                self._write_heartbeat(True, mode)
                self._last_state_t = now
            time.sleep(0.15)
            return

        if self.backend.kind == "drm_wayland" and mode == "terminal":
            self.backend.release_to_desktop(self.cfg, scale=1.0)
            wl_sock = config.find_desktop_wayland_socket()
            self.term.ensure(True, str(self.cfg.get("terminal_command") or ""), wl_sock, 1)
            self._last_mode = mode
            if cfg_changed or now - self._last_state_t >= 2.0:
                self._fps_actual = 30.0
                self._write_heartbeat(True, mode)
                self._last_state_t = now
            time.sleep(0.15)
            return

        # Userspace SPI terminal mode uses headless cage
        if mode == "terminal":
            self.term.ensure(
                True,
                str(self.cfg.get("terminal_command") or ""),
                None,
                int(self.cfg.get("terminal_scale") or 1),
            )
        else:
            self.term.stop()

        # Frame pacing by mode
        live_modes = {"mirror_bar", "terminal", "ext_fb", "desktop"}
        target_fps = max(1, min(30, int(self.cfg.get("fps") or 15)))
        if mode == "desktop":
            target_fps = min(target_fps, 4)  # grim capture throttle in pure SPI mode
        interval = (1.0 / target_fps) if mode in live_modes else 0.5

        force_redraw = cfg_changed or (mode != self._last_mode)
        if mode == "ext_fb":
            mt = self._mtime(Path(config.shared_fb_path()))
            if mt != self._last_shared_fb_mtime:
                self._last_shared_fb_mtime = mt
                force_redraw = True

        if force_redraw or (now - self._last_draw_t >= interval):
            img = renderers.render_widget(
                mode,
                (config.TOP_W, config.TOP_H),
                self.cfg,
                self._tel,
                self.telemetry,
                backend_kind=self.backend.kind,
                cage_socket=self.term.cage_socket,
            )
            self.backend.show_image(img)
            self._last_draw_t = time.time()
            self._last_mode = mode
            self._frame_count += 1
            dt = self._last_draw_t - self._fps_t0
            if dt >= 2.0:
                self._fps_actual = self._frame_count / dt
                self._frame_count = 0
                self._fps_t0 = self._last_draw_t

        if cfg_changed or force_redraw or now - self._last_state_t >= 2.0:
            self._write_heartbeat(True, mode)
            self._last_state_t = now

        time.sleep(0.02 if mode in live_modes else 0.08)

    def _handle_lease(self, lease: dict, now: float) -> None:
        """Yield or bridge the top screen to a cooperating app (e.g. StreamPlayer Emby or NDS emulator)."""
        app_name = str(lease.get("app") or "external")
        lmode = str(lease.get("mode") or "wayland")
        scale = float(lease.get("scale") or 1.0)
        lease_tag = f"lease:{app_name}"
        lease_changed = (self._last_mode != lease_tag)
        self.lower_bl.update("normal")
        self.term.stop()
        self.backend.set_backlight(True)

        if lmode == "shared_fb":
            mt = self._mtime(Path(config.shared_fb_path()))
            if lease_changed or mt != self._last_shared_fb_mtime or (now - self._last_draw_t >= 0.04):
                self._last_shared_fb_mtime = mt
                img = renderers.render_ext_fb((config.TOP_W, config.TOP_H), self.cfg, self._tel)
                self.backend.show_image(img)
                self._last_draw_t = time.time()
            self._last_mode = lease_tag
            if lease_changed or now - self._last_state_t >= 2.0:
                self._write_heartbeat(True, lease_tag)
                self._last_state_t = now
            time.sleep(0.015)
            return

        # 'wayland' / 'fb' / 'drm': hand over exclusive top-screen control at 1:1 scale
        if self.backend.kind == "drm_wayland":
            self.backend.release_to_desktop(self.cfg, scale=scale)
            self._last_mode = lease_tag
            if lease_changed or now - self._last_state_t >= 1.5:
                self._fps_actual = 30.0
                self._write_heartbeat(True, lease_tag)
                self._last_state_t = now
            time.sleep(0.08)
            return

        # Pure SPI0.1 fallback: stream desktop Wayland window (e.g. mpv / emulator) over SPI
        if lease_changed or now - self._last_draw_t >= 0.12:
            img = renderers.render_desktop_preview((config.TOP_W, config.TOP_H), self.cfg, self._tel)
            self.backend.show_image(img)
            self._last_draw_t = time.time()
        self._last_mode = lease_tag
        if lease_changed or now - self._last_state_t >= 1.5:
            self._write_heartbeat(True, lease_tag)
            self._last_state_t = now
        time.sleep(0.03)


def main() -> int:
    d = ProkuonDaemon()

    def _stop(_sig, _frame):
        d.running = False

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    d.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
