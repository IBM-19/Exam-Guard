import ipaddress
import json
import socket
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from backend.database import get_db
from backend.models import AttemptControl, Exam, ExamAttempt, TelemetryLog, User
from backend.security import client_ip, get_current_user, require_admin, encrypt_text, decrypt_text
from backend.schemas import ExamCreate, ExamUpdate, StartIn, HeartbeatIn, ViolationIn, SubmitIn, ok

router = APIRouter(prefix="/api/v1/exams", tags=["exams"])

UPLOAD_DIR = Path("uploads/questions")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


def now_utc():
    return datetime.now(timezone.utc)


def naive(d):
    if d.tzinfo is not None:
        d = d.astimezone(timezone.utc).replace(tzinfo=None)
    return d


def subnet(ip):
    try:
        return str(ipaddress.ip_network(ip + "/24", strict=False))
    except ValueError:
        return f"{ip}/24"


def pub(e):
    questions = json.loads(e.questions_json)
    total_marks = sum(float(q.get("marks", 1.0)) for q in questions)
    return {
        "id": e.id,
        "title": e.title,
        "description": e.description,
        "duration_minutes": e.duration_minutes,
        "total_marks": round(total_marks, 2),
        "questions": questions,
    }


def control_for(attempt):
    if attempt.control is None:
        attempt.control = AttemptControl(paused_seconds=0, revision=0, warning_id=0)
    return attempt.control


def freeze_timer(attempt, now):
    control = control_for(attempt)
    if control.paused_at is None:
        control.paused_at = now
        control.resume_status = attempt.status


def resume_timer(attempt, now):
    control = control_for(attempt)
    if control.paused_at is not None:
        control.paused_seconds += max(0, (naive(now) - naive(control.paused_at)).total_seconds())
        control.paused_at = None


def time_left(exam, attempt, now):
    control = attempt.control
    end = naive(attempt.started_at) + timedelta(minutes=exam.duration_minutes)
    if control:
        end += timedelta(seconds=control.paused_seconds)
        now = control.paused_at or now
    return (end - naive(now)).total_seconds()


def remaining(e, a):
    return max(0, int(time_left(e, a, now_utc())))


def get_exam(db, eid):
    e = db.query(Exam).filter(Exam.id == eid).first()
    if not e:
        raise HTTPException(404, "Exam not found")
    return e


def alert(msg):
    try:
        with socket.create_connection(("127.0.0.1", 9000), timeout=1) as s:
            s.sendall(msg.encode())
            return s.recv(16) in (b"LOCAL", b"REMOTE")
    except OSError:
        return False


def log(db, a, ip, rtt, ev, det):
    row = TelemetryLog(attempt_id=a.id, event_type=ev, source_ip=ip, rtt_ms=rtt, details=det)
    db.add(row)
    return row


def exam_alert(db, a, ip, message):
    # The exam decision is already committed before contacting the daemon.
    delivered = alert(message)
    log(db, a, ip, 0, "SOCKET_ALERT", json.dumps({
        "payload": message, "port": 9000, "delivered": delivered,
    }))
    db.commit()


def check_ip(db, a, ip, rtt):
    if ip != a.bound_ip:
        a.status = "LOCKED_IP_MISMATCH"
        a.violation_count = (a.violation_count or 0) + 1
        log(db, a, ip, rtt, "IP_MISMATCH", "bound " + a.bound_ip + " observed " + ip)
        db.commit()
        exam_alert(db, a, ip, f"ALERT IP_MISMATCH user={a.user_id} exam={a.exam_id} bound={a.bound_ip} observed={ip}")
        raise HTTPException(403, "IP mismatch, attempt locked")


def active(db, eid, uid, *, allow_pause=False):
    # Serialize status changes with the proctor while preserving review access.
    a = (db.query(ExamAttempt).filter_by(exam_id=eid, user_id=uid)
         .order_by(ExamAttempt.id.desc()).with_for_update().first())
    if not a:
        raise HTTPException(404, "No attempt found")
    if a.status == "LOCKED_IP_MISMATCH" or (a.status == "LOCKED_CHEATING" and not allow_pause):
        raise HTTPException(403, f"Attempt locked ({a.status})")
    if a.status == "SUBMITTED" or a.submitted_at is not None:
        raise HTTPException(400, "Already submitted")
    if a.status == "PAUSED_BY_ADMIN" and not allow_pause:
        raise HTTPException(409, "Exam paused by examiner")
    return a


