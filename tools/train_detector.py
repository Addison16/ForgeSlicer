"""Rebuild the two linear classifiers offline from labeled print photos. See docs/detector.md."""

import argparse
import csv
import hashlib
import io
import json
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image
from sklearn.linear_model import LogisticRegression

from app import detector, vision


def examples(root, manifest):
    """Keep each original capture profile in one partition, across source folders."""
    profiles = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["source"] != "skz-platform" or not row["training_eligible"]:
            continue
        group = row["group"].removeprefix("skz-")
        if profiles.setdefault(group, row["split"]) != row["split"]:
            raise ValueError("Profile crossed splits")

    unique = {}
    exclude = set()
    for path in sorted((root / "images").glob("*/*.png")):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        profile = path.name.split("__")[0]
        labels = root / "labels" / path.parent.name / (path.stem + ".txt")
        boxes = [
            list(map(float, line.split())) for line in labels.read_text().splitlines() if line.strip()
        ]
        tags = {int(box[0]) for box in boxes}
        # SKZ classes 0–2 are the nozzle, object and purge line. 3 is spaghetti.
        target = 1 if 3 in tags else -1 if tags - {0, 1, 2} else 0
        if digest in unique:
            if unique[digest][:2] != (profile, target):
                exclude.add(digest)
            continue
        unique[digest] = (profile, target, profiles[profile], path, boxes)
    result = [unique[key] for key in sorted(unique.keys() - exclude) if unique[key][1] >= 0]
    if Counter(row[2] for row in result) != {"train": 2063, "validation": 384, "test": 255}:
        raise ValueError("Expected the documented SKZ revision, including the original PNG files.")
    return result


def beyer_boxes(recording, index):
    """Approximate training regions drawn on the 256px close-ups, in filename order.

    The archive labels entire frames. Limit patch supervision to the loose
    strands, especially while the pile is small. Never use these for evaluation.
    """
    if recording == "Recording_11012023_10_32_58":
        region = (125, 135, 157, 168)
    elif recording == "Recording_11012023_10_48_13":
        if index < 20:
            region = (107, 94, 161, 165)
        elif index < 60:
            region = (76, 75, 181, 162)
        else:
            region = (25, 80, 224, 153)
    elif recording == "Recording_13122022_16_24_29":
        region = (154, 40, 220, 78)
    elif recording == "Recording_29112022_18_50_45":
        region = (159, 24, 221, 62)
    else:
        raise ValueError("Unexpected training recording")
    left, top, right, bottom = region
    return [(3, (left + right) / 512, (top + bottom) / 512, (right - left) / 256, (bottom - top) / 256)]


def additional(beyer, ruan):
    """Sample whole recordings by shape or sequence, never by neighboring frames."""
    folder = zipfile.Path(beyer, "Printing_Errors/")
    labels = folder / "general_data/all_images_no_filter.csv"
    groups = defaultdict(list)
    with labels.open("r", encoding="utf-8") as stream:
        for row in csv.DictReader(stream, delimiter=";"):
            if row["class"] in {"0", "4"} and row["shape"].isdigit():
                groups[(row["recording"], int(row["class"] == "4"))].append(row)
    partitions = {}
    result = []
    for (recording, target), frames in sorted(groups.items()):
        shape, = {int(frame["shape"]) for frame in frames}
        if shape in {5, 10, 15, 20, 30, 35}:
            split = "validation"
        elif shape in {4, 8, 12, 16, 24, 32}:
            split = "test"
        else:
            split = "train"
        if partitions.setdefault(recording, split) != split:
            raise ValueError("Recording crossed splits")
        ordered = sorted(frames, key=lambda frame: frame["image"])
        # Retain all spaghetti, sample up to six good frames per recording.
        if not target:
            ordered = [ordered[i] for i in np.linspace(0, len(ordered) - 1, min(len(ordered), 6), dtype=int)]
        for index, row in enumerate(ordered):
            path = folder / "images/all_images256" / row["image"]
            boxes = beyer_boxes(recording, index) if target and split == "train" else []
            result.append(("beyer-" + recording, target, split, path, boxes))

    # Defects in Ruan's binary dataset are not necessarily spaghetti.
    for name in sorted(ruan.namelist()):
        if not name.startswith("no_defected/") or not name.endswith(".jpg"):
            continue
        sequence, number = Path(name).stem.rsplit("_", 1)
        if int(number) % 4 == 0:
            split = "test" if sequence == "scratch_4" else "train"
            result.append(("ruan-" + sequence, 0, split, zipfile.Path(ruan, name), []))
    gallery = Path(__file__).resolve().parents[1] / "static/gallery"
    for image in sorted(gallery.glob("*.webp")):
        result.append(("synthetic", 0, "train", image, []))
    return result


