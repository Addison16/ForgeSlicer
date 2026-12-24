# ForgeSlice container sources

The ForgeSlice application and Docker build files are at
https://github.com/Addison16/ForgeSlicer . The OCI revision label identifies
the exact commit. The Apache 2.0 license is in LICENSE. The sample models have
their own notes in /srv/forgeslice/samples/README.md.

The unmodified OrcaSlicer release is installed as a separate executable under
/opt/orca. See AGPL-3.0.txt for its license, OrcaSlicer-source.txt for the
corresponding source tree and /opt/orca/forge.lock for the version and upstream
AppImage SHA-256. The source tree includes build instructions and dependencies.

noVNC 1.7.0 sources and license are at https://github.com/novnc/noVNC/tree/v1.7.0
and /srv/forgeslice/static/novnc. Manrope and Lucide notices are in
/srv/forgeslice/static/fonts/OFL.txt and /srv/forgeslice/static/LICENSE-Lucide.txt.
See /usr/share/doc for Ubuntu package copyright notices.

PyAV (BSD-3-Clause) decodes Bambu RTSP cameras. Its wheel bundles FFmpeg with the
GPL x264 and x265 libraries. See https://github.com/PyAV-Org/PyAV for sources and
build scripts, https://ffmpeg.org/legal.html and the notices in the installed package.
