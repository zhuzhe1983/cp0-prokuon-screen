# Application Store Publish Record — Prokuon Screen

**[Prokuon Screen · 商店首发 PR #1723](https://github.com/CardputerZero/packages/pull/1723) 已通过安装包与全库元数据自动校验。** 按新应用首发政策等待真机演示视频和维护者审核，商店尚未上架。首发分享码为 `PKUN`，后续更新请沿用。

## Package

- Debian package path: `dist/prokuon-screen_0.1.0-m5stack1_arm64.deb` (31,424 bytes)
- Package: `prokuon-screen`
- Complete Debian version: `0.1.0-m5stack1`
- Package SHA-256: `a2049531b2981d25502693c6ea2f1ed572de58376a5f37d4e4306dfc68ff9142`
- Architecture: `arm64`
- Maintainer: `Zhu Zhe <1917345+zhuzhe1983@users.noreply.github.com>`
- APPLaunch desktop path: `/usr/share/APPLaunch/applications/prokuon-screen.desktop`
- Entry executable: `/usr/share/APPLaunch/bin/prokuon-screen`
- Files: 13 regular files under `/usr/share/APPLaunch/**` and `/usr/share/doc/prokuon-screen/**` (zero root services, zero boot/system edits)

## Source & Attribution

- Uploader & owner: `zhuzhe1983` (GitHub noreply email in control, commit, and manifest).
- Public source repository: <https://github.com/zhuzhe1983/cp0-prokuon-screen>.
- Hardware & 3D clamshell display author: [Prokuon](https://github.com/Prokuon) (2.8" 320×240 ILI9341 SPI top extension display).
- License: `MIT` (packaged at `/usr/share/doc/prokuon-screen/copyright`).
- Buffer release asset: [prokuon-screen_0.1.0-m5stack1_arm64.deb](https://github.com/zhuzhe1983/packages/releases/download/czdev-buffer/prokuon-screen_0.1.0-m5stack1_arm64.deb) (size 31,424 bytes, GitHub digest `sha256:a2049531b2981d25502693c6ea2f1ed572de58376a5f37d4e4306dfc68ff9142`).
- Note: The optional kernel DRM overlay helper (`kernel-overlay/`) is intentionally excluded from the store `.deb` to keep the store package 100% non-root compliant.

## Listing & Assets

- Title: `Prokuon Screen` (`zh-CN`: `Prokuon 双屏管理`, `ja`: `Prokuon デュアル画面`)
- Share code: `PKUN` (verified unique across all 399 packages in `CardputerZero/packages` `main`)
- Categories: `Hardware & IoT`, `System Tools`
- Permissions: `camera=false`, `microphone=false`, `imu=false`, `network=true`, `additional_hardware=true`, `background_service=true`, `external_display=true`
- Icon: `share/images/prokuon-screen.png` (256×256 PNG)
- Screenshots (all native 320×170 real-device framebuffer captures, checked free of private IPs/credentials):
  - `store/screenshots/01-layout-320x170.png`
  - `store/screenshots/02-settings-320x170.png`
  - `store/screenshots/03-reuse-320x170.png`

## Submission Result

- PR: <https://github.com/CardputerZero/packages/pull/1723>
- Branch: `zhuzhe1983:publish/prokuon-screen-0.1.0-m5stack1-1797494417` (`a25fbb4363bd78a019377efbb0493fd57c0c9b86`)
- CI result: **✅ Package Validation Passed** (0 blocking errors; single non-blocking advisory suggesting optional `source_repo`).
- Pending:
  1. Post a short physical-device demo video (launch from APPLaunch, top/bottom layout switch & workbench swap, clean exit) in [PR #1723 comments](https://github.com/CardputerZero/packages/pull/1723#issuecomment-new).
  2. Maintainer review & merge, followed by live catalog deployment verification.
