#!/bin/bash
set -euo pipefail

# Deploy ProkuonScreen (App + optional Standard Kernel Extended Display Companion)
# to a live CardputerZero device, preserving timestamped backups before modifying files.

HOST="${1:-${CP0_HOST:?Usage: CP0_HOST=<device-ip> ./deploy_cardputerzero.sh (or pass host as $1)}}"
USER="${CP0_USER:-pi}"
INSTALL_DRM="${INSTALL_DRM:-1}"

ROOT="$(cd "$(dirname "$0")" && pwd)"
SSH_BASE=(ssh -o StrictHostKeyChecking=accept-new)
SCP_BASE=(scp -o StrictHostKeyChecking=accept-new)
if [ -n "${SSHPASS:-}" ]; then
    SSH_BASE=(sshpass -e "${SSH_BASE[@]}")
    SCP_BASE=(sshpass -e "${SCP_BASE[@]}")
fi
run_ssh() { "${SSH_BASE[@]}" "${USER}@${HOST}" "$@"; }
run_scp() { "${SCP_BASE[@]}" "$@"; }
STAMP="$(date +%Y%m%d-%H%M%S)"
REMOTE_STAGE="/tmp/prokuon-screen-deploy-$STAMP"

echo "[1/5] Uploading ProkuonScreen files to ${HOST}:${REMOTE_STAGE}..."
run_ssh "mkdir -p '$REMOTE_STAGE/apps' '$REMOTE_STAGE/kernel-overlay'"
run_scp "$ROOT/applications/prokuon-screen.desktop" "${USER}@${HOST}:${REMOTE_STAGE}/"
run_scp "$ROOT/bin/prokuon-screen" "${USER}@${HOST}:${REMOTE_STAGE}/"
run_scp "$ROOT/share/images/prokuon-screen.png" "${USER}@${HOST}:${REMOTE_STAGE}/"
run_scp "$ROOT"/apps/prokuon-screen/*.py "${USER}@${HOST}:${REMOTE_STAGE}/apps/"
run_scp "$ROOT"/kernel-overlay/prokuon-ili9341.dts \
     "$ROOT"/kernel-overlay/build_firmware.py \
     "$ROOT"/kernel-overlay/prokuon-ili9341-init.sh \
     "$ROOT"/kernel-overlay/prokuon-ili9341.service \
     "$ROOT"/kernel-overlay/99-prokuon-ili9341.rules \
     "$ROOT"/kernel-overlay/install.sh \
     "$ROOT"/kernel-overlay/uninstall.sh \
     "${USER}@${HOST}:${REMOTE_STAGE}/kernel-overlay/"

echo "[2/5] Backing up existing installed files on device..."
run_ssh "
BACKUP=\"\$HOME/backups/prokuon-screen-$STAMP\"
mkdir -p \"\$BACKUP\"
for p in \
  /usr/share/APPLaunch/applications/prokuon-screen.desktop \
  /usr/share/APPLaunch/bin/prokuon-screen \
  /usr/share/APPLaunch/share/images/prokuon-screen.png \
  /usr/share/APPLaunch/apps/prokuon-screen; do
  [ -e \"\$p\" ] && cp -a --parents \"\$p\" \"\$BACKUP/\" || true
done
echo \"Backup saved to \$BACKUP\"
"

echo "[3/5] Installing App files into /usr/share/APPLaunch..."
run_ssh "
sudo mkdir -p /usr/share/APPLaunch/apps/prokuon-screen
sudo install -m 0644 '$REMOTE_STAGE/prokuon-screen.desktop' /usr/share/APPLaunch/applications/prokuon-screen.desktop
sudo install -m 0755 '$REMOTE_STAGE/prokuon-screen' /usr/share/APPLaunch/bin/prokuon-screen
sudo install -m 0644 '$REMOTE_STAGE/prokuon-screen.png' /usr/share/APPLaunch/share/images/prokuon-screen.png
for f in config.py display_backend.py renderers.py daemon.py app.py; do
  sudo install -m 0755 '$REMOTE_STAGE/apps/'\"\$f\" \"/usr/share/APPLaunch/apps/prokuon-screen/\$f\"
done
"

if [ "$INSTALL_DRM" = "1" ]; then
    echo "[4/5] Installing Prokuon ILI9341 Standard Raspberry Pi Extended Display companion..."
    run_ssh "chmod +x '$REMOTE_STAGE/kernel-overlay/install.sh' '$REMOTE_STAGE/kernel-overlay/uninstall.sh' && '$REMOTE_STAGE/kernel-overlay/install.sh'"
else
    echo "[4/5] Skipping kernel DRM companion (INSTALL_DRM=$INSTALL_DRM)."
fi

echo "[5/5] Restarting APPLaunch.service and verifying checksums..."
run_ssh "
systemctl --user restart APPLaunch.service
sleep 1
systemctl --user is-active APPLaunch.service
sha256sum /usr/share/APPLaunch/bin/prokuon-screen /usr/share/APPLaunch/apps/prokuon-screen/*.py
rm -rf '$REMOTE_STAGE'
"
echo "Local checksums:"
shasum -a 256 "$ROOT/bin/prokuon-screen" "$ROOT"/apps/prokuon-screen/*.py
