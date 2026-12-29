"""Run a synthetic exam on loopback. Requires the local ExamGuard TCP daemon."""

import http.client
import json
import os
import secrets
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import cv2
import numpy as np
import uvicorn
from cryptography.fernet import Fernet
from websockets.sync.client import connect


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def exercise(host, password):
    def request(path, body=None, cookie="", expected=200, binary=False):
        conn = http.client.HTTPConnection(host, timeout=12)
        try:
            conn.request("POST" if body is not None else "GET", "/api/v1" + path,
                         json.dumps(body) if body is not None else None,
                         {"Content-Type": "application/json", "Cookie": cookie})
            response = conn.getresponse()
            raw = response.read()
            check(response.status == expected, f"{path} returned {response.status}, expected {expected}")
            if path == "/auth/login":
                return response.getheader("Set-Cookie").split(";")[0]
            if binary or expected >= 400:
                return raw
            return json.loads(raw)["data"]
        finally:
            conn.close()

    student = {"email": "student@example.org", "password": password}
    request("/auth/register", {**student, "full_name": "Synthetic Student"}, expected=201)
    candidate = request("/auth/login", student)
    examiner = request("/auth/login", {"email": "examiner@example.org", "password": password})
    exam = request("/exams", {
        "title": "Isolated test", "duration_minutes": 10, "access_pin": "123456",
        "questions": [{"q": "Which number is even?", "options": ["1", "2"]}], "answer_key": [1],
    }, examiner, 201)
    exam_url = f"/exams/{exam['id']}"
    attempt = request(exam_url + "/start", {"pin": "123456"}, candidate, 201)
    aid = attempt["attempt_id"]
    base = f"/admin/attempts/{aid}"

    def action(name, **kwargs):
        return request(base + "/actions", {"action": name, **kwargs}, examiner)

    def send_until(ws, brightness, expected):
        frame = np.full((240, 320, 3), brightness, np.uint8)
        jpeg = cv2.imencode(".jpg", frame)[1].tobytes()
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            ws.send(jpeg)
            try:
                event = json.loads(ws.recv(timeout=0.4))
            except TimeoutError:
                continue
            if event["type"] == expected:
                return event
        raise RuntimeError(f"No {expected} event within 30 seconds")

    with connect(f"ws://{host}/ws/proctor/{aid}", origin=f"http://{host}",
                 additional_headers={"Cookie": candidate}, proxy=None) as ws:
        check(json.loads(ws.recv(timeout=10))["status"] == "IN_PROGRESS", "Initial sync failed")
        warning = send_until(ws, 140, "warning")
        check(warning["strikes"] == 1, "Expected one missing-face strike")
        check(request(base + "/live-peek", cookie=examiner, binary=True).startswith(b"\xff\xd8"), "No JPEG")
        review = send_until(ws, 0, "needs_review")
        check(review["category"] == "lighting" and review["strikes"] == 1, "Lighting added a strike")
        print("Candidate login, camera, Live Peek, one warning and zero-strike lighting review passed")
        report = request(f"/admin/proctor-report?attempt_id={aid}", cookie=examiner)[0]
        flag = next(e for e in report["events"] if e["type"] == "PROCTOR_NEEDS_REVIEW")
        for key, signature in (("snapshot_url", b"\xff\xd8"), ("replay_url", b"\x1aE\xdf\xa3")):
            path = flag[key].removeprefix("/api/v1")
            request(path, cookie=candidate, expected=403)
            check(request(path, cookie=examiner, binary=True).startswith(signature), "Bad recording")
        logs = request(f"/admin/socket-logs?attempt_id={aid}", cookie=examiner)
        check(logs[-1]["details"]["delivered"], "Start the local TCP daemon on port 9000")
        print("Private snapshot, WebM, student denial and TCP acknowledgment passed")
        frozen = action("pause")["remaining_seconds"]
        check(json.loads(ws.recv(timeout=8))["status"] == "PAUSED_BY_ADMIN", "Pause failed")
        action("warn", message="Check camera")
        check(json.loads(ws.recv(timeout=8))["message"] == "Check camera", "Missing examiner message")
        request(exam_url + "/submit", {"answers": [1]}, candidate, 409)
        check(action("dismiss", incident_id=flag["details"]["incident_id"])["strikes"] == 1,
              "Lighting dismissal removed an unrelated strike")
        check(json.loads(ws.recv(timeout=8))["status"] == "PAUSED_BY_ADMIN", "Unexpected resume")
        check(action("resume")["remaining_seconds"] == frozen, "Paused time was lost")
        check(json.loads(ws.recv(timeout=8))["type"] == "unlocked", "Resume failed")
        action("lock")
        check(json.loads(ws.recv(timeout=8))["locked"], "Lock failed")
        action("unlock")
        check(not json.loads(ws.recv(timeout=8))["locked"], "Unlock failed")
        check(request(exam_url + "/submit", {"answers": [1]}, candidate)["score"] == 1, "Wrong score")
        request(base + "/actions", {"action": "unlock"}, examiner, 409)
        print("Pause, warning, dismissal, resume, lock, unlock, grading and finality passed")


def main():
    # Run as a standalone process so imported application settings cannot point at a live DB.
    check("backend.config" not in sys.modules and "backend.proctor_storage" not in sys.modules,
          "Run as python -m deploy.verify_proctor_flow in a fresh process")
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work).resolve()
        os.environ.update(DATABASE_URL=f"sqlite:///{folder / 'exam.db'}", EVIDENCE_DIR=str(folder / "evidence"),
                          JWT_SECRET=secrets.token_hex(32), FERNET_KEY=Fernet.generate_key().decode(),
                          COOKIE_SECURE="false", MAX_STRIKES="3", AUTO_LOCK_ON_MAX_STRIKES="false",
                          INSTANT_LOCK_HIGH_CONF="false", PROCTOR_LOW_LIGHT_LIMIT="35",
                          PROCTOR_NO_FACE_SECONDS="5", PROCTOR_LOW_LIGHT_SECONDS="9")
        from backend import proctor_routes
        from backend.main import app, engine, Base, SessionLocal
        from backend.models import User
        from backend.security import hash_password

        check(engine.url.database == str(folder / "exam.db"), "Expected temporary SQLite")
        Base.metadata.create_all(engine)
        password = secrets.token_urlsafe(24)
        with SessionLocal() as db:
            db.add(User(email="examiner@example.org", full_name="Test Examiner", role="admin",
                        password_hash=hash_password(password)))
            db.commit()
        # Mark this traffic clearly in the real local daemon's console.
        send = proctor_routes.alert
        proctor_routes.alert = lambda payload: send("ALERT TEST " + payload.removeprefix("ALERT "))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            host = f"127.0.0.1:{sock.getsockname()[1]}"
            server = uvicorn.Server(uvicorn.Config(app, log_level="warning", proxy_headers=False))
            thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                deadline = time.monotonic() + 60
                while not server.started and thread.is_alive() and time.monotonic() < deadline:
                    time.sleep(0.1)
                check(server.started and app.state.proctor.analyzer, "Model or API startup failed")
                exercise(host, password)
            finally:
                server.should_exit = True
                thread.join(15)
                engine.dispose()


if __name__ == "__main__":
    main()