def validate_key_matches_questions(questions, answer_key):
    if len(answer_key) != len(questions):
        raise HTTPException(400, "answer_key length must match questions")
    for idx, (q, ans) in enumerate(zip(questions, answer_key)):
        q_type = q.type if hasattr(q, "type") else q.get("type", "mcq")
        opts = q.options if hasattr(q, "options") else q.get("options", [])
        if q_type == "mcq":
            if not isinstance(ans, int) or isinstance(ans, bool) or ans < 0 or ans >= len(opts):
                raise HTTPException(400, f"Question {idx + 1} (MCQ) requires a valid integer option index")
        elif q_type == "subjective":
            if not isinstance(ans, str) or not ans.strip():
                raise HTTPException(400, f"Question {idx + 1} (Subjective) requires a non-empty reference answer string")


@router.post("/upload-image")
async def upload_question_image(file: UploadFile = File(...), u=Depends(require_admin)):
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(400, f"Unsupported image format. Allowed: {', '.join(sorted(ALLOWED_EXTS))}")
    raw = await file.read()
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(400, "Image exceeds 5 MB limit")
    safe_name = f"{uuid.uuid4().hex}{ext}"
    dest = UPLOAD_DIR / safe_name
    with open(dest, "wb") as f:
        f.write(raw)
    return ok({"image_url": f"/api/v1/uploads/questions/{safe_name}"}, 201)


@router.post("")
def create(body: ExamCreate, db=Depends(get_db), u=Depends(require_admin)):
    validate_key_matches_questions(body.questions, body.answer_key)
    e = Exam(
        title=body.title,
        description=body.description,
        duration_minutes=body.duration_minutes,
        questions_json=json.dumps([q.model_dump() for q in body.questions]),
        answer_key_enc=encrypt_text(json.dumps(body.answer_key)),
        access_pin_enc=encrypt_text(body.access_pin),
        created_by=u.id,
    )
    db.add(e)
    db.commit()
    db.refresh(e)
    return ok(pub(e), 201)


@router.get("")
def list_all(db=Depends(get_db), u=Depends(get_current_user)):
    return ok([pub(e) for e in db.query(Exam).all()])


@router.get("/my-attempts")
def my_attempts(db=Depends(get_db), u=Depends(get_current_user)):
    rows = db.query(ExamAttempt).filter(ExamAttempt.user_id == u.id).order_by(ExamAttempt.id.desc()).all()
    out = []
    for a in rows:
        e = db.query(Exam).filter(Exam.id == a.exam_id).first()
        out.append({
            "attempt_id": a.id,
            "exam_id": a.exam_id,
            "exam_title": e.title if e else "",
            "status": a.status,
            "score": a.score,
            "total": pub(e)["total_marks"] if e else None,
            "started_at": naive(a.started_at).isoformat(),
            "submitted_at": naive(a.submitted_at).isoformat() if a.submitted_at else None,
        })
    return ok(out)


@router.get("/attempts/{aid}")
def attempt_detail(aid: int, db=Depends(get_db), u=Depends(get_current_user)):
    a = db.query(ExamAttempt).filter(ExamAttempt.id == aid).first()
    if not a or (a.user_id != u.id and u.role != "admin"):
        raise HTTPException(404, "Attempt not found")
    e = db.query(Exam).filter(Exam.id == a.exam_id).first()
    report = None
    for lg in db.query(TelemetryLog).filter(TelemetryLog.attempt_id == a.id).order_by(TelemetryLog.id.desc()).all():
        if lg.event_type == "AI_GRADING_REPORT":
            report = json.loads(lg.details)
            break
    return ok({
        "attempt_id": a.id,
        "exam_id": a.exam_id,
        "exam_title": e.title if e else "",
        "status": a.status,
        "score": a.score,
        "total": pub(e)["total_marks"] if e else None,
        "violation_count": a.violation_count,
        "started_at": naive(a.started_at).isoformat(),
        "submitted_at": naive(a.submitted_at).isoformat() if a.submitted_at else None,
        "breakdown": report,
    })


