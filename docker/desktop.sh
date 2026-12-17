#!/bin/bash
# Same non-root image, separate process namespace and volumes, no published ports.
set -eu
umask 077
export DISPLAY=:9 HOME=/studio XDG_RUNTIME_DIR=/tmp/runtime LIBGL_ALWAYS_SOFTWARE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 GDK_BACKEND=x11 NO_AT_BRIDGE=1
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR"
rm -f /wire/orca.sock /wire/ready /wire/desktop-plugins.json
cd /exchange
Xtigervnc :9 -geometry 1360x864 -depth 24 -nolisten tcp -localhost yes -rfbport -1 \
  -rfbunixpath /wire/orca.sock -SecurityTypes None -AlwaysShared=1 -AcceptCutText=0 -SendCutText=0 &
xpid=$!
cleanup() {
  rm -f /wire/ready /wire/orca.sock /wire/desktop-plugins.json
  if [ -n "${inventory:-}" ]; then kill "$inventory" 2>/dev/null || true; fi
  kill "${app:-0}" "$xpid" 2>/dev/null || true
}
trap 'if [ -n "${app:-}" ]; then cleanup; else kill "$xpid" || true; fi' EXIT
for count in {1..100}; do
  if [ -S /wire/orca.sock ] && xdotool getdisplaygeometry >/dev/null 2>&1; then break; fi
  sleep 0.1
done
test -S /wire/orca.sock
# No network listener, even inside this container.
python -c 'import pathlib; assert not any(" 0A " in l and ":1715 " in l for p in pathlib.Path("/proc/net").glob("tcp*") for l in p.read_text().splitlines())'
openbox --sm-disable &
# Isolated mode keeps /exchange and user-installed Python packages off sys.path.
python -I /srv/forgeslice/app/desktop_plugins.py &
inventory=$!
/opt/orca/AppRun &
app=$!
trap 'kill -TERM "$app" 2>/dev/null || true' TERM INT
for count in {1..120}; do
  kill -0 "$app"
  if xdotool search --onlyvisible --name 'OrcaSlicer|Setup Wizard|Configuration Wizard' >/dev/null; then
    touch /wire/ready
    break
  fi
  sleep 1
done
test -f /wire/ready
wait "$app"
