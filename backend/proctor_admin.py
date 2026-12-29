"""Examiner-only proctor reports, private media and audited interventions."""

import json
import re
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import joinedload

from backend import proctor_recorder as media
from backend.database import get_db
from backend.models import Exam, ExamAttempt, TelemetryLog, User
from backend.proctor_routes import ACTIVE, CONTROL_ONLY
from backend.routes_exams import (
    control_for, freeze_timer, log, naive, now_utc, remaining, resume_timer, time_left,
)
from backend.schemas import ok
from backend.security import client_ip, require_admin

PREFIX = "/api/v1/admin"
router = APIRouter(prefix=PREFIX, tags=["proctoring"], dependencies=[Depends(require_admin)])
PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
FLAGS = {"PROCTOR_WARNING", "PROCTOR_NEEDS_REVIEW", "PROCTOR_LOCKED", "SCREEN_VIOLATION"}
EVENTS = FLAGS | {"PROCTOR_ADVISORY", "PROCTOR_TECHNICAL_ERROR", "IP_MISMATCH",
                  "ADMIN_PAUSE", "ADMIN_RESUME", "ADMIN_LOCK", "ADMIN_UNLOCK", "ADMIN_DISMISS", "ADMIN_WARN"}


def _private(data):
    response = ok(data)
    response.headers.update(PRIVATE)
    return response


def _details(row):
    if row.event_type == "IP_MISMATCH":
        return {"message": row.details}
    try:
        result = json.loads(row.details)
    except ValueError:
        return {"message": row.details} if row.event_type == "SCREEN_VIOLATION" else {}
    return result if isinstance(result, dict) else {}


def _timestamp(row):
    return naive(row.created_at).isoformat() + "Z"


def _timeline(row):
    data = _details(row)
    evidence = data.pop("evidence", None)
    event = {"event_id": row.id, "type": row.event_type, "created_at": _timestamp(row),
             "details": data}
    if row.event_type in FLAGS and row.event_type != "SCREEN_VIOLATION" and evidence:
        base = f"{PREFIX}/attempts/{row.attempt_id}/evidence/{row.id}"
        event["snapshot_url"] = base + "/snapshot"
        event["replay_url"] = base + "/replay"
    return event


def _events(db, ids):
    return (db.query(TelemetryLog).filter(TelemetryLog.attempt_id.in_(ids),
                                          TelemetryLog.event_type.in_(EVENTS))
            .order_by(TelemetryLog.id).all())


@router.get("/proctor-report")
def report(request: Request, exam_id: int | None = None, attempt_id: int | None = None,
           limit: int = Query(50, ge=1, le=100), offset: int = Query(0, ge=0), db=Depends(get_db)):
    query = db.query(ExamAttempt)
    if exam_id is not None:
        query = query.filter_by(exam_id=exam_id)
    if attempt_id is not None:
        query = query.filter_by(id=attempt_id)
    attempts = (query.options(joinedload(ExamAttempt.student).load_only(User.full_name),
                              joinedload(ExamAttempt.exam).load_only(Exam.duration_minutes),
                              joinedload(ExamAttempt.control))
                .order_by(ExamAttempt.id.desc()).offset(offset).limit(limit).all())
    history = {a.id: [] for a in attempts}
    for row in _events(db, history.keys()):
        history[row.attempt_id].append(_timeline(row))
    results = []
    for a in attempts:
        events = history[a.id]
        dismissed = {e["details"]["incident_id"] for e in events if e["type"] == "ADMIN_DISMISS"}
        for event in events:
            if event["type"] in FLAGS:
                event["dismissed"] = event["details"].get("incident_id") in dismissed
        results.append({
            "attempt_id": a.id, "exam_id": a.exam_id, "student_id": a.user_id,
            "student_name": a.student.full_name, "status": a.status, "strikes": a.violation_count,
            "max_strikes": request.app.state.proctor.config.max_strikes,
            "remaining_seconds": remaining(a.exam, a), "connected": request.app.state.recorder.connected(a.id),
            "events": events,
        })
    return _private(results)


@router.get("/socket-logs")
def socket_logs(exam_id: int | None = None, attempt_id: int | None = None,
                after_id: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=500), db=Depends(get_db)):
    query = db.query(TelemetryLog).filter_by(event_type="SOCKET_ALERT")
    if attempt_id is not None:
        query = query.filter_by(attempt_id=attempt_id)
    if exam_id is not None:
        query = query.join(ExamAttempt).filter(ExamAttempt.exam_id == exam_id)
    # The initial poll shows recent history. Later polls drain new records in order.
    if after_id:
        rows = query.filter(TelemetryLog.id > after_id).order_by(TelemetryLog.id).limit(limit).all()
    else:
        rows = reversed(query.order_by(TelemetryLog.id.desc()).limit(limit).all())
    return _private([{"id": row.id, "attempt_id": row.attempt_id, "created_at": _timestamp(row),
                      "details": _details(row)} for row in rows])


@router.get("/attempts/{attempt_id}/live-peek")
def live_peek(attempt_id: int, request: Request, db=Depends(get_db)):
    attempt = db.get(ExamAttempt, attempt_id)
    if not attempt:
        raise HTTPException(404, "Attempt not found")
    if (attempt.status in ACTIVE and attempt.submitted_at is None and attempt.exam.is_active
            and time_left(attempt.exam, attempt, now_utc()) > 0):
        frame = request.app.state.recorder.live_peek(attempt_id)
        if frame:
            return Response(frame, media_type="image/jpeg", headers=PRIVATE)
    return Response(status_code=204, headers=PRIVATE)


