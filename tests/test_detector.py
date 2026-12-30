"""Tests for the built-in path. No model server or real printer is involved."""

import asyncio
import io
import math
import unittest
from unittest.mock import AsyncMock, Mock, patch

import numpy as np
from fastapi.responses import Response
from PIL import Image

from app import detector, vision

BUILTIN = vision.Options(source="builtin", mode="pause")


def photo(width=640, height=360, solid=False):
    frame = Image.new("RGB", (width, height), "#202020")
    if not solid:
        frame.paste("#efefe0", (0, 0, width // 2, height))
    buffer = io.BytesIO()
    frame.save(buffer, "JPEG", comment=b"test metadata")
    return buffer.getvalue()


class Detector(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.printer = Mock()
        self.printer.camera = AsyncMock(return_value=Response(photo(), media_type="image/jpeg"))
        self.enterContext(
            patch("app.vision.httpx.AsyncClient", side_effect=AssertionError("Network access"))
        )

    async def test_no_server_account_or_remote_fallback(self):
        configured = vision.Options(
            source="builtin",
            mode="pause",
            model="stale-model",
            account="other",
            url="http://other:1234",
            key="do-not-forward",
            interval=120,
            threshold=95,
        )
        saved = vision.validate(configured, obico=True)
        self.assertEqual(
            saved, vision.Options(source="builtin", mode="pause", interval=120, threshold=95)
        )
        self.assertEqual(await vision.models(saved), [])
        with patch.object(detector, "score", return_value=96) as classifier:
            label, score, digest = await vision.check(saved, self.printer)
            self.assertEqual((label, score), ("spaghetti", 96))
            self.assertNotIn(b"test metadata", classifier.call_args.args[0])
            with self.assertRaisesRegex(vision.Problem, "repeated"):
                await vision.check(saved, self.printer, previous=digest)
            with self.assertRaisesRegex(vision.Problem, "settings changed"):
                await vision.check(saved, self.printer, current=lambda: False)
            classifier.assert_called_once()
        with patch.object(detector, "score", side_effect=OSError("sensitive/path")):
            with self.assertRaisesRegex(vision.Problem, "Built-in detector unavailable") as raised:
                await vision.check(saved, self.printer)
            self.assertNotIn("sensitive/path", str(raised.exception))

    async def test_blank_or_bad_input_never_counts_as_a_detection(self):
        with patch.object(detector, "_encoder") as encoder:
            for frame in (photo(solid=True), photo(70, 120)):
                self.printer.camera.return_value = Response(frame, media_type="image/jpeg")
                with self.assertRaisesRegex(vision.Problem, "lighting"):
                    await vision.check(BUILTIN, self.printer)
            encoder.assert_not_called()

    async def test_score_mapping_and_worker_thread(self):
        def worker(frame):
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()
            return value

        with patch.object(detector, "score", side_effect=worker):
            for value, expected in (
                (0, "clear"),
                (15, "clear"),
                (16, "uncertain"),
                (84, "uncertain"),
                (85, "spaghetti"),
                (100, "spaghetti"),
            ):
                finding, score, _ = await vision.check(BUILTIN, self.printer)
                self.assertEqual((finding, score), (expected, value))
                self.assertIn(f"{score}/100", vision.description(BUILTIN, finding, score))

    def test_inference_uses_bundled_weights_and_rejects_invalid_features(self):
        with patch.object(detector, "_encoder") as encoder:
            run = encoder.return_value.run
            run.return_value = [np.zeros((1, 257, 384), dtype=np.float32)]
            value = detector.score(photo())
            self.assertTrue(0 <= value <= 100)
            self.assertEqual(run.call_args.args[1]["pixel_values"].shape, (1, 3, 224, 224))
            self.assertEqual(run.call_args.args[1]["pixel_values"].dtype, np.float32)
            for invalid in (np.zeros((1, 3)), np.full((1, 257, 384), math.nan)):
                run.return_value = [invalid]
                with self.assertRaises(ValueError):
                    detector.score(photo())

    def test_encoder_checksum_fails_closed(self):
        detector._encoder.cache_clear()
        self.addCleanup(detector._encoder.cache_clear)
        with patch.object(detector, "_ENCODER", detector._WEIGHTS):
            with self.assertRaisesRegex(ValueError, "Unexpected image encoder"):
                detector._encoder()

    @unittest.skipUnless(detector._ENCODER.is_file(), "The Docker build runs real packaged inference")
    def test_installed_model_is_repeatable(self):
        detector._encoder.cache_clear()
        a, b = detector.score(photo()), detector.score(photo())
        self.assertEqual(a, b)
        self.assertEqual(detector._encoder.cache_info().misses, 1)