@router.get("/{eid}")
def get_one(eid: int, db=Depends(get_db), u=Depends(get_current_user)):
    return ok(pub(get_exam(db, eid)))


@router.put("/{eid}")
def update(eid: int, body: ExamUpdate, db=Depends(get_db), u=Depends(require_admin)):
    e = get_exam(db, eid)
    if (body.questions is None) != (body.answer_key is None):
        raise HTTPException(400, "send questions and answer_key together")
    if body.questions is not None:
        validate_key_matches_questions(body.questions, body.answer_key)
        e.questions_json = json.dumps([q.model_dump() for q in body.questions])
        e.answer_key_enc = encrypt_text(json.dumps(body.answer_key))
    if body.title is not None:
        e.title = body.title
    if body.description is not None:
        e.description = body.description
    if body.duration_minutes is not None:
        e.duration_minutes = body.duration_minutes
    if body.access_pin is not None:
        e.access_pin_enc = encrypt_text(body.access_pin)
    db.commit()
    return ok(pub(e))


@router.delete("/{eid}")
def delete(eid: int, db=Depends(get_db), u=Depends(require_admin)):
    e = get_exam(db, eid)
    for a in db.query(ExamAttempt).filter(ExamAttempt.exam_id == eid).all():
        db.query(TelemetryLog).filter(TelemetryLog.attempt_id == a.id).delete()
        db.delete(a)
    db.delete(e)
    db.commit()
    return ok({"deleted": eid})


@router.get("/{eid}/attempts")
def list_attempts(eid: int, db=Depends(get_db), u=Depends(require_admin)):
    get_exam(db, eid)
    rows = db.query(ExamAttempt).filter(ExamAttempt.exam_id == eid).order_by(ExamAttempt.id.desc()).all()
    out = []
    for a in rows:
        student = db.query(User).filter(User.id == a.user_id).first()
        logs = db.query(TelemetryLog).filter(TelemetryLog.attempt_id == a.id).all()
        report = None
        for lg in reversed(logs):
            if lg.event_type == "AI_GRADING_REPORT":
                report = json.loads(lg.details)
                break
        beats = [lg for lg in logs if lg.event_type == "HEARTBEAT_OK"]
        last = beats[-1] if beats else None
        out.append({
            "attempt_id": a.id,
            "user_id": a.user_id,
            "bound_subnet": subnet(a.bound_ip),
            "last_rtt_ms": last.rtt_ms if last else None,
            "last_seen": naive(last.created_at).isoformat() if last else None,
            "student_name": student.full_name if student else f"User #{a.user_id}",
            "student_email": student.email if student else "",
            "bound_ip": a.bound_ip,
            "status": a.status,
            "score": a.score,
            "violation_count": a.violation_count,
            "started_at": naive(a.started_at).isoformat(),
            "submitted_at": naive(a.submitted_at).isoformat() if a.submitted_at else None,
            "grading_report": report,
        })
    return ok(out)


