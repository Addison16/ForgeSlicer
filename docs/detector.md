# Built-in spaghetti detector

Use **Settings → AI print monitoring → Built-in** to check for loose tangles of filament. Begin with **Warn only** on a supervised print. Use [ChatGPT or a local vision model](monitor.md) if you want to check for other visible defects. This detector can miss even sustained failures. A low score says nothing about adhesion, clogs, thermal problems or other hazards.

## How a photo is checked

ForgeSlice processes a JPEG on its own CPU. It strips metadata, rejects tiny or poorly exposed views, and resizes the full frame to 224 × 224 pixels. A frozen DINOv2-small encoder feeds two logistic regression classifiers trained for ForgeSlice. One uses the global token and the mean patch features. The other looks for loose filament in individual regions of the image. The full view contributes 70% of the margin and the three strongest patch margins contribute 30% together. This favors scene context when isolated edges resemble loose filament.

The sigmoid of the combined margin becomes a score from 0 to 100, rounded down. Treat this as a signal strength. It has no calibrated probability interpretation. A camera angle with a clear view of the part and good contrast matters. The model can miss thin strands, small or obscured failures and unusual views. Supports and complex shapes can cause false alarms.

The Docker build downloads the [Xenova ONNX export](https://huggingface.co/Xenova/dinov2-small/tree/c2bb04a51fab207c420665f1946016107bffc701) of [Meta DINOv2-small](https://huggingface.co/facebook/dinov2-small) and verifies its SHA-256. The running server loads the bundled encoder on first use and shares one CPU session across printers. There is no external model request or automatic fallback. Camera photos are never used for retraining. [Alert and pause behavior](monitor.md#what-prompts-a-warning)

## Results at the default threshold of 90

Each entry counts individual images. Neighboring frames can be very similar. These results cannot predict how often a printer will pause, how quickly it will catch an incident or how well it will work on another camera.

| Evaluation set | Spaghetti flagged | Spaghetti missed | Clean frames flagged | Clean frames below threshold |
| --- | ---: | ---: | ---: | ---: |
| Validation | 155 | 66 | 0 | 309 |
| Test, SKZ | 55 | 49 | 0 | 151 |
| Test, Beyer | 29 | 20 | 1 | 113 |
| Test, Ruan | 0 | 0 | 0 | 31 |
| **Test, combined** | **84** | **69** | **1** | **295** |

Training used 2,679 camera images and seven gallery renders. We used 530 separate validation images to compare classifiers and choose the combination above. A further 449 test images were excluded from fitting. Earlier prototypes were evaluated on the SKZ test partition, including 26 frames used in the small initial evaluation. Only the Beyer and Ruan test subsets were reserved until the final classifier was chosen. One SKZ profile accounted for 39 of the missed test images. Two successive matching photos are required to trigger an alert, so a single image above the threshold cannot pause a job.

## Training inputs and attribution

The new classifier weights in [app/spaghetti.json](../app/spaghetti.json) are licensed under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). The unmodified encoder retains its Apache 2.0 license. See [container notices](../docker/NOTICES.md) for additional credits. The camera datasets are excluded from the repository and the Docker image.

| Source | Training | Validation | Test | Selection and changes |
| --- | ---: | ---: | ---: | --- |
| [Das Kunststoff-Zentrum SKZ, project 16IS23050B](https://doi.org/10.57967/hf/7897), CC BY-SA 4.0 | 2,063 | 384 | 255 | Group by capture profile across all original folders using [Alex Ultra’s split metadata](https://huggingface.co/datasets/Alex-Ultra/3d-cli-print-monitoring-frames), CC BY-SA 4.0. Deduplicate PNGs by content. Discard conflicting labels and unrelated defects without spaghetti. Use class 3 boxes as positive regions. |
| [NilsHagenBeyer, 3d printing errors](https://www.kaggle.com/datasets/nimbus200/3d-printing-errors), v1, Apache 2.0 | 445 | 146 | 163 | Group by shape and recording. Use all class 4 frames from the unfiltered CSV and up to six class 0 frames per recording. Add approximate loose-filament regions for four training recordings only. |
| [Justin Ruan, 3D-Printer Defected Dataset](https://www.kaggle.com/datasets/justin900429/3d-printer-defected-dataset), v1, CC BY-SA 4.0 | 171 | 0 | 31 | Use every fourth frame from the clean sequences. Reserve the fourth sequence for testing. |
| [ForgeSlice gallery](../static/gallery/) | 7 | 0 | 0 | Clean synthetic examples from the sample gallery and the simulator. |

All examples go through the same JPEG preparation as a camera snapshot. The trainer checks for duplicate processed images across all partitions. It fits the full view on 1,194 positive and 1,492 negative examples. It samples 38,972 patch features, using positive region annotations and clean frames. Neither the encoder nor the classifiers change when you use the app.

## Rebuilding the classifiers

Docker users can skip this section. Use a separate Python 3.12 environment from the repository root for offline training. Download the [SKZ source tree](https://huggingface.co/datasets/DasKunststoffZentrumSKZ/Errors_Additive_Manufacturing_Plattform_Cam/tree/ca192db90b68cd5df4f8a0adcd7dbb9c1b8699fa) with the actual PNGs and labels, the [profile manifest](https://huggingface.co/datasets/Alex-Ultra/3d-cli-print-monitoring-frames/resolve/4e51f01634fd54ff2a70c9d4158d6e461da83eff/labels.jsonl) and both original Kaggle ZIP archives linked above. Store them outside the project. The example assumes they are under `../data` and that the output path is unused.

```sh
python -m pip install -r requirements.txt scikit-learn==1.8.0
sh docker/install-detector.sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=2 python -m tools.train_detector \
  ../data/skz ../data/labels.jsonl ../data/3d-printing-errors.zip \
  ../data/3d-printer-defected-dataset.zip ../data/rebuilt.json --workers 2
```

The trainer reports counts keyed by the expected label (1 for spaghetti, 0 for clean) and whether the score reached 90. It writes a separate file for review. Floating point results may differ slightly between CPUs and libraries.
