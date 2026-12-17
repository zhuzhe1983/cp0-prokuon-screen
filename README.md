# Prokuon Screen for CardputerZero

Dual-screen initialization, calibration, top/bottom layout manager, and cooperative extended-display runtime for **Prokuon's 2.8" 320×240 ILI9341 SPI clamshell display** on M5Stack CardputerZero (App Store share code: `PKUN`).

![Layout Tab](store/screenshots/01-layout-320x170.png) ![Settings Tab](store/screenshots/02-settings-320x170.png) ![Reuse & Diagnostics Tab](store/screenshots/03-reuse-320x170.png)

- **Hardware & 3D Shell Author**: [Prokuon](https://github.com/Prokuon) ([CardputerADV_Cap_TFT_V2](https://github.com/Prokuon/CardputerADV_Cap_TFT_V2) 2.8" ILI9341 expansion kit adapted for CardputerZero)

## Hardware Pinout (CardputerZero EXT 2.54-14P)

| Label | BCM GPIO | Function |
|---|---|---|
| `DC` | GPIO 22 | Data / Command |
| `CLK` | GPIO 11 | `SPI0_SCLK` |
| `MO` | GPIO 10 | `SPI0_MOSI` |
| `CS1` | GPIO 7 | `SPI0_CE1` (`/dev/spidev0.1`) |
| `RES` | GPIO 14 | Active-low hardware reset |
| `BLK` | GPIO 15 | Active-high backlight |
| `5V OUT` | M5IOE1 IO13 | `/sys/class/leds/ext_5v_out/brightness` |

Verified defaults: `320×240` landscape (4:3), `MADCTL = 0x28` (`MV=1, BGR=1`), `INVOFF (0x20)`.

## Dual-Screen Collaboration (Emby + NDS + Standard RPi Apps)

1. **Emby / Jellyfin (`StreamPlayer`) — 大屏播视频，小屏显进度**:
   - When `StreamPlayer` plays video on a CardputerZero with Prokuon's 2.8" top screen active, it automatically acquires a cooperative top-screen lease (`~/.cache/prokuon-screen/lease.json`), plays crisp 320×240 fullscreen video on the 2.8" top screen (`mpv --vo=wlshm --fs`), and keeps the 1.9" bottom LCD showing title, progress bar, seek/pause/audio/subtitle controls.
   - Exiting or pausing/stopping playback releases the lease and `prokuon-screen` automatically restores your configured top screen!

2. **NDS-Style Dual-Screen Games & Emulators**:
   - Top 2.8" (`320×240`) is an exact **4:3** aspect ratio matching NDS (`256×192`, 1.25× integer-clean aspect!).
   - Bottom 1.9" (`320×170`) acts as the synchronized secondary screen / HUD / map / controls.
   - Use [`examples/prokuon_dual.py`](examples/prokuon_dual.py) (`DualScreenSession`) to lease the top screen and push separate top/bottom frames or split a single vertical stacked NDS frame (`256×384`) automatically! See [`examples/nds_dual_demo.py`](examples/nds_dual_demo.py).

3. **Standard Raspberry Pi Extended Display Companion (`kernel-overlay/`)**:
   - Optional boot-order-safe companion loading `panel-mipi-dbi-m5stack` at `40 MHz` SPI / `30.0 Hz` onto `spi0.1` *after* the internal ST7789V claims `/dev/fb0`.
   - Exposes standard Linux Wayland (`WAYLAND_DISPLAY=wayland-1`), X11 (`DISPLAY=:1`), `/dev/fb_prokuon` (`-> /dev/fb1`), `/dev/dri/prokuon-ext`, and `/sys/class/backlight/prokuon_backlight`.

4. **100% App Store Compliant Non-Root Mode**:
   - Zero root privileges, zero `/boot/` edits, zero system services in the `.deb`.
   - Falls back automatically to direct non-root `/dev/spidev0.1` + `/dev/gpiochip0` + `ext_5v_out` with user-level `~/.config/autostart/` and shared RGB565 framebuffer `/run/user/<uid>/prokuon-screen.fb`.