def encode(row):
    _, target, _, path, boxes = row
    with Image.open(io.BytesIO(path.read_bytes())) as image:
        jpeg = io.BytesIO()
        image.convert("RGB").save(jpeg, format="JPEG", quality=95, subsampling=0)
    prepared = vision._prepare(jpeg.getvalue())
    tokens = detector.features(prepared)
    if tokens is None:
        raise ValueError(f"Unusable training photo {path.name}")
    return tokens, target, boxes, hashlib.sha256(prepared).digest()


def train(samples):
    # Each image contributes one global vector. Use labeled patch centers on
    # failed prints, avoiding unlabeled regions that may contain more tangles.
    rng = np.random.default_rng(44)
    xx, yy = np.meshgrid((np.arange(16) + 0.5) / 16, (np.arange(16) + 0.5) / 16)
    whole, targets, patches, patch_targets = [], [], [], []
    for tokens, target, boxes, _ in samples:
        whole.append(np.concatenate((tokens[0], tokens[1:].mean(axis=0))))
        targets.append(target)
        if target:
            inside = np.zeros((16, 16), dtype=bool)
            for tag, x, y, w, h in boxes:
                if tag == 3:
                    inside |= (np.abs(xx - x) <= w / 2) & (np.abs(yy - y) <= h / 2)
            indices = np.flatnonzero(inside)
            if len(indices) > 12:
                indices = rng.choice(indices, 12, replace=False)
        else:
            indices = rng.choice(256, 20, replace=False)
        patches.append(tokens[1:][indices])
        patch_targets.extend([target] * len(indices))

    def fit(x, y, c):
        model = LogisticRegression(C=c, class_weight="balanced", max_iter=1800, tol=1e-6)
        model.fit(x, y)
        return {"weights": model.coef_[0].tolist(), "bias": float(model.intercept_[0])}

    return {
        "format": 1,
        "license": "CC-BY-SA-4.0",
        "credit": "SKZ (16IS23050B), Nils Beyer, Justin Ruan, ForgeSlice · see docs/detector.md",
        "encoder": detector._ENCODER_SHA,
        "frames": len(whole),
        "regions": len(patch_targets),
        "frame": fit(np.asarray(whole, dtype=np.float64), targets, 0.05),
        "patch": fit(np.vstack(patches), patch_targets, 0.01),
    }


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("dataset", type=Path, help="SKZ directory with images/ and labels/")
    cli.add_argument("manifest", type=Path, help="Alex Ultra labels.jsonl for the profile split")
    cli.add_argument("beyer", type=Path, help="3d-printing-errors.zip (version 1)")
    cli.add_argument("ruan", type=Path, help="3d-printer-defected-dataset.zip (version 1)")
    cli.add_argument("output", type=Path, help="New JSON file, never an installed model")
    cli.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    args = cli.parse_args()
    if args.output.exists():
        cli.error("Select a new output path")
    rows = examples(args.dataset, args.manifest)
    detector._encoder()
    seen = set()
    with (
        zipfile.ZipFile(args.beyer) as beyer,
        zipfile.ZipFile(args.ruan) as ruan,
        ThreadPoolExecutor(args.workers) as pool,
    ):
        rows.extend(additional(beyer, ruan))
        if Counter(row[2] for row in rows) != {"train": 2686, "validation": 530, "test": 449}:
            raise ValueError("Unexpected number of examples. Check the datasets and gallery.")
        for split in ("train", "validation", "test"):
            samples = list(pool.map(encode, (row for row in rows if row[2] == split)))
            for _, _, _, digest in samples:
                if digest in seen:
                    raise ValueError("Repeated preprocessed image")
                seen.add(digest)
            if split == "train":
                model = train(samples)
                weights = [
                    (np.asarray(model[key]["weights"]), model[key]["bias"]) for key in ("frame", "patch")
                ]
                print(f"Fitted {model['frames']} images and {model['regions']} regions.", flush=True)
            else:
                rates = Counter(
                    (label, detector._classify(tokens, weights) >= 90) for tokens, label, _, _ in samples
                )
                print(split, dict(rates), flush=True)
            del samples
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(model, output, ensure_ascii=False, separators=(",", ":"))
        output.write("\n")


if __name__ == "__main__":
    main()
