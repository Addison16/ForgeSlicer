#!/bin/sh
# Run as root during the Ubuntu 24.04 image build. Never mounts FUSE.
set -eu
[ "$(dpkg --print-architecture)" = amd64 ] || { echo >&2 'ForgeSlice currently requires linux/amd64.'; exit 1; }
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates curl libwebkit2gtk-4.1-0 libgtk-3-0t64 libgl1 libegl1 libglx0 libopengl0 \
  libgstreamer-plugins-base1.0-0 libsecret-1-0 libwayland-egl1 libwayland-server0 \
  libsm6 libice6 libxext6 libxkbcommon0 fonts-dejavu-core
rm -rf /var/lib/apt/lists/*
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fLsS --retry 4 --connect-timeout 20 --max-time 600 \
  'https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v2.5.4/OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.4.AppImage' \
  -o orca.AppImage
echo 'aea86c5739040cec064a9e39b60ed3ac2eaa9e8955d2f5a72a2dc021cb91f594  orca.AppImage' | sha256sum -c -
chmod +x orca.AppImage
./orca.AppImage --appimage-extract >/dev/null
mv squashfs-root /opt/orca
# Extracted directories default to 0700 even if the files within them are readable.
chmod -R a+rX /opt/orca
/opt/orca/AppRun --help >orca-help.txt
grep -q -- '--export-statistics' orca-help.txt
