#!/bin/sh
# Build-time only. The running app never fetches models.
set -eu
target=app/dinov2-small.onnx
mkdir -p app
tmp=$(mktemp "$target.XXXXXX")
trap 'rm -f "$tmp"' EXIT
curl --fail --silent --show-error --location --retry 4 --max-time 240 \
    'https://huggingface.co/Xenova/dinov2-small/resolve/c2bb04a51fab207c420665f1946016107bffc701/onnx/model.onnx' \
    --output "$tmp"
printf '%s  %s\n' 83141175ec78b4ff9a2bb58a4c7c264ba0054d1c2e122e5a8114b79a8d4179ea "$tmp" | sha256sum -c -
chmod 644 "$tmp"
mv "$tmp" "$target"
