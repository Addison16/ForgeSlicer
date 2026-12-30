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

The built-in spaghetti detector uses Meta's DINOv2-small (Apache 2.0),
https://huggingface.co/facebook/dinov2-small, via Xenova's ONNX export
https://huggingface.co/Xenova/dinov2-small/tree/c2bb04a51fab207c420665f1946016107bffc701.
The ONNX file is unmodified. ONNX Runtime (MIT) is distributed with its LICENSE
and ThirdPartyNotices.txt in the onnxruntime package.

The two fitted classifiers in app/spaghetti.json are CC BY-SA 4.0.
Training photos and annotations by Das Kunststoff-Zentrum (SKZ), project
16IS23050B, https://doi.org/10.57967/hf/7897. Profile split metadata adapted
from Alex Ultra's https://huggingface.co/datasets/Alex-Ultra/3d-cli-print-monitoring-frames
(both CC BY-SA 4.0). Additional sources include NilsHagenBeyer's 3d printing errors
https://www.kaggle.com/datasets/nimbus200/3d-printing-errors (Apache 2.0),
Justin Ruan's 3D-Printer Defected Dataset (CC BY-SA 4.0)
https://www.kaggle.com/datasets/justin900429/3d-printer-defected-dataset
and ForgeSlice gallery renders.
ForgeSlice filtered and regrouped labeled frames, extracted image and region
features and trained two new linear classifiers. The camera datasets are
excluded from the image. The fitted weights use
https://creativecommons.org/licenses/by-sa/4.0/ with details at
https://github.com/Addison16/ForgeSlicer/blob/main/docs/detector.md.
