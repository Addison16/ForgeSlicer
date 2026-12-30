# syntax=docker/dockerfile:1
FROM ubuntu:24.04 AS python-base
ENV PATH="/opt/venv/bin:${PATH}" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1
WORKDIR /srv/forgeslice
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
       ca-certificates python3 python3-venv \
    && rm -rf /var/lib/apt/lists/* \
    && python3 -m venv /opt/venv \
    && groupadd --gid 10001 forge \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /tmp --shell /usr/sbin/nologin forge
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt

# Optional dry run service. It has no slicer, credentials or shared data.
FROM python-base AS simulator
COPY tools/simulator.py tools/simulator.py
COPY static/fonts/Manrope.ttf static/fonts/Manrope.ttf
COPY static/gallery/helix.webp static/gallery/helix.webp
RUN chmod -R a+rX tools static
USER 10001:10001
EXPOSE 17125
CMD ["python", "-m", "tools.simulator", "--host", "0.0.0.0", "--port", "17125"]

FROM python-base AS production
ENV FORGESLICE_DATA=/data ORCA_BIN=/opt/orca/AppRun
# Compose runs a separate desktop. Standalone installs can launch it on demand.
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      tigervnc-standalone-server openbox dbus-x11 xdotool libgl1-mesa-dri libglx-mesa0 x11-xkb-utils \
      xkb-data fonts-liberation libnotify4 xdg-utils \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 10001 -g 10001 /studio /wire /exchange
COPY docker/install-orca.sh docker/orca.* /tmp/
ARG ORCA_VERSION
ARG ORCA_SHA256
RUN sh /tmp/install-orca.sh && rm /tmp/install-orca.sh \
    && install -d -m 0700 -o 10001 -g 10001 /data
RUN curl -fsSL --retry 4 https://codeload.github.com/novnc/noVNC/tar.gz/refs/tags/v1.7.0 -o /tmp/novnc.tgz \
    && echo 'b1003a11b6e6e8d8f7f5e5586daae7f8ca651d8aee0aa155ff9ac841c48f52c6  /tmp/novnc.tgz' | sha256sum -c - \
    && mkdir -p static/novnc && tar xzf /tmp/novnc.tgz --strip-components=1 -C static/novnc \
       noVNC-1.7.0/core noVNC-1.7.0/vendor noVNC-1.7.0/LICENSE.txt noVNC-1.7.0/AUTHORS \
    && rm /tmp/novnc.tgz
COPY LICENSE docker/NOTICES.md docker/AGPL-3.0.txt /usr/share/doc/forgeslice/
RUN read -r orca_version digest < /opt/orca/forge.lock \
    && printf 'https://github.com/OrcaSlicer/OrcaSlicer/tree/v%s\n' "$orca_version" \
       > /usr/share/doc/forgeslice/OrcaSlicer-source.txt
COPY docker/desktop.sh /opt/desktop.sh
# GTK uses the registered HTTPS handler. xdg-open can also use $BROWSER.
COPY --chmod=0755 app/desktop_login.py /opt/forge-login
COPY --chmod=0644 docker/forge-login.desktop /usr/share/applications/forge-login.desktop
RUN mkdir -p /etc/xdg && printf '[Default Applications]\nx-scheme-handler/https=forge-login.desktop\n' > /etc/xdg/mimeapps.list
COPY docker/install-detector.sh /tmp/
RUN sh /tmp/install-detector.sh
COPY app/ app/
COPY profiles/ profiles/
COPY samples/ samples/
RUN chmod -R a+rX app profiles samples
USER 10001:10001
# Verify the non-root user can actually slice in this image before publishing.
RUN python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from app import orca, mesh
with TemporaryDirectory() as folder:
    d = Path(folder)
    code = d / "axis.gcode"
    stats = orca.slice_model(Path("samples/axis.stl"), code, "k1max", {}, d, print)
    assert stats["layers"] == mesh.index_gcode(code, d / "layers", (300, 300, 300)) == 100
PY
# Repeat the K1-family regression checks for every locally rebuilt release.
COPY --chmod=0444 tests/test_orca.py /opt/forge-checks/test_orca.py
RUN python -m unittest discover -s /opt/forge-checks -p test_orca.py -v
COPY --chown=10001:10001 static/ static/
# Exercise the packaged model without a network connection or any printer.
RUN --network=none python - <<'PY'
from io import BytesIO
from PIL import Image
from app import detector, vision
with Image.open('static/gallery/helix.webp') as photo:
    data = BytesIO()
    photo.convert('RGB').save(data, 'JPEG')
    assert 0 <= detector.score(vision._prepare(data.getvalue())) <= 15
PY
# Keep the exchange writable on read-only standalone installs. Compose supplies its own mount.
VOLUME ["/exchange"]
EXPOSE 8486
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["curl", "-fsS", "--max-time", "4", "http://127.0.0.1:8486/health"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8486", "--workers", "1", "--no-access-log"]
