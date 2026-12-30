"""Offline spaghetti detection. The image and patch classifiers share one CPU encoder.

For training sources, license, limitations and evaluation see docs/detector.md.
The server never downloads a model or accepts a user-supplied model file.
"""

import hashlib
import io
import json
import math
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

_ENCODER = Path(__file__).with_name("dinov2-small.onnx")
_WEIGHTS = Path(__file__).with_name("spaghetti.json")
_ENCODER_SHA = "83141175ec78b4ff9a2bb58a4c7c264ba0054d1c2e122e5a8114b79a8d4179ea"
# A process may watch multiple printers. Bound CPU use and avoid concurrent cold loads.
_inference = Lock()


@lru_cache(maxsize=1)
def _encoder():
    import onnxruntime as ort

    with _ENCODER.open("rb") as model:
        if hashlib.file_digest(model, "sha256").hexdigest() != _ENCODER_SHA:
            raise ValueError("Unexpected image encoder")
    ort.disable_telemetry_events()
    settings = ort.SessionOptions()
    settings.intra_op_num_threads = 2
    settings.inter_op_num_threads = 1
    settings.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(_ENCODER), settings, providers=["CPUExecutionProvider"])


@lru_cache(maxsize=1)
def _weights():
    model = json.loads(_WEIGHTS.read_text(encoding="utf-8"))
    if model["encoder"] != _ENCODER_SHA or model["format"] != 1:
        raise ValueError("Unexpected detector version")
    vectors = []
    for name, length in (("frame", 768), ("patch", 384)):
        weights = np.asarray(model[name]["weights"], dtype=np.float64)
        bias = float(model[name]["bias"])
        if weights.shape != (length,) or not np.isfinite(weights).all() or not math.isfinite(bias):
            raise ValueError("Invalid classifier")
        vectors.append((weights, bias))
    return tuple(vectors)


def features(frame: bytes):
    """Encode the full view. Reject blank, badly exposed or tiny snapshots."""
    with Image.open(io.BytesIO(frame), formats=["JPEG"]) as image:
        if min(image.size) < 128 or max(image.size) > 1024:
            return None
        resized = image.convert("RGB").resize((224, 224), Image.Resampling.BICUBIC)
        low, high = np.percentile(np.asarray(resized.convert("L")), [2, 98])
        if high < 40 or low > 220 or high - low < 24:
            return None
        rgb = np.asarray(resized, dtype=np.float32)
    x = (rgb / 255.0 - [0.485, 0.456, 0.406]) / [0.229, 0.224, 0.225]
    pixels = x.transpose(2, 0, 1)[None].astype(np.float32)
    tokens = _encoder().run(["last_hidden_state"], {"pixel_values": pixels})[0][0]
    if tokens.shape != (257, 384) or not np.isfinite(tokens).all():
        raise ValueError("Invalid image features")
    return tokens


def _classify(tokens, weights) -> int:
    (global_w, global_b), (local_w, local_b) = weights
    patches = tokens[1:]
    whole = np.concatenate((tokens[0], patches.mean(axis=0)))
    global_margin = whole @ global_w + global_b
    local_margins = patches @ local_w + local_b
    # Favor the full scene. A bright edge can resemble a tangle in a small region.
    margin = 0.7 * global_margin + 0.3 * np.sort(local_margins)[-3:].mean()
    if not math.isfinite(margin):
        raise ValueError("Invalid spaghetti score")
    return int(100 / (1 + math.exp(-float(np.clip(margin, -50, 50)))))


def score(frame: bytes) -> int | None:
    """A 0–100 signal for the watcher's threshold, uncalibrated across cameras."""
    with _inference:
        tokens = features(frame)
        if tokens is None:
            return None
        return _classify(tokens, _weights())
