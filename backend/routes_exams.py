import json
from fastapi import APIRouter, Depends, HTTPException
from backend.database import get_db
from backend.models import Exam, ExamAttempt, TelemetryLog
from backend.security import get_current_user, require_admin, encrypt_text, decrypt_text
from backend.schemas import ExamCreate, ExamUpdate, ok

router = APIRouter(prefix="/api/v1/exams", tags=["exams"])


def pub(e):
    return {"id": e.id, "title": e.title, "duration_minutes": e.duration_minutes,
            "questions": json.loads(e.questions_json)}


def get_exam(db, eid):
    e = db.query(Exam).filter(Exam.id == eid).first()
    if not e:
        raise HTTPException(404, "Exam not found")
    return e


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