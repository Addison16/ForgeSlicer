#!/bin/bash
# Both entry points run without root and serve the display only over a Unix socket.
set -eu
umask 077
wire=${FORGE_WIRE:-/wire}
if [[ -z ${FORGE_WIRE:-} ]]; then export HOME=/studio; fi
export DISPLAY=:9 XDG_RUNTIME_DIR=/tmp/runtime LIBGL_ALWAYS_SOFTWARE=1
export WEBKIT_DISABLE_DMABUF_RENDERER=1 GDK_BACKEND=x11 NO_AT_BRIDGE=1
mkdir -p "$XDG_RUNTIME_DIR" /tmp/.X11-unix
chmod 700 "$XDG_RUNTIME_DIR"
rm -f "$wire/orca.sock" "$wire/ready" "$wire/desktop-plugins.json" "$wire/bambu-login.sock"
cd /exchange
Xtigervnc :9 -geometry 1360x864 -depth 24 -nolisten tcp -localhost yes -rfbport -1 \
  -rfbunixpath "$wire/orca.sock" -SecurityTypes None -AlwaysShared=1 -AcceptCutText=0 -SendCutText=0 &
xpid=$!
cleanup() {
  rm -f "$wire/ready" "$wire/orca.sock" "$wire/desktop-plugins.json" "$wire/bambu-login.sock"
  for pid in "${heartbeat:-}" "${app:-}" "${inventory:-}" "${wm:-}" "$xpid"; do
    if [[ -n $pid ]]; then kill "$pid" 2>/dev/null || true; fi
  done
}
trap cleanup EXIT
trap 'exit 143' TERM INT
for count in {1..100}; do
  if [ -S "$wire/orca.sock" ] && xdotool getdisplaygeometry >/dev/null 2>&1; then break; fi
  sleep 0.1
done
test -S "$wire/orca.sock"
# Verify the live display before opening Orca. No TCP VNC listener, even inside the container.
python -I - "$wire/orca.sock" <<'PY'
import pathlib
import socket
import sys

assert not any(" 0A " in l and ":1715 " in l for p in pathlib.Path("/proc/net").glob("tcp*") for l in p.read_text().splitlines())
with socket.socket(socket.AF_UNIX) as client:
    client.settimeout(4)
    client.connect(sys.argv[1])
    assert client.recv(12).startswith(b"RFB ")
PY
openbox --sm-disable &
wm=$!
# Isolated mode keeps /exchange and user-installed Python packages off sys.path.
python -I /srv/forgeslice/app/desktop_plugins.py &
inventory=$!
# Orca's AppImage otherwise asks for confirmation when it discovers Ubuntu's
# CA bundle. Cancelling that modal exits Orca before setup can start.
export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}"
test -r "$SSL_CERT_FILE" && test -s "$SSL_CERT_FILE" || {
  echo "Orca cannot read its configured CA certificate bundle." >&2
  exit 1
}
# AppRun execs orca-slicer. Its HTTP callback prints the full URL to stdout,
# so keep those messages out of Docker logs, including on a separate studio.
(export BROWSER=/opt/forge-login FORGE_ORCA_PID="$BASHPID"; exec /opt/orca/AppRun >/dev/null) &
app=$!
for count in {1..120}; do
  kill -0 "$app"
  kill -0 "$xpid"
  if xdotool search --onlyvisible --name 'OrcaSlicer|Setup Wizard|Configuration Wizard' >/dev/null; then
    touch "$wire/ready"
    break
  fi
  sleep 1
done
test -f "$wire/ready"
# Keep readiness fresh even without a separate Docker health check.
(
  while sleep 10; do
    if ! kill -0 "$app" || ! kill -0 "$xpid" || ! xdotool getdisplaygeometry >/dev/null 2>&1; then
      rm -f "$wire/ready"
      exit 1
    fi
    touch -c "$wire/ready"
  done
) &
heartbeat=$!
wait -n "$app" "$xpid" "$heartbeat"
