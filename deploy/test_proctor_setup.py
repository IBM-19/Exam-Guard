"""Offline tests. Run python -m unittest deploy.test_proctor_setup after setup."""

import hashlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.proctor_storage import positive_int, storage_path
from deploy import download_proctor_models as setup


class SetupTests(unittest.TestCase):
    def test_storage_limits(self):
        for value in ("0", "-1", "invalid"):
            with self.subTest(value=value), patch.dict(os.environ, EVIDENCE_RETENTION_DAYS=value):
                with self.assertRaises(ValueError):
                    positive_int("EVIDENCE_RETENTION_DAYS", 7)

    def test_public_uploads_rejected(self):
        with patch.dict(os.environ, EVIDENCE_DIR="uploads/questions/../evidence"):
            with self.assertRaises(ValueError):
                storage_path("EVIDENCE_DIR", "private_storage/evidence")

    def test_download_repair_and_offline_reuse(self):
        expected = hashlib.sha256(b"complete").hexdigest()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "model.task"
            path.write_bytes(b"old")
            with patch.object(setup, "PROCTOR_MODELS_DIR", path.parent), \
                 patch.object(setup, "urlopen") as fetch:
                with self.assertRaises(ValueError):
                    setup.ensure_model(path.name, expected, check_only=True)
                fetch.assert_not_called()
                fetch.return_value = io.BytesIO(b"partial")
                with self.assertRaises(ValueError):
                    setup.ensure_model(path.name, expected, check_only=False)
                self.assertEqual(path.read_bytes(), b"old")
                fetch.return_value = io.BytesIO(b"complete")
                setup.ensure_model(path.name, expected, check_only=False)
                self.assertEqual(path.read_bytes(), b"complete")
                fetch.reset_mock()
                setup.ensure_model(path.name, expected, check_only=False)
                fetch.assert_not_called()

    def test_models_process_a_jpeg(self):
        import cv2
        import mediapipe as mp
        import numpy as np

        success, jpeg = cv2.imencode(".jpg", np.zeros((240, 320, 3), dtype=np.uint8))
        self.assertTrue(success)
        frame = cv2.imdecode(jpeg, cv2.IMREAD_COLOR)
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        vision = mp.tasks.vision
        for model, filename in (
            (vision.FaceLandmarker, "face_landmarker.task"),
            (vision.HandLandmarker, "hand_landmarker.task"),
            (vision.ObjectDetector, "efficientdet_lite0.tflite"),
        ):
            with self.subTest(filename=filename):
                path = setup.PROCTOR_MODELS_DIR / filename
                with model.create_from_model_path(str(path)) as detector:
                    self.assertIsNotNone(detector.detect(image))
