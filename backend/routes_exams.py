import ipaddress
import json
import socket
import time
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from backend.database import get_db
from backend.models import Exam, ExamAttempt, TelemetryLog
from backend.security import get_current_user, require_admin, encrypt_text, decrypt_text
from backend.schemas import ExamCreate, ExamUpdate, StartIn, HeartbeatIn, SubmitIn, ok

router = APIRouter(prefix="/api/v1/exams", tags=["exams"])


def pub(e):
    return {"id": e.id, "title": e.title, "duration_minutes": e.duration_minutes,
            "questions": json.loads(e.questions_json)}


def get_exam(db, eid):
    e = db.query(Exam).filter(Exam.id == eid).first()
    if not e:
        raise HTTPException(404, "Exam not found")
    return e


def alert(msg):
    try:
        s = socket.create_connection(("127.0.0.1", 9000), timeout=1)
        s.sendall(msg.encode())
        s.recv(16)
        s.close()
    except OSError:
        pass


def subnet(ip):
    return str(ipaddress.ip_network(ip + "/24", strict=False))


def log(db, a, ip, rtt, ev):
    db.add(TelemetryLog(attempt_id=a.id, observed_ip=ip, rtt_ms=rtt, event_type=ev, timestamp=datetime.utcnow()))


def check_ip(db, a, ip, rtt):
    if ip != a.bound_ip or subnet(ip) != a.bound_subnet:
        a.status = "LOCKED_IP_MISMATCH"
        log(db, a, ip, rtt, "IP_MISMATCH")
        db.commit()
        alert("ALERT IP_MISMATCH user=%s exam=%s bound=%s observed=%s" % (a.user_id, a.exam_id, a.bound_ip, ip))
        raise HTTPException(403, "IP mismatch, attempt locked")


def active(db, eid, uid):
    a = db.query(ExamAttempt).filter(ExamAttempt.exam_id == eid, ExamAttempt.user_id == uid).order_by(ExamAttempt.id.desc()).first()
    if not a:
        raise HTTPException(404, "No attempt found")
    if a.status == "LOCKED_IP_MISMATCH":
        raise HTTPException(403, "Attempt locked")
    if a.status == "SUBMITTED":
        raise HTTPException(400, "Already submitted")
    return a


@router.post("")
def create(body: ExamCreate, db=Depends(get_db), u=Depends(require_admin)):
    if len(body.answer_key) != len(body.questions):
        raise HTTPException(400, "answer_key length must match questions")
    e = Exam(title=body.title, duration_minutes=body.duration_minutes,
             questions_json=json.dumps([q.model_dump() for q in body.questions]),
             encrypted_answer_key=encrypt_text(json.dumps(body.answer_key)),
             encrypted_access_pin=encrypt_text(body.access_pin), created_by=u.id)
    db.add(e)
    db.commit()
    db.refresh(e)
    return ok(pub(e), 201)


@router.get("")
def list_all(db=Depends(get_db), u=Depends(get_current_user)):
    return ok([pub(e) for e in db.query(Exam).all()])


@router.get("/{eid}")
def get_one(eid: int, db=Depends(get_db), u=Depends(get_current_user)):
    return ok(pub(get_exam(db, eid)))


@router.put("/{eid}")
def update(eid: int, body: ExamUpdate, db=Depends(get_db), u=Depends(require_admin)):
    e = get_exam(db, eid)
    if (body.questions is None) != (body.answer_key is None):
        raise HTTPException(400, "send questions and answer_key together")
    if body.questions is not None:
        if len(body.answer_key) != len(body.questions):
            raise HTTPException(400, "answer_key length must match questions")
        e.questions_json = json.dumps([q.model_dump() for q in body.questions])
        e.encrypted_answer_key = encrypt_text(json.dumps(body.answer_key))
    if body.title is not None:
        e.title = body.title
    if body.duration_minutes is not None:
        e.duration_minutes = body.duration_minutes
    if body.access_pin is not None:
        e.encrypted_access_pin = encrypt_text(body.access_pin)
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


@router.post("/{eid}/start")
def start(eid: int, body: StartIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    e = get_exam(db, eid)
    if decrypt_text(e.encrypted_access_pin) != body.pin:
        raise HTTPException(403, "Wrong PIN")
    ip = req.client.host
    a = db.query(ExamAttempt).filter(ExamAttempt.exam_id == eid, ExamAttempt.user_id == u.id).first()
    if a:
        a = active(db, eid, u.id)
        check_ip(db, a, ip, 0.0)
        code = 200
    else:
        a = ExamAttempt(exam_id=eid, user_id=u.id, bound_ip=ip, bound_subnet=subnet(ip),
                        started_at=datetime.utcnow(), status="IN_PROGRESS")
        db.add(a)
        db.commit()
        db.refresh(a)
        code = 201
    d = pub(e)
    d["attempt_id"] = a.id
    d["bound_ip"] = a.bound_ip
    d["bound_subnet"] = a.bound_subnet
    d["started_at"] = a.started_at.isoformat()
    return ok(d, code)


@router.post("/{eid}/heartbeat")
def heartbeat(eid: int, body: HeartbeatIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    get_exam(db, eid)
    a = active(db, eid, u.id)
    ip = req.client.host
    rtt = round(max(time.time() * 1000 - body.sent_at, 0.0), 2)
    check_ip(db, a, ip, rtt)
    log(db, a, ip, rtt, "HEARTBEAT_OK")
    db.commit()
    return ok({"rtt_ms": rtt, "observed_ip": ip, "status": a.status})


@router.post("/{eid}/submit")
def submit(eid: int, body: SubmitIn, req: Request, db=Depends(get_db), u=Depends(get_current_user)):
    e = get_exam(db, eid)
    a = active(db, eid, u.id)
    ip = req.client.host
    check_ip(db, a, ip, 0.0)
    now = datetime.utcnow()
    if now > a.started_at + timedelta(minutes=e.duration_minutes):
        a.status = "SUBMITTED"
        a.submitted_at = now
        log(db, a, ip, 0.0, "LATE_SUBMIT")
        db.commit()
        alert("ALERT LATE_SUBMIT user=%s exam=%s ip=%s" % (u.id, eid, ip))
        raise HTTPException(400, "Time is up")
    key = json.loads(decrypt_text(e.encrypted_answer_key))
    if len(body.answers) != len(key):
        raise HTTPException(400, "wrong number of answers")
    score = sum(1 for x, y in zip(body.answers, key) if x == y)
    a.score = score
    a.status = "SUBMITTED"
    a.submitted_at = now
    db.commit()
    return ok({"score": score, "total": len(key)})