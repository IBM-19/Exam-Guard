"""Run python -m unittest -v backend.test_proctor_ai after model setup."""

import math
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from backend.proctor_ai import (
    MAX_FRAME_BYTES,
    FrameAnalysis,
    InvalidFrame,
    ProctorAnalyzer,
    _hand_proximity,
    _head_angles,
    annotate_jpeg,
)


def frame(level, shape=(240, 320), extension=".jpg"):
    return cv2.imencode(extension, np.full(shape, level, dtype=np.uint8))[1].tobytes()


def point(x, y):
    return SimpleNamespace(x=x, y=y)


def face_mesh():
    face = [point(0.5, 0.5)] * 478
    face[234], face[454] = point(0.3, 0.5), point(0.7, 0.5)
    face[13], face[14] = point(0.5, 0.6), point(0.5, 0.65)
    return face


class GeometryTests(unittest.TestCase):
    def test_pose_directions_and_thresholds(self):
        for yaw, pitch in [(0, 0), (-36, 0), (0, 27), (32, -28)]:
            with self.subTest(yaw=yaw, pitch=pitch):
                y, p = math.radians(yaw), math.radians(pitch)
                matrix = np.eye(4)
                matrix[:3, 2] = (math.sin(y) * math.cos(p), -math.sin(p), math.cos(y) * math.cos(p))
                actual_yaw, actual_pitch = _head_angles(matrix)
                self.assertAlmostEqual(actual_yaw, yaw)
                self.assertAlmostEqual(actual_pitch, pitch)
                result = FrameAnalysis(110, False, yaw_deg=actual_yaw, pitch_deg=actual_pitch)
                self.assertEqual(result.head_turned(), bool(yaw or pitch))
                self.assertFalse(result.head_turned(yaw_limit=40, pitch_limit=35))
        self.assertEqual(_head_angles(np.zeros((4, 4))), (None, None))

    def test_fingertip_proximity_ignores_wrist_and_distant_hands(self):
        face = face_mesh()
        hand = [point(0.05, 0.95)] * 21
        hand[0] = face[13]
        self.assertEqual(_hand_proximity(face, [hand]), (False, False))
        hand[8] = point(0.32, 0.51)
        self.assertEqual(_hand_proximity(face, [hand]), (True, False))
        hand[8] = point(0.5, 0.61)
        self.assertEqual(_hand_proximity(face, [hand]), (False, True))


class AnalyzerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.analyzer = ProctorAnalyzer()
        cls.addClassCleanup(cls.analyzer.close)
        cls.bright = frame(145)
        cls.dark = frame(10)

    def test_bad_input_is_a_technical_error(self):
        invalid = (None, b"", "hello", b"bad\xff\xd9", self.bright[:-10],
                   b"x" * (MAX_FRAME_BYTES + 1), frame(125, (480, 640)), frame(125, extension=".png"))
        for i, data in enumerate(invalid):
            with self.subTest(case=i), self.assertRaises(InvalidFrame):
                self.analyzer.analyze(data)

    def test_real_models_and_light_boundary(self):
        dark = self.analyzer.analyze(frame(34))
        self.assertTrue(dark.low_light)
        self.assertIsNone(dark.face_count)
        blank = self.analyzer.analyze(frame(35))
        self.assertFalse(blank.low_light)
        self.assertEqual(blank.face_count, 0)
        self.assertFalse(blank.head_turned())
        self.assertFalse(blank.hands)
        self.assertFalse(blank.objects)

    def test_multiple_faces_suppress_individual_pose_and_gestures(self):
        face = face_mesh()
        results = SimpleNamespace(face_landmarks=[face, face], facial_transformation_matrixes=[np.eye(4)] * 2)
        hand = SimpleNamespace(hand_landmarks=[[face[13]] * 21])
        with patch.object(self.analyzer._face, "detect", return_value=results), \
             patch.object(self.analyzer._hand, "detect", return_value=hand):
            result = self.analyzer.analyze(self.bright)
            self.assertEqual(result.face_count, 2)
            self.assertIsNone(result.yaw_deg)
            self.assertIsNone(result.pitch_deg)
            self.assertFalse(result.hand_near_mouth)
            results.face_landmarks.pop()
            single = self.analyzer.analyze(self.bright)
            self.assertTrue(single.hand_near_mouth)
            self.assertEqual(single.yaw_deg, 0)

    def test_objects_filtering_and_annotation(self):
        def detection(name, score):
            return SimpleNamespace(
                bounding_box=SimpleNamespace(origin_x=-3, origin_y=5, width=90, height=250),
                categories=[SimpleNamespace(category_name=name, score=score)],
            )

        output = SimpleNamespace(detections=[
            detection("cell phone", 0.55), detection("cell phone", 0.83),
            detection("book", 0.43), detection("chair", 0.97),
        ])
        with patch.object(self.analyzer._object, "detect", return_value=output):
            result = self.analyzer.analyze(self.bright)
        self.assertEqual(result.confidence("cell phone"), 0.83)
        self.assertEqual(result.confidence("book"), 0.43)
        self.assertEqual(result.confidence("chair"), 0)
        self.assertEqual(result.objects[0].box, (0, 5, 87, 239))
        encoded = annotate_jpeg(self.bright, result)
        annotated = cv2.imdecode(np.frombuffer(encoded, np.uint8), cv2.IMREAD_COLOR)
        self.assertEqual(annotated.shape, (240, 320, 3))
        self.assertGreater(annotated.std(), 1)

    def test_model_error_propagates_and_next_frame_can_run(self):
        with patch.object(self.analyzer._hand, "detect", side_effect=RuntimeError("busy")):
            with self.assertRaisesRegex(RuntimeError, "busy"):
                self.analyzer.analyze(self.bright)
        self.assertEqual(self.analyzer.analyze(self.bright).face_count, 0)

    def test_concurrent_calls_do_not_mix_results(self):
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = pool.map(self.analyzer.analyze, [self.dark, self.bright] * 3)
            self.assertEqual([result.face_count for result in results], [None, 0] * 3)
