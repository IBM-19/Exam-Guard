"""Offline recorder tests with generated frames and isolated storage."""

import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from backend import proctor_recorder as rec
from backend.proctor_ai import FrameAnalysis, InvalidFrame


def jpeg(value):
    return cv2.imencode(".jpg", np.full((240, 320, 3), value, np.uint8))[1].tobytes()


FLAG = FrameAnalysis(120, False, faces=((25, 20, 90, 80),))


class RecorderTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temp).resolve() / "evidence"
        self.enterContext(patch.multiple(rec, EVIDENCE_DIR=self.root,
                                         EVIDENCE_RETENTION_DAYS=7, MAX_EVIDENCE_STORAGE_MB=1))
        self.clock = self.enterContext(patch.object(rec, "time", wraps=time))
        self.clock.monotonic.return_value = 0
        self.recorder = rec.ProctorRecorder()

    def test_peek_is_private_to_attempt_and_disappears_on_disconnect(self):
        first, second = jpeg(85), jpeg(140)
        with self.recorder.session(1) as a, self.recorder.session(2) as b:
            self.assertIsNone(a.record(first))
            b.record(second)
            self.assertEqual(self.recorder.live_peek(1), first)
            self.assertEqual(self.recorder.live_peek(2), second)
            self.assertIsNone(self.recorder.live_peek(3))
            with self.assertRaises(InvalidFrame):
                a.record(b"broken", flagged=FLAG)
            self.assertEqual(a.peek(), first)
            with self.assertRaises(ValueError), self.recorder.session(1):
                pass
            a.clear()
            self.assertIsNone(self.recorder.live_peek(1))
        self.assertIsNone(self.recorder.live_peek(2))
        self.assertIsNone(b.peek())
        with self.assertRaises(RuntimeError):
            b.record(first)
        self.assertFalse(self.root.exists())

    def test_disconnect_exception_and_reconnect(self):
        with self.assertRaises(ConnectionError), self.recorder.session(1) as session:
            session.record(jpeg(80))
            raise ConnectionError()
        with self.recorder.session(1) as other:
            self.assertIsNone(other.peek())

    def test_replay_order_duration_and_annotation(self):
        with self.recorder.session(8) as session:
            for i in range(25):
                self.clock.monotonic.return_value = i / rec.FPS
                evidence = session.record(jpeg(10 * i), flagged=FLAG if i == 24 else None)
        self.assertEqual(evidence.attempt_id, 8)
        self.assertEqual(evidence.duration_seconds, 8)
        image = cv2.imread(str(self.root / evidence.snapshot))
        self.assertEqual(image.shape, (240, 320, 3))
        self.assertGreater(image.std(), 1)
        self.assertAlmostEqual(image[120, 160].mean(), 240, delta=4)
        video = cv2.VideoCapture(str(self.root / evidence.replay))
        try:
            self.assertAlmostEqual(video.get(cv2.CAP_PROP_FPS), rec.FPS)
            for i in range(5, 25):
                ok, frame = video.read()
                self.assertTrue(ok)
                self.assertAlmostEqual(frame.mean(), i * 10, delta=6)
            self.assertFalse(video.read()[0])
        finally:
            video.release()

    def test_stale_peek_and_gaps_do_not_join_recordings(self):
        with self.recorder.session(10) as session:
            session.record(jpeg(55))
            self.clock.monotonic.return_value = 2
            self.assertIsNone(self.recorder.live_peek(10))
            evidence = session.record(jpeg(145), flagged=FLAG)
            self.assertEqual(evidence.duration_seconds, 0.4)
            video = cv2.VideoCapture(str(self.root / evidence.replay))
            try:
                self.assertEqual(video.get(cv2.CAP_PROP_FPS), 5)
                for _ in range(2):
                    ok, still = video.read()
                    self.assertTrue(ok)
                    self.assertAlmostEqual(still.mean(), 145, delta=6)
                self.assertFalse(video.read()[0])
            finally:
                video.release()

    def test_slow_stream_uses_elapsed_time(self):
        with self.recorder.session(1) as session:
            for i in range(21):
                self.clock.monotonic.return_value = i * 0.5
                evidence = session.record(jpeg(110), flagged=FLAG if i == 20 else None)
        self.assertGreaterEqual(evidence.duration_seconds, 7.5)
        self.assertLessEqual(evidence.duration_seconds, 8)

    def test_encoder_error_leaves_no_partial_evidence(self):
        with self.recorder.session(1) as session, patch.object(rec, "_write_replay", side_effect=OSError):
            with self.assertRaises(OSError):
                session.record(jpeg(80), flagged=FLAG)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_concurrent_flags_publish_separate_pairs(self):
        def save(i):
            with self.recorder.session(i) as session:
                return session.record(jpeg(i * 45), flagged=FLAG)

        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(save, (1, 2, 3)))
        self.assertEqual(len({item.key for item in results}), 3)
        for item in results:
            image = cv2.imread(str(self.root / item.snapshot))
            self.assertAlmostEqual(image[120, 160].mean(), item.attempt_id * 45, delta=4)
            self.assertTrue((self.root / item.replay).is_file())

    def bundle(self, number, age_days, size=100):
        folder = self.root / f"eg-{number:032x}"
        folder.mkdir(parents=True)
        (folder / rec.SNAPSHOT).write_bytes(b"test")
        (folder / rec.REPLAY).write_bytes(bytes(size))
        when = time.time() - age_days * 86400
        os.utime(folder, (when, when))
        return folder

    def test_expiry_quota_and_unrelated_files(self):
        expired = self.bundle(1, 8)
        oldest = self.bundle(2, 4, 600000)
        newest = self.bundle(3, 1, 600000)
        other = self.root / "notes.txt"
        other.write_text("unrelated")
        self.assertEqual(self.recorder.cleanup(), 2)
        self.assertFalse(expired.exists())
        self.assertFalse(oldest.exists())
        self.assertTrue(newest.exists())
        self.assertTrue(other.exists())
        self.assertEqual(self.recorder.cleanup(), 0)

    def test_quota_checked_on_save_and_oversize_does_not_evict(self):
        existing = self.bundle(1, 1, 1024 * 1024 - 4)
        with self.recorder.session(9) as session:
            with patch.object(rec, "annotate_jpeg", return_value=bytes(1024 * 1024)):
                with self.assertRaises(OSError):
                    session.record(jpeg(60), flagged=FLAG)
            self.assertTrue(existing.exists())
            session.record(jpeg(60), flagged=FLAG)
        self.assertFalse(existing.exists())
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_abandoned_writes_and_unrecognized_directories(self):
        pending = self.root / (".pending-eg-" + "f" * 32 + "-abcdefgh")
        pending.mkdir(parents=True)
        (pending / rec.SNAPSHOT).write_bytes(b"unfinished")
        unknown = self.bundle(2, 0)
        (unknown / "unrelated.txt").write_text("keep")
        os.utime(unknown, (10, 10))
        self.assertEqual(self.recorder.cleanup(), 0)
        os.utime(pending, (10, 10))
        self.assertEqual(self.recorder.cleanup(), 1)
        self.assertFalse(pending.exists())
        self.assertTrue((unknown / "unrelated.txt").exists())
