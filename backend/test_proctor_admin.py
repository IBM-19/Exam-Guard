"""Examiner permissions, evidence, state transitions and timer accounting."""

import json
from datetime import timedelta
from unittest.mock import patch

from backend.test_proctor_routes import (
    COOKIE_NAME, JPEG, PHONE, ExamAttempt, ProctorTestCase, TelemetryLog, create_access_token,
    proctor_admin, routes, routes_exams,
)
from backend.models import User

ADMIN = "/api/v1/admin"
ATTEMPT = ADMIN + "/attempts/7"
REPORT = ADMIN + "/proctor-report"
SOCKETS = ADMIN + "/socket-logs"
EXAM = "/api/v1/exams/1"


class ExaminerTests(ProctorTestCase):
    def setUp(self):
        super().setUp()
        self.admin = {"cookie": f"{COOKIE_NAME}={create_access_token(2, 'admin')}"}

    def get(self, path, code=200, **headers):
        response = self.client.get(path, headers={**self.admin, **headers})
        self.assertEqual(response.status_code, code)
        return response

    def act(self, name, code=200, **args):
        result = self.client.post(ATTEMPT + "/actions", headers=self.admin, json={"action": name, **args})
        self.assertEqual(result.status_code, code, result.text)
        return result.json().get("data")

    def report(self):
        return self.get(REPORT + "?attempt_id=7").json()["data"][0]

    def exam(self, path, code=200, **body):
        response = self.client.post(EXAM + "/" + path, headers=self.cookie, json=body)
        self.assertEqual(response.status_code, code, response.text)
        return response.json().get("data")

    def phone_event(self):
        self.analyzer.analyze.return_value = PHONE
        with self.connect() as ws:
            ws.receive_json()
            self.send_pair(ws)
            self.assertEqual(ws.receive_json()["status"], "NEEDS_REVIEW")
        return self.report()["events"][0]

    def add_flag(self, key, delta=1):
        with self.sessions() as db:
            routes_exams.log(db, db.get(ExamAttempt, 7), "testclient", 0, "PROCTOR_NEEDS_REVIEW",
                             json.dumps({"incident_id": key, "strike_delta": delta}))
            db.commit()

    def test_all_routes_require_examiner(self):
        for headers, expected in (({}, 401), (self.cookie, 403)):
            for path in (REPORT, SOCKETS, ATTEMPT + "/live-peek",
                         ATTEMPT + "/evidence/1/snapshot", ATTEMPT + "/evidence/1/replay"):
                self.assertEqual(self.client.get(path, headers=headers).status_code, expected)
            r = self.client.post(ATTEMPT + "/actions", headers=headers, json={"action": "lock"})
            self.assertEqual(r.status_code, expected)
        with self.sessions() as db:
            db.get(User, 2).role = "user"
            db.commit()
        self.get(REPORT, 403)
        self.assertEqual(self.logs(), [])

    def test_live_peek_is_transient_and_attempt_scoped(self):
        peek = ATTEMPT + "/live-peek"
        self.get(peek, 204)
        self.get(peek.replace("/7/", "/8/"), 404)
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            self.wait_until(lambda: self.recorder.live_peek(7))
            response = self.get(peek)
            self.assertEqual(response.content, JPEG)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertTrue(self.report()["connected"])
            self.act("pause")
            self.get(peek, 204)
            self.assertIsNone(self.recorder.live_peek(7))
        self.assertFalse(self.report()["connected"])

    def test_report_and_evidence_replay_range(self):
        event = self.phone_event()
        self.assertNotIn("eg-", json.dumps(event))
        self.assertEqual(event["details"]["rules"], ["phone"])
        self.assertEqual(self.get(REPORT + "?exam_id=2").json()["data"], [])
        image = self.get(event["snapshot_url"])
        self.assertEqual(image.headers["content-type"], "image/jpeg")
        self.assertIn("no-store", image.headers["cache-control"])
        replay = self.get(event["replay_url"])
        self.assertEqual(replay.headers["content-type"], "video/webm")
        self.assertEqual(self.get(event["replay_url"], 206, Range="bytes=0-7").content, replay.content[:8])
        self.get(event["snapshot_url"].replace("/7/", "/8/"), 404)
        self.get(event["snapshot_url"], 403, **self.cookie)
        next(self.evidence.glob("*/snapshot.jpg")).unlink()
        self.get(event["snapshot_url"], 404)

    def test_invalid_recording_key_and_wrong_attempt(self):
        event = self.phone_event()
        for field, value in (("attempt_id", 8), ("key", "../outside")):
            with self.sessions() as db:
                row = db.get(TelemetryLog, event["event_id"])
                data = json.loads(row.details)
                data["evidence"].update(attempt_id=7)
                data["evidence"][field] = value
                row.details = json.dumps(data)
                db.commit()
            self.get(event["replay_url"], 404)

    def test_tcp_wire_feed_and_cursor(self):
        self.alert.return_value = False
        self.phone_event()
        [log] = self.get(SOCKETS + "?exam_id=1").json()["data"]
        self.assertFalse(log["details"]["delivered"])
        self.assertIn("ALERT PROCTOR", log["details"]["payload"])
        self.assertEqual(log["details"]["port"], 9000)
        for query in ("?attempt_id=8", "?exam_id=2", f"?after_id={log['id']}"):
            self.assertEqual(self.get(SOCKETS + query).json()["data"], [])

    def test_dismiss_only_once_keeps_evidence_and_audit(self):
        event = self.phone_event()
        incident = event["details"]["incident_id"]
        self.act("dismiss", 404, incident_id="a" * 32)
        result = self.act("dismiss", incident_id=incident, reason="Calculator allowed")
        self.assertEqual((result["status"], result["strikes"]), ("IN_PROGRESS", 0))
        self.act("dismiss", 409, incident_id=incident)
        flag, audit = self.report()["events"]
        self.assertTrue(flag["dismissed"])
        self.assertEqual(audit["details"]["admin_id"], 2)
        self.assertEqual(audit["details"]["reason"], "Calculator allowed")
        self.get(flag["snapshot_url"])

    def test_grouped_and_zero_strike_incidents(self):
        self.update(status="NEEDS_REVIEW", violation_count=2)
        a, b, c = ("a" * 32, "b" * 32, "c" * 32)
        self.add_flag(a)
        self.add_flag(a, 0)
        self.add_flag(b, 0)
        self.add_flag(c)
        self.assertEqual(self.act("dismiss", incident_id=b)["strikes"], 2)
        result = self.act("dismiss", incident_id=a)
        self.assertEqual((result["status"], result["strikes"]), ("NEEDS_REVIEW", 1))
        self.act("pause")
        self.assertEqual(self.act("dismiss", incident_id=c)["status"], "PAUSED_BY_ADMIN")
        self.assertEqual(self.act("resume")["status"], "IN_PROGRESS")

    def test_dismiss_and_reconnect_preserves_phone_cooldown(self):
        incident = self.phone_event()["details"]["incident_id"]
        self.act("dismiss", incident_id=incident)
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()["strikes"], 0)
            self.send_pair(ws)
            self.wait_until(lambda: self.analyzer.analyze.call_count == 4)
            self.analyzer.analyze.side_effect = routes.InvalidFrame()
            ws.send_bytes(b"bad")
            self.assertEqual(ws.receive_json()["type"], "technical_error")
        self.assertEqual(self.report()["strikes"], 0)

    def test_strict_unlock_does_not_repeat_the_same_phone_incident(self):
        self.runtime.config = routes.PolicyConfig(instant_lock_high_conf=True)
        self.analyzer.analyze.return_value = PHONE
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            self.assertTrue(ws.receive_json()["locked"])
            self.act("unlock")
            ws.send_bytes(JPEG)
            self.assertEqual(ws.receive_json()["type"], "unlocked")
            ws.send_bytes(JPEG)
            self.wait_until(lambda: self.analyzer.analyze.call_count == 2)
            self.analyzer.analyze.side_effect = routes.InvalidFrame()
            ws.send_bytes(b"bad")
            self.assertEqual(ws.receive_json()["type"], "technical_error")
        self.assertEqual(self.report()["strikes"], 1)

    def test_multiple_private_warnings_while_paused(self):
        self.act("warn", 409, message="Offline")
        self.act("pause")
        with patch.object(routes, "POLL_SECONDS", 0.1), self.connect() as ws:
            ws.receive_json()
            for text in ("First", "Second"):
                self.act("warn", message=text, reason="Internal note")
            for text in ("First", "Second"):
                response = ws.receive_json()
                self.assertEqual((response["type"], response["message"]), ("admin_message", text))
                self.assertNotIn("Internal note", json.dumps(response))
                self.assertEqual(response["strikes"], 0)
            self.act("resume")
            self.assertEqual(ws.receive_json()["type"], "unlocked")
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()["status"], "IN_PROGRESS")
            self.analyzer.analyze.side_effect = routes.InvalidFrame()
            ws.send_bytes(b"bad")
            self.assertEqual(ws.receive_json()["type"], "technical_error")

    def test_timer_survives_multiple_pauses_and_original_deadline(self):
        start = routes_exams.now_utc()
        self.update(started_at=start)
        now = start + timedelta(minutes=10)
        for module in (routes_exams, proctor_admin, routes):
            self.enterContext(patch.object(module, "now_utc", side_effect=lambda: now))
        self.assertEqual(self.act("pause")["remaining_seconds"], 1200)
        now += timedelta(minutes=25)
        self.assertEqual(self.exam("heartbeat", sent_at=0)["remaining_seconds"], 1200)
        self.exam("submit", 409, answers=[1])
        self.assertEqual(self.act("resume")["remaining_seconds"], 1200)
        now += timedelta(minutes=2)
        self.act("pause")
        now += timedelta(minutes=1)
        self.act("lock")
        now += timedelta(minutes=3)
        self.assertEqual(self.act("unlock")["remaining_seconds"], 1080)
        with self.sessions() as db:
            attempt = db.get(ExamAttempt, 7)
            self.assertEqual(attempt.control.paused_seconds, 29 * 60)
            self.assertEqual(attempt.started_at, routes_exams.naive(start))
        with self.connect() as ws:
            self.assertEqual(ws.receive_json()["remaining_seconds"], 1080)
        self.assertEqual(self.exam("submit", answers=[1])["score"], 1)
        self.act("unlock", 409)

    def test_early_resume_and_expired_exam(self):
        self.act("resume", 409)
        self.act("unlock", 409)
        self.update(started_at=routes.now_utc() - timedelta(hours=1))
        self.act("pause", 409)
        self.act("lock", 409)
        self.assertFalse(self.logs())

    def test_lock_and_unlock_requires_examiner(self):
        self.act("lock", reason="Needs verification")
        self.exam("start", 403, pin="123456")
        self.exam("submit", 403, answers=[1])
        self.act("resume", 409)
        self.act("lock", 409)
        self.act("pause", 409)
        self.assertEqual(self.act("unlock")["status"], "IN_PROGRESS")
        self.act("unlock", 409)
        self.assertEqual(self.exam("submit", answers=[1])["score"], 1)

    def test_new_screen_lock_can_be_reversed_without_pregrading(self):
        with patch.object(routes_exams, "alert", return_value=True):
            result = self.exam("violation", reason="Window focus lost")
        self.assertIsNone(result["score"])
        self.assertEqual(result["status"], "LOCKED_CHEATING")
        self.assertIn("SCREEN_VIOLATION", self.get(SOCKETS).json()["data"][0]["details"]["payload"])
        event = self.report()["events"][0]["details"]
        self.assertEqual(event["message"], "Window focus lost")
        dismissed = self.act("dismiss", incident_id=event["incident_id"])
        self.assertEqual((dismissed["status"], dismissed["strikes"]), ("LOCKED_CHEATING", 0))
        self.act("unlock")
        self.assertEqual(self.exam("submit", answers=[1])["score"], 1)

    def test_legacy_finalized_and_ip_locked_attempts_are_protected(self):
        for status in ("SUBMITTED", "LOCKED_IP_MISMATCH", "LOCKED_CHEATING"):
            self.update(status=status, submitted_at=routes.now_utc() if status == "LOCKED_CHEATING" else None)
            for action in ("unlock", "resume", "pause", "lock"):
                self.act(action, 409)
        self.assertFalse(self.logs())

    def test_validation_and_missing_attempt(self):
        self.act("warn", 400)
        self.act("warn", 422, message="  ")
        self.act("warn", 422, message="a" * 501)
        self.act("dismiss", 400)
        self.act("lock", 400, incident_id="b" * 32)
        self.act("pause", 422, score=50)
        self.act("submit", 422)
        result = self.client.post(ADMIN + "/attempts/9/actions", headers=self.admin, json={"action": "pause"})
        self.assertEqual(result.status_code, 404)
        self.assertFalse(self.logs())

    def test_pause_resume_during_inference_invalidates_earlier_frame(self):
        def change_state(_):
            self.act("pause")
            self.act("resume")
            return PHONE

        self.runtime.config = routes.PolicyConfig(instant_lock_high_conf=True)
        self.analyzer.analyze.side_effect = change_state
        with self.connect() as ws:
            ws.receive_json()
            ws.send_bytes(JPEG)
            data = ws.receive_json()
            self.assertEqual((data["status"], data["strikes"]), ("IN_PROGRESS", 0))
        self.assertEqual([e["type"] for e in self.report()["events"]], ["ADMIN_PAUSE", "ADMIN_RESUME"])
        self.assertFalse(self.evidence.exists())
