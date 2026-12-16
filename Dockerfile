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
COPY docker/install-orca.sh /tmp/install-orca.sh
RUN sh /tmp/install-orca.sh && rm /tmp/install-orca.sh \
    && install -d -m 0700 -o 10001 -g 10001 /data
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
COPY --chown=10001:10001 static/ static/
EXPOSE 8486
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["curl", "-fsS", "--max-time", "4", "http://127.0.0.1:8486/health"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8486", "--workers", "1", "--no-access-log"]
