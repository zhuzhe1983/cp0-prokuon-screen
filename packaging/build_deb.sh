#!/bin/bash
set -euo pipefail

# Build a 100% CardputerZero App Store compliant non-root .deb package for prokuon-screen.
# Contains ONLY /usr/share/APPLaunch/** and /usr/share/doc/prokuon-screen/** (zero root services).

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG="prokuon-screen"
VER="$(python3 -c "import json; print(json.load(open('$ROOT/app-builder.json'))['version'])")"
ARCH="arm64"
STAGE="$ROOT/build/deb-stage"
OUT_DIR="$ROOT/dist"
DEB="$OUT_DIR/${PKG}_${VER}_${ARCH}.deb"

rm -rf "$STAGE"
mkdir -p \
    "$STAGE/DEBIAN" \
    "$STAGE/usr/share/APPLaunch/applications" \
    "$STAGE/usr/share/APPLaunch/bin" \
    "$STAGE/usr/share/APPLaunch/apps/$PKG" \
    "$STAGE/usr/share/APPLaunch/share/images" \
    "$STAGE/usr/share/doc/$PKG/examples" \
    "$OUT_DIR"

install -m 0644 "$ROOT/applications/${PKG}.desktop" "$STAGE/usr/share/APPLaunch/applications/${PKG}.desktop"
install -m 0755 "$ROOT/bin/${PKG}" "$STAGE/usr/share/APPLaunch/bin/${PKG}"
for f in config.py display_backend.py renderers.py daemon.py app.py; do
    install -m 0755 "$ROOT/apps/$PKG/$f" "$STAGE/usr/share/APPLaunch/apps/$PKG/$f"
done
install -m 0644 "$ROOT/share/images/${PKG}.png" "$STAGE/usr/share/APPLaunch/share/images/${PKG}.png"
install -m 0644 "$ROOT/LICENSE" "$STAGE/usr/share/doc/$PKG/copyright"
install -m 0644 "$ROOT/README.md" "$STAGE/usr/share/doc/$PKG/README.md"
for ex in prokuon_dual.py nds_dual_demo.py draw_to_top_screen.py; do
    [ -f "$ROOT/examples/$ex" ] && install -m 0644 "$ROOT/examples/$ex" "$STAGE/usr/share/doc/$PKG/examples/$ex"
done

cat > "$STAGE/DEBIAN/control" <<EOF
Package: ${PKG}
Version: ${VER}
Architecture: ${ARCH}
Maintainer: Zhu Zhe <1917345+zhuzhe1983@users.noreply.github.com>
Section: APPLaunch
Priority: optional
Depends: python3, python3-pil, python3-numpy, python3-evdev, python3-spidev, python3-gpiod, python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, fonts-dejavu-core, fonts-noto-cjk
Recommends: cage, grim, wlr-randr, foot
Homepage: https://github.com/zhuzhe1983/cp0-prokuon-screen
Description: Dual-screen manager for Prokuon ILI9341 extension display on CardputerZero
 Non-root initialization, calibration, top/bottom layout editor, dual-screen
 workbench with instant swap, and standard extended display integration for
 Prokuon's 320x240 ILI9341 SPI top screen on CardputerZero.
EOF

dpkg-deb --root-owner-group -Zxz -b "$STAGE" "$DEB"
echo "Built: $DEB"
ls -lh "$DEB"
