"""Exercise the actual socket, policy and recorder against an isolated database."""

import json
import os
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import cv2
import numpy as np
from cryptography.fernet import Fernet
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

with patch.dict(os.environ, DATABASE_URL="sqlite://", JWT_SECRET="x" * 32,
                FERNET_KEY=Fernet.generate_key().decode()):
    from backend import proctor_recorder as recorder, proctor_routes as routes, routes_exams
    from backend import proctor_admin
    from backend.database import Base, get_db
    from backend.models import Exam, ExamAttempt, TelemetryLog, User
    from backend.proctor_ai import DetectedObject, FrameAnalysis, InvalidFrame, MAX_FRAME_BYTES
    from backend.proctor_policy import PolicyConfig
    from backend.security import COOKIE_NAME, create_access_token, encrypt_text


BOX = (10, 15, 90, 150)
NORMAL = FrameAnalysis(120, False, faces=(BOX,))
PHONE = replace(NORMAL, objects=(DetectedObject("cell phone", 0.92, BOX),))
JPEG = cv2.imencode(".jpg", np.full((240, 320, 3), 120, np.uint8))[1].tobytes()


class ProctorTestCase(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.evidence = folder / "private"
        engine = create_engine(f"sqlite:///{folder / 'test.db'}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.sessions = sessionmaker(bind=engine)
        self.enterContext(patch.object(routes, "SessionLocal", self.sessions))
        self.enterContext(patch.object(routes, "COOKIE_SECURE", False))
        self.enterContext(patch.object(routes, "MIN_INTERVAL", 0))
        self.enterContext(patch.object(recorder, "EVIDENCE_DIR", self.evidence))
        self.alert = self.enterContext(patch.object(routes, "alert", return_value=True))
        with self.sessions() as db:
            db.add_all([User(id=i, email=f"u{i}@example.org", full_name="Test", role=role,
                             password_hash="unused") for i, role in [(1, "user"), (2, "admin"), (3, "user")]])
            db.add(Exam(id=1, title="Test", created_by=2, questions_json='[{"type":"mcq"}]',
                        answer_key_enc=encrypt_text("[1]"), access_pin_enc=encrypt_text("123456")))
            db.add(ExamAttempt(id=7, user_id=1, exam_id=1, bound_ip="testclient", status="IN_PROGRESS"))
            db.commit()

        def test_db():
            with self.sessions() as db:
                yield db

        app = FastAPI()
        app.include_router(routes.router)
        app.include_router(proctor_admin.router)
        app.include_router(routes_exams.router)
        app.dependency_overrides[get_db] = test_db
        self.analyzer = Mock()
        self.analyzer.analyze.return_value = NORMAL
        self.runtime = app.state.proctor = routes.ProctorRuntime(self.analyzer, PolicyConfig())
        self.addCleanup(self.runtime.close)
        self.recorder = app.state.recorder = recorder.ProctorRecorder()
        self.client = self.enterContext(TestClient(app))
        self.cookie = {"cookie": f"{COOKIE_NAME}={create_access_token(1, 'user')}"}

    def connect(self, attempt=7, **headers):
        return self.client.websocket_connect(f"/ws/proctor/{attempt}", headers={
            "origin": "http://testserver", **self.cookie, **headers,
        })

    def deny(self, **kwargs):
        with self.assertRaises(WebSocketDisconnect) as caught:
            with self.connect(**kwargs):
                self.fail("Invalid session was accepted")
        self.assertEqual(caught.exception.code, 1008)

    def update(self, **fields):
        with self.sessions() as db:
            db.query(ExamAttempt).filter_by(id=7).update(fields)
            db.commit()

    def logs(self):
        with self.sessions() as db:
            return [(e.event_type, json.loads(e.details))
                    for e in db.query(TelemetryLog).order_by(TelemetryLog.id)]

    def wait_until(self, condition):
        limit = time.monotonic() + 3
        while not condition():
            if time.monotonic() >= limit:
                self.fail("Frame was not processed")
            time.sleep(0.01)

    def send_pair(self, ws):
        calls = self.analyzer.analyze.call_count
        ws.send_bytes(JPEG)
        self.wait_until(lambda: self.analyzer.analyze.call_count > calls)
        ws.send_bytes(JPEG)


class ProctorSocketTests(ProctorTestCase):
    def test_login_origin_owner_and_role(self):
        self.deny(cookie="")
        self.deny(cookie=f"{COOKIE_NAME}=invalid")
        self.deny(origin="https://elsewhere.example")
        self.deny(attempt=8)
        self.deny(cookie=f"{COOKIE_NAME}={create_access_token(3, 'user')}")
        self.deny(cookie=f"{COOKIE_NAME}={create_access_token(1, 'admin')}")
        with patch.object(routes, "COOKIE_SECURE", True):
            self.deny()
        with self.sessions() as db:
            db.get(User, 1).role = "admin"
            db.commit()
        self.deny()

    def test_ip_status_and_deadline(self):
        self.update(bound_ip="192.0.2.1")
        self.deny(**{"x-real-ip": "192.0.2.1"})
        for status in ("SUBMITTED", "LOCKED_IP_MISMATCH", "unknown"):
            self.update(status=status, bound_ip="testclient")
            self.deny()
        self.update(status="IN_PROGRESS", started_at=routes.now_utc() - timedelta(hours=1))
        self.deny()

    def test_session_expiry_is_rechecked(self):
        with self.connect() as ws:
            ws.receive_json()
            with patch.object(routes, "time", wraps=time) as clock:
                clock.time.return_value = time.time() + 3600
                ws.send_bytes(JPEG)
                self.assertEqual(ws.receive()["code"], 1008)
        self.analyzer.analyze.assert_not_called()

    def test_only_the_newest_pending_frame_is_processed(self):
        started, release = threading.Event(), threading.Event()
        observed = []

        def analyze(frame):
            observed.append(frame)
            if len(observed) == 1:
                started.set()
                release.wait(3)
                return NORMAL
            return FrameAnalysis(10, True)

        self.analyzer.analyze.side_effect = analyze
        newest = cv2.imencode(".jpg", np.zeros((240, 320, 3), np.uint8))[1].tobytes()
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            self.assertTrue(started.wait(3))
            for _ in range(8):
                ws.send_bytes(JPEG)
            ws.send_bytes(newest)
            # Give the socket reader a turn while the first inference is blocked.
            self.client.portal.call(routes.asyncio.sleep, 0.02)
            release.set()
            self.assertEqual(ws.receive_json()["category"], "lighting")
        self.assertEqual(observed, [JPEG, newest])

    def test_single_session_and_disconnect_cleanup(self):
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()["strikes"], 0)
            self.deny()
            ws.send_bytes(JPEG)
            self.wait_until(lambda: self.recorder.live_peek(7) == JPEG)
        self.assertIsNone(self.recorder.live_peek(7))

    def test_text_and_oversize_rejected(self):
        for code in (1003, 1009):
            with self.connect() as ws:
                ws.receive_json()
                if code == 1003:
                    ws.send_text("pause")
                else:
                    ws.send_bytes(bytes(MAX_FRAME_BYTES + 1))
                self.assertEqual(ws.receive()["code"], code)
        self.analyzer.analyze.assert_not_called()

    def test_invalid_camera_and_idle_never_add_strikes(self):
        self.analyzer.analyze.side_effect = InvalidFrame()
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(b"broken")
            msg = ws.receive_json()
            self.assertEqual((msg["type"], msg["strikes"]), ("technical_error", 0))
            self.assertEqual(msg["category"], "technical")
        self.runtime.close()
        with patch.object(routes, "POLL_SECONDS", 0.05), self.connect() as ws:
            ws.receive_json()
            self.assertEqual(ws.receive_json()["type"], "technical_error")
        self.assertFalse(self.evidence.exists())
        self.alert.assert_not_called()

    def test_phone_review_private_evidence_tcp_and_reconnect(self):
        self.analyzer.analyze.return_value = PHONE
        with self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            msg = ws.receive_json()
            self.assertEqual((msg["type"], msg["status"], msg["strikes"], msg["locked"]),
                             ("needs_review", "NEEDS_REVIEW", 1, False))
            self.assertNotIn("evidence", msg)
            self.assertNotIn("incident_id", msg)
            self.assertEqual(msg["category"], "behavior")
        with self.sessions() as db:
            attempt = db.get(ExamAttempt, 7)
            self.assertIsNone(attempt.score)
            self.assertIsNone(attempt.submitted_at)
        (kind, details), (ack, delivery) = self.logs()
        self.assertEqual((kind, ack), ("PROCTOR_NEEDS_REVIEW", "SOCKET_ALERT"))
        self.assertTrue(delivery["delivered"])
        self.assertEqual(details["incident_id"], delivery["incident_id"])
        folder = self.evidence / details["evidence"]["key"]
        for name in ("snapshot.jpg", "replay.webm"):
            self.assertGreater((folder / name).stat().st_size, 0)
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()["strikes"], 1)
            self.send_pair(ws)
            self.wait_until(lambda: self.analyzer.analyze.call_count == 4)
            self.analyzer.analyze.side_effect = InvalidFrame()
            ws.send_bytes(b"broken")
            self.assertEqual(ws.receive_json()["type"], "technical_error")
        self.alert.assert_called_once()
        self.assertIn("ALERT PROCTOR attempt=7", self.alert.call_args.args[0])

    def test_review_can_wait_without_camera_or_technical_warnings(self):
        self.update(status="NEEDS_REVIEW", violation_count=1)
        with patch.object(routes, "POLL_SECONDS", 0.05), self.connect() as ws:
            self.assertEqual(ws.receive_json()["status"], "NEEDS_REVIEW")
            time.sleep(0.15)
            self.update(status="IN_PROGRESS", violation_count=0)
            msg = ws.receive_json()
            self.assertEqual((msg["status"], msg["strikes"]), ("IN_PROGRESS", 0))
        self.assertEqual(self.logs(), [])

    def test_warning_keeps_attempt_active_without_tcp_alert(self):
        self.runtime.config = PolicyConfig(no_face_seconds=0.001)
        self.analyzer.analyze.return_value = FrameAnalysis(120, False)
        with self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            msg = ws.receive_json()
            self.assertEqual((msg["type"], msg["strikes"], msg["status"]), ("warning", 1, "IN_PROGRESS"))
        self.alert.assert_not_called()
        self.assertEqual(self.logs()[0][0], "PROCTOR_WARNING")

    def test_failed_alert_keeps_review_and_allows_normal_submission(self):
        self.alert.return_value = False
        self.analyzer.analyze.return_value = PHONE
        with self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            self.assertEqual(ws.receive_json()["strikes"], 1)
            self.assertFalse(self.logs()[1][1]["delivered"])
            result = self.client.post("/api/v1/exams/1/submit", headers=self.cookie, json={"answers": [1]})
            self.assertEqual(result.json()["data"]["score"], 1)
            ws.send_bytes(JPEG)
            self.assertEqual(ws.receive()["code"], 1008)
        self.deny()

    def test_strict_lock_blocks_submit_without_auto_grading(self):
        self.runtime.config = PolicyConfig(instant_lock_high_conf=True)
        self.analyzer.analyze.return_value = PHONE
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            msg = ws.receive_json()
            self.assertTrue(msg["locked"])
            self.assertEqual(msg["status"], "LOCKED_CHEATING")
            result = self.client.post("/api/v1/exams/1/submit", headers=self.cookie, json={"answers": [1]})
            self.assertEqual(result.status_code, 403)
            self.assertIsNone(self.recorder.live_peek(7))
        with self.sessions() as db:
            self.assertIsNone(db.get(ExamAttempt, 7).score)
            self.assertIsNone(db.get(ExamAttempt, 7).submitted_at)

    def test_pause_keeps_socket_open_for_resume_without_frames(self):
        self.update(status="PAUSED_BY_ADMIN")
        with patch.object(routes, "POLL_SECONDS", 0.1), self.connect() as ws:
            self.assertEqual(ws.receive_json()["status"], "PAUSED_BY_ADMIN")
            ws.send_bytes(JPEG)
            for path, body, expected in (("heartbeat", {"sent_at": 0}, 200), ("submit", {"answers": [1]}, 409)):
                response = self.client.post(f"/api/v1/exams/1/{path}", headers=self.cookie, json=body)
                self.assertEqual(response.status_code, expected)
            self.update(status="IN_PROGRESS")
            self.assertEqual(ws.receive_json()["status"], "IN_PROGRESS")
            self.analyzer.analyze.assert_not_called()
            self.assertIsNone(self.recorder.live_peek(7))

    def test_pause_during_analysis_discards_stale_decision(self):
        def pause(_):
            self.update(status="PAUSED_BY_ADMIN")
            return PHONE

        self.runtime.config = PolicyConfig(instant_lock_high_conf=True)
        self.analyzer.analyze.side_effect = pause
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            msg = ws.receive_json()
            self.assertEqual((msg["status"], msg["strikes"]), ("PAUSED_BY_ADMIN", 0))
        self.assertFalse(self.evidence.exists())
        self.assertEqual(self.logs(), [])

    def test_examiner_note_stays_private(self):
        self.runtime.config = PolicyConfig(hand_seconds=0.001)
        self.analyzer.analyze.return_value = replace(NORMAL, hand_near_ear=True)
        with self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            self.wait_until(lambda: self.logs())
            self.assertTrue(self.logs()[0][1]["admin_only"])
            self.analyzer.analyze.return_value = FrameAnalysis(10, True)
            ws.send_bytes(JPEG)
            tip = ws.receive_json()
            self.assertIn("lighting", tip["message"])
            self.assertEqual(tip["strikes"], 0)

    def test_disk_failure_no_strike(self):
        self.analyzer.analyze.return_value = PHONE
        with patch.object(self.recorder, "_save", side_effect=OSError("disk full")), \
                self.assertLogs(routes.logger, "ERROR"), self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            self.assertEqual(ws.receive_json()["type"], "technical_error")
            self.assertEqual(ws.receive()["code"], 1013)
        self.assertEqual(self.logs(), [])
        with self.sessions() as db:
            self.assertEqual(db.get(ExamAttempt, 7).violation_count, 0)

    def test_model_unavailable(self):
        self.runtime.analyzer = None
        with self.connect() as ws:
            ws.receive_json()
            self.assertEqual(ws.receive_json()["type"], "technical_error")
            self.assertEqual(ws.receive()["code"], 1013)
        self.assertEqual(self.logs(), [])