@router.post("/{eid}/start")
def start(eid: int, body: StartIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    e = get_exam(db, eid)
    if decrypt_text(e.access_pin_enc) != body.pin:
        raise HTTPException(403, "Wrong PIN")
    ip = client_ip(req)
    a = db.query(ExamAttempt).filter(ExamAttempt.exam_id == eid, ExamAttempt.user_id == u.id).first()
    if a:
        a = active(db, eid, u.id)
        check_ip(db, a, ip, 0.0)
        code = 200
    else:
        a = ExamAttempt(exam_id=eid, user_id=u.id, bound_ip=ip, started_at=now_utc(), status="IN_PROGRESS")
        db.add(a)
        db.commit()
        db.refresh(a)
        code = 201
    d = pub(e)
    d["attempt_id"] = a.id
    d["status"] = a.status
    d["bound_ip"] = a.bound_ip
    d["bound_subnet"] = subnet(a.bound_ip)
    d["started_at"] = naive(a.started_at).isoformat()
    d["remaining_seconds"] = remaining(e, a)
    return ok(d, code)


@router.post("/{eid}/heartbeat")
def heartbeat(eid: int, body: HeartbeatIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    get_exam(db, eid)
    a = active(db, eid, u.id, allow_pause=True)
    ip = client_ip(req)
    rtt = round(max(time.time() * 1000 - body.sent_at, 0.0), 2)
    check_ip(db, a, ip, rtt)
    log(db, a, ip, rtt, "HEARTBEAT_OK", "ok")
    db.commit()
    return ok({"rtt_ms": rtt, "observed_ip": ip, "status": a.status, "remaining_seconds": remaining(get_exam(db, eid), a)})


@router.post("/{eid}/violation")
def report_violation(eid: int, body: ViolationIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    e = get_exam(db, eid)
    a = active(db, eid, u.id)
    ip = client_ip(req)
    check_ip(db, a, ip, 0)
    now = now_utc()
    if time_left(e, a, now) <= 0:
        raise HTTPException(409, "Time is up")
    freeze_timer(a, now)
    a.status = "LOCKED_CHEATING"
    delta = int(a.violation_count < req.app.state.proctor.config.max_strikes)
    a.violation_count += delta
    log(db, a, ip, 0.0, "SCREEN_VIOLATION", json.dumps({
        "message": body.reason, "incident_id": uuid4().hex, "strike_delta": delta,
        "strikes": a.violation_count, "rules": ["screen"],
    }))
    db.commit()
    exam_alert(db, a, ip, f"ALERT SCREEN_VIOLATION user={u.id} exam={eid} ip={ip}")
    return ok({"status": a.status, "score": a.score, "reason": body.reason})


@router.post("/{eid}/submit")
def submit(eid: int, body: SubmitIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    e = get_exam(db, eid)
    a = active(db, eid, u.id)
    ip = client_ip(req)
    check_ip(db, a, ip, 0.0)
    if time_left(e, a, now_utc()) <= 0:
        a.status = "SUBMITTED"
        a.submitted_at = now_utc()
        log(db, a, ip, 0.0, "LATE_SUBMIT", "submitted after deadline")
        db.commit()
        exam_alert(db, a, ip, f"ALERT LATE_SUBMIT user={u.id} exam={eid} ip={ip}")
        raise HTTPException(400, "Time is up")

    questions = json.loads(e.questions_json)
    key = json.loads(decrypt_text(e.answer_key_enc))
    if len(body.answers) != len(key):
        raise HTTPException(400, "wrong number of answers")

    total_score = 0.0
    max_total = 0.0
    breakdown = []

    for idx, (q, stu_ans, ref_ans) in enumerate(zip(questions, body.answers, key)):
        q_type = q.get("type", "mcq")
        q_marks = float(q.get("marks", 1.0))
        max_total += q_marks

        if q_type == "mcq":
            is_correct = (stu_ans == ref_ans)
            awarded = q_marks if is_correct else 0.0
            total_score += awarded
            breakdown.append({
                "question_index": idx + 1,
                "type": "mcq",
                "awarded_marks": awarded,
                "max_marks": q_marks,
                "correct": is_correct,
            })
        else:
            # Load the separate text model only when a submission needs it.
            from backend.grader import grade_subjective

            strictness = q.get("strictness", "normal")
            res = grade_subjective(
                student_answer=str(stu_ans),
                reference_answer=str(ref_ans),
                strictness=strictness,
                max_marks=q_marks,
            )
            total_score += res["awarded_marks"]
            breakdown.append({
                "question_index": idx + 1,
                "type": "subjective",
                "student_answer": str(stu_ans),
                **res,
            })

    total_score = round(total_score, 2)
    max_total = round(max_total, 2)
    a.score = total_score
    a.status = "SUBMITTED"
    a.submitted_at = now_utc()
    log(db, a, ip, 0.0, "AI_GRADING_REPORT", json.dumps(breakdown))
    db.commit()
    return ok({"score": total_score, "total": max_total, "breakdown": breakdown})
