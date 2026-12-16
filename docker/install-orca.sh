#!/bin/sh
# Run as root during the Ubuntu 24.04 image build. Never mounts FUSE.
set -eu
[ "$(dpkg --print-architecture)" = amd64 ] || { echo >&2 'ForgeSlice currently requires linux/amd64.'; exit 1; }
dir=$(dirname "$(readlink -f "$0")")
pin="$dir/orca.lock"
if [ -f "$dir/orca.local" ]; then pin="$dir/orca.local"; fi
read -r version digest < "$pin"
if [ -n "${ORCA_VERSION:-}" ]; then
  version=$ORCA_VERSION
  digest=${ORCA_SHA256:?Supply the official SHA-256}
fi
printf '%s %s\n' "$version" "$digest" | grep -Ex '[0-9]+\.[0-9]+\.[0-9]+ [0-9a-f]{64}'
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
  "https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v${version}/OrcaSlicer_Linux_AppImage_Ubuntu2404_V${version}.AppImage" \
  -o orca.AppImage
echo "$digest  orca.AppImage" | sha256sum -c -
chmod +x orca.AppImage
./orca.AppImage --appimage-extract >/dev/null
mv squashfs-root /opt/orca
# Extracted directories default to 0700 even if the files within them are readable.
chmod -R a+rX /opt/orca
/opt/orca/AppRun --help >orca-help.txt
grep -q -- '--export-statistics' orca-help.txt
grep -Fxq "OrcaSlicer-$version:" orca-help.txt
printf '%s %s\n' "$version" "$digest" > /opt/orca/forge.lock