@router.get("/attempts/{attempt_id}/evidence/{event_id}/{kind}")
def evidence(attempt_id: int, event_id: int, kind: Literal["snapshot", "replay"], db=Depends(get_db)):
    row = (db.query(TelemetryLog).filter_by(id=event_id, attempt_id=attempt_id)
           .filter(TelemetryLog.event_type.in_(FLAGS - {"SCREEN_VIOLATION"})).first())
    item = _details(row).get("evidence") if row else None
    missing = HTTPException(404, "Evidence unavailable or expired")
    if not isinstance(item, dict) or item.get("attempt_id") != attempt_id:
        raise missing
    key = item.get("key")
    if not isinstance(key, str) or not re.fullmatch(r"eg-[a-f0-9]{32}", key):
        raise missing
    name, mime = (media.SNAPSHOT, "image/jpeg") if kind == "snapshot" else (media.REPLAY, "video/webm")
    folder = media.EVIDENCE_DIR / key
    path = folder / name
    if (folder.is_symlink() or path.is_symlink() or not path.is_file()
            or path.resolve().parent.parent != media.EVIDENCE_DIR):
        raise missing
    return FileResponse(path, media_type=mime, headers=PRIVATE)


class Intervention(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["warn", "pause", "resume", "lock", "unlock", "dismiss"]
    message: str | None = Field(None, min_length=1, max_length=500)
    incident_id: str | None = Field(None, pattern=r"^[0-9a-f]{32}$")
    reason: str | None = Field(None, min_length=1, max_length=500)


def _dismiss(db, attempt, incident_id):
    rows = _events(db, [attempt.id])
    dismissed = set()
    pending = set()
    charges = {}
    for row in rows:
        data = _details(row)
        key = data.get("incident_id")
        if not key:
            continue
        if row.event_type == "ADMIN_DISMISS":
            dismissed.add(key)
        elif row.event_type in FLAGS:
            # A single incident can contain multiple rules and multiple recordings.
            charges[key] = max(charges.get(key, 0), data.get("strike_delta", 0))
            if row.event_type == "PROCTOR_NEEDS_REVIEW":
                pending.add(key)
    if incident_id not in charges:
        raise HTTPException(404, "Incident not found for this attempt")
    if incident_id in dismissed:
        raise HTTPException(409, "Incident already dismissed")
    if charges[incident_id] and attempt.violation_count > 0:
        attempt.violation_count -= 1
    if incident_id in pending and not pending - dismissed - {incident_id}:
        if attempt.status == "NEEDS_REVIEW":
            attempt.status = "IN_PROGRESS"
        elif attempt.control and attempt.control.resume_status == "NEEDS_REVIEW":
            attempt.control.resume_status = "IN_PROGRESS"


@router.post("/attempts/{attempt_id}/actions")
def intervene(attempt_id: int, body: Intervention, request: Request,
              db=Depends(get_db), admin=Depends(require_admin)):
    attempt = db.query(ExamAttempt).filter_by(id=attempt_id).with_for_update().first()
    if not attempt:
        raise HTTPException(404, "Attempt not found")
    now = now_utc()
    before = attempt.status
    strikes = attempt.violation_count
    if (before not in ACTIVE | CONTROL_ONLY or attempt.submitted_at is not None
            or not attempt.exam.is_active or time_left(attempt.exam, attempt, now) <= 0):
        raise HTTPException(409, "Attempt is closed or ineligible")
    action = body.action
    if (action == "warn") != bool(body.message) or (action == "dismiss") != bool(body.incident_id):
        raise HTTPException(400, "Use message only for warn and incident_id only for dismiss")
    recorder = request.app.state.recorder
    control = control_for(attempt)
    if action == "warn":
        if not recorder.connected(attempt_id):
            raise HTTPException(409, "Student socket is offline")
    elif action == "dismiss":
        _dismiss(db, attempt, body.incident_id)
    elif action == "pause" and before in ACTIVE:
        freeze_timer(attempt, now)
        attempt.status = "PAUSED_BY_ADMIN"
    elif action == "lock" and before in ACTIVE | {"PAUSED_BY_ADMIN"}:
        freeze_timer(attempt, now)
        attempt.status = "LOCKED_CHEATING"
    elif action == "resume" and before == "PAUSED_BY_ADMIN":
        resume_timer(attempt, now)
        attempt.status = control.resume_status or "IN_PROGRESS"
    elif action == "unlock" and before == "LOCKED_CHEATING":
        resume_timer(attempt, now)
        attempt.status = "IN_PROGRESS"
    else:
        raise HTTPException(409, f"Cannot {action} an attempt in {before}")
    details = {
        **body.model_dump(exclude_none=True), "admin_id": admin.id, "previous_status": before,
        "status": attempt.status, "strikes": attempt.violation_count,
        "strike_delta": attempt.violation_count - strikes,
        "remaining_seconds": remaining(attempt.exam, attempt),
    }
    audit = log(db, attempt, client_ip(request), 0, "ADMIN_" + action.upper(), json.dumps(details))
    db.flush()
    if action == "warn":
        control.warning_id = audit.id
    else:
        control.revision = audit.id
    db.commit()
    if action in {"pause", "lock"}:
        recorder.clear_attempt(attempt_id)
    return _private({"attempt_id": attempt_id, **details})
