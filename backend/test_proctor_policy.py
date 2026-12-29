"""Deterministic server-time simulations. No camera, database or clock delays."""

import math
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from dotenv import dotenv_values

from backend import proctor_recorder as recorder
from backend.proctor_ai import DetectedObject, FrameAnalysis, ProctorAnalyzer
from backend.proctor_policy import PolicyConfig, ProctorPolicy


BOX = (10, 15, 90, 150)
NORMAL = FrameAnalysis(120, False, faces=(BOX,))
ABSENT = FrameAnalysis(120, False)
MULTIPLE = replace(NORMAL, faces=(BOX, (100, 15, 180, 150)))
TURNED = replace(NORMAL, yaw_deg=-30)
DARK = FrameAnalysis(10, True)


def object_frame(label="cell phone", score=0.75):
    return replace(NORMAL, objects=(DetectedObject(label, score, BOX),))


def observe(policy, frame, start, end):
    events = []
    for tick in range(start, end + 1):
        event = policy.evaluate(frame, now=tick)
        if event:
            events.append((tick, event))
    return events


class ConfigTests(unittest.TestCase):
    def test_example_matches_defaults(self):
        env = dotenv_values(Path(__file__).resolve().parents[1] / ".env.example")
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(PolicyConfig.from_env(), PolicyConfig())

    def test_overrides_and_invalid_values(self):
        with patch.dict(os.environ, {"MAX_STRIKES": "4", "AUTO_LOCK_ON_MAX_STRIKES": "TRUE",
                                     "PROCTOR_OBJECT_FRAMES": "3", "PROCTOR_NO_FACE_SECONDS": "3.5"},
                        clear=True):
            config = PolicyConfig.from_env()
            self.assertEqual(config, PolicyConfig(max_strikes=4, auto_lock_on_max_strikes=True,
                                                   object_frames=3, no_face_seconds=3.5))
        for key, value in [("MAX_STRIKES", "0"), ("MAX_STRIKES", "1.5"),
                           ("INSTANT_LOCK_HIGH_CONF", "maybe"), ("PROCTOR_OBJECT_FRAMES", "1"),
                           ("PROCTOR_OBJECT_CONFIDENCE", "1.5"), ("PROCTOR_HAND_SECONDS", "nan"),
                           ("PROCTOR_LOW_LIGHT_SECONDS", "-3"), ("PROCTOR_LOOK_TIP_SECONDS", "6")]:
            with self.subTest(key=key), patch.dict(os.environ, {key: value}, clear=True):
                with self.assertRaises(ValueError):
                    PolicyConfig.from_env()
        with patch.dict(os.environ, PROCTOR_LOW_LIGHT_LIMIT="256"), self.assertRaises(ValueError):
            ProctorAnalyzer()


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.policy = ProctorPolicy(PolicyConfig())

    def test_brief_absence_resets_then_one_warning_for_continuous_absence(self):
        self.assertEqual(observe(self.policy, ABSENT, 0, 4), [])
        self.policy.evaluate(NORMAL, now=5)
        [(tick, event)] = observe(self.policy, ABSENT, 6, 60)
        self.assertEqual(tick, 11)
        self.assertEqual((event.event_type, event.rules), ("warning", ("no_face",)))
        self.assertTrue(event.save_evidence)
        self.assertFalse(event.alert)
        self.assertEqual(event.strikes, 1)

    def test_cooldown_boundary_requires_new_streak(self):
        observe(self.policy, ABSENT, 0, 5)
        self.policy.evaluate(NORMAL, now=6)
        self.assertEqual(observe(self.policy, ABSENT, 7, 19), [])
        event = self.policy.evaluate(ABSENT, now=20)
        self.assertEqual(event.strikes, 2)

    def test_three_separate_incidents_request_review_and_cap_strikes(self):
        for n, start in enumerate((0, 25, 50, 75), 1):
            [(tick, event)] = observe(self.policy, ABSENT, start, start + 5)
            self.assertEqual(event.strikes, min(3, n))
            self.assertEqual(event.strike_delta, int(n <= 3))
            self.assertEqual(event.event_type, "warning" if n < 3 else "needs_review")
            self.assertFalse(event.locked)
            self.assertEqual(event.alert, n >= 3)

    def test_multiple_faces_review_after_three_seconds(self):
        [(tick, event)] = observe(self.policy, MULTIPLE, 0, 5)
        self.assertEqual(tick, 3)
        self.assertEqual((event.event_type, event.priority), ("needs_review", "high"))
        self.assertTrue(event.alert and event.save_evidence)

    def test_object_requires_consecutive_samples_of_same_class(self):
        frames = (object_frame(), object_frame(score=0.749), object_frame(), object_frame("book"))
        for i, frame in enumerate(frames):
            self.assertIsNone(self.policy.evaluate(frame, now=i * 0.4))
        event = self.policy.evaluate(object_frame("book"), now=1.6)
        self.assertEqual(event.rules, ("book",))
        self.assertEqual((event.strikes, event.priority, event.event_type), (1, "critical", "needs_review"))

    def test_phone_confidence_does_not_lock_in_supervisor_mode(self):
        phone = object_frame(score=0.99)
        self.assertIsNone(self.policy.evaluate(phone, now=0))
        event = self.policy.evaluate(phone, now=0.4)
        self.assertEqual((event.rules, event.strikes), (("phone",), 1))
        self.assertTrue(event.alert and event.save_evidence)
        self.assertFalse(event.locked)
        self.assertEqual(observe(self.policy, phone, 1, 40), [])

    def test_technical_interruption_pause_and_frame_gap_break_streaks(self):
        observe(self.policy, ABSENT, 0, 4)
        failure = self.policy.technical_error(now=5)
        self.assertEqual(failure.event_type, "technical_error")
        self.assertFalse(failure.alert or failure.save_evidence or failure.strike_delta)
        self.assertIsNone(self.policy.technical_error(now=6))
        self.assertEqual(observe(self.policy, ABSENT, 7, 11), [])
        self.policy.interrupt()
        self.assertEqual(observe(self.policy, ABSENT, 12, 16), [])
        self.assertEqual(observe(self.policy, ABSENT, 18, 22), [])
        self.assertEqual(self.policy.strikes, 0)
        self.policy.evaluate(object_frame(), now=23)
        self.assertIsNone(self.policy.evaluate(object_frame(), now=24.5))

    def test_darkness_replaces_missing_face_and_cannot_lock(self):
        policy = ProctorPolicy(PolicyConfig(auto_lock_on_max_strikes=True, max_strikes=1))
        observe(policy, ABSENT, 0, 4)
        events = observe(policy, DARK, 5, 40)
        self.assertEqual([(t, e.event_type) for t, e in events], [(5, "advisory"), (14, "needs_review")])
        self.assertFalse(events[0][1].save_evidence)
        self.assertTrue(events[1][1].save_evidence)
        self.assertEqual(policy.strikes, 0)
        self.assertIsNone(policy.evaluate(ABSENT, now=41))

    def test_head_tip_precedes_warning_and_hand_never_adds_an_extra_strike(self):
        frame = replace(TURNED, hand_near_ear=True)
        events = observe(self.policy, frame, 0, 12)
        self.assertEqual([(t, e.strike_delta) for t, e in events], [(1, 0), (4, 0), (5, 1)])
        self.assertTrue(events[1][1].admin_only)
        self.assertEqual(events[-1][1].rules, ("looking_away",))

    def test_hand_alone_log_only(self):
        [(tick, event)] = observe(self.policy, replace(NORMAL, hand_near_mouth=True), 0, 45)
        self.assertEqual(tick, 4)
        self.assertTrue(event.admin_only)
        self.assertFalse(event.alert or event.save_evidence or event.strikes)

    def test_simultaneous_and_staggered_signals_share_one_strike(self):
        combined = replace(MULTIPLE, objects=object_frame().objects + object_frame("book").objects)
        events = observe(self.policy, combined, 0, 6)
        self.assertEqual([e.rules for _, e in events], [("phone", "book"), ("multiple_faces",)])
        self.assertEqual([e.strike_delta for _, e in events], [1, 0])
        self.assertIsNotNone(events[0][1].incident_id)
        self.assertEqual(events[0][1].incident_id, events[1][1].incident_id)
        self.assertEqual(self.policy.strikes, 1)

    def test_short_gap_groups_different_rules_without_losing_critical_alert(self):
        observe(self.policy, ABSENT, 0, 5)
        self.policy.evaluate(object_frame(), now=5.4)
        event = self.policy.evaluate(object_frame(), now=5.8)
        self.assertEqual((event.strikes, event.strike_delta), (1, 0))
        self.assertTrue(event.alert)

    def test_strict_phone_and_multiple_faces_but_no_instant_book_lock(self):
        config = PolicyConfig(instant_lock_high_conf=True)
        policy = ProctorPolicy(config)
        self.assertTrue(policy.evaluate(object_frame(), now=0).locked)
        self.assertEqual(observe(policy, ABSENT, 1, 15), [])
        [(tick, event)] = observe(ProctorPolicy(config), MULTIPLE, 0, 4)
        self.assertEqual(tick, 3)
        self.assertTrue(event.locked)
        [(tick, event)] = observe(ProctorPolicy(config), object_frame("book"), 0, 1)
        self.assertFalse(event.locked)

    def test_auto_lock_at_custom_cap_and_attempt_isolation(self):
        policy = ProctorPolicy(PolicyConfig(max_strikes=2, auto_lock_on_max_strikes=True), strikes=1)
        [(tick, event)] = observe(policy, ABSENT, 0, 5)
        self.assertTrue(event.locked)
        self.assertEqual((event.strikes, event.max_strikes), (2, 2))
        self.assertEqual(self.policy.strikes, 0)
        with self.assertRaises(ValueError):
            ProctorPolicy(PolicyConfig(), strikes=4)

    def test_strict_phone_escalation_does_not_double_charge(self):
        policy = ProctorPolicy(PolicyConfig(instant_lock_high_conf=True, object_confidence=0.72))
        phone = object_frame(score=0.73)
        policy.evaluate(phone, now=0)
        review = policy.evaluate(phone, now=0.4)
        lock = policy.evaluate(object_frame(score=0.85), now=0.8)
        self.assertFalse(review.locked)
        self.assertTrue(lock.locked)
        self.assertEqual(lock.incident_id, review.incident_id)
        self.assertEqual((lock.strike_delta, lock.strikes), (0, 1))

    def test_interrupt_keeps_cooldowns_but_later_incident_has_new_id(self):
        phone = object_frame()
        self.policy.evaluate(phone, now=0)
        first = self.policy.evaluate(phone, now=0.4)
        self.policy.interrupt()
        self.assertEqual(observe(self.policy, phone, 1, 20), [])
        second = self.policy.evaluate(phone, now=20.4)
        self.assertEqual(second.strikes, 2)
        self.assertNotEqual(first.incident_id, second.incident_id)

    def test_threshold_overrides_change_the_decision(self):
        policy = ProctorPolicy(PolicyConfig(object_frames=3, yaw_degrees=45, pitch_degrees=35))
        self.assertEqual(observe(policy, TURNED, 0, 5), [])
        self.assertEqual(observe(policy, object_frame(), 6, 7), [])
        self.assertTrue(policy.evaluate(object_frame(), now=8).save_evidence)

    def test_reject_bad_clock(self):
        self.policy.evaluate(NORMAL, now=5)
        for bad in (4, math.inf, math.nan):
            with self.assertRaises(ValueError):
                self.policy.evaluate(ABSENT, now=bad)

    def test_only_requested_evidence_goes_to_recorder(self):
        image = cv2.imencode(".jpg", np.full((240, 320, 3), 145, np.uint8))[1].tobytes()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "private"
            with patch.object(recorder, "EVIDENCE_DIR", root), recorder.ProctorRecorder().session(12) as stream:
                for i in range(17):
                    event = self.policy.evaluate(TURNED, now=i / 2.5)
                    flagged = TURNED if event and event.save_evidence else None
                    with patch.object(recorder.time, "monotonic", return_value=i / 2.5):
                        evidence = stream.record(image, flagged=flagged)
                    if i < 13:
                        self.assertFalse(root.exists())
                    if i == 13:
                        self.assertTrue((root / evidence.snapshot).is_file())
                        self.assertTrue((root / evidence.replay).is_file())
                self.assertEqual(len(list(root.iterdir())), 1)
