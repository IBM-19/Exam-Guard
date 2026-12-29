"""Authenticated exam camera channel. One runtime per API worker."""

import asyncio
import json
import logging
import time
from contextlib import ExitStack, suppress
from dataclasses import asdict, dataclass, field

import cv2
from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import contains_eager, joinedload
from starlette.concurrency import run_in_threadpool

from backend.config import COOKIE_SECURE
from backend.database import SessionLocal
from backend.models import Exam, ExamAttempt, TelemetryLog, User
from backend.proctor_ai import MAX_FRAME_BYTES, InvalidFrame, ProctorAnalyzer
from backend.proctor_policy import PolicyConfig, ProctorPolicy
from backend.routes_exams import alert, freeze_timer, log, now_utc, remaining, time_left
from backend.security import COOKIE_NAME, client_ip, decode_access_token

router = APIRouter()
logger = logging.getLogger(__name__)
ACTIVE = {"IN_PROGRESS", "NEEDS_REVIEW"}
CONTROL_ONLY = {"PAUSED_BY_ADMIN", "LOCKED_CHEATING"}
POLL_SECONDS = 2
MIN_INTERVAL = 0.2  # The camera normally sends one frame every 0.4 seconds.


class StreamDenied(Exception):
    """Do not reveal whether another candidate's attempt exists."""


@dataclass(frozen=True)
class Identity:
    attempt_id: int
    user_id: int
    ip: str
    expires: float


def authenticate(ws: WebSocket, attempt_id: int) -> Identity:
    if not 1 <= attempt_id <= 2_147_483_647:  # PostgreSQL integer primary key
        raise StreamDenied
    tls = ws.url.scheme == "wss"
    origin = ("https://" if tls else "http://") + ws.headers.get("host", "")
    if (COOKIE_SECURE and not tls) or ws.headers.get("origin") != origin:
        raise StreamDenied
    try:
        claims = decode_access_token(ws.cookies.get(COOKIE_NAME, ""))
        if claims.get("role") != "user":
            raise StreamDenied
        return Identity(attempt_id, int(claims["sub"]), client_ip(ws), float(claims["exp"]))
    except (HTTPException, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise StreamDenied from exc


def _attempt(db, identity, *, lock=False):
    query = (db.query(ExamAttempt).join(ExamAttempt.student).join(ExamAttempt.exam)
             .options(contains_eager(ExamAttempt.exam).load_only(Exam.duration_minutes))
             .filter(ExamAttempt.id == identity.attempt_id, ExamAttempt.user_id == identity.user_id,
                     User.role == "user", Exam.is_active.is_(True)))
    if lock:
        query = query.with_for_update(of=ExamAttempt)
    else:
        query = query.options(joinedload(ExamAttempt.control))
    attempt = query.first()
    if (not attempt or attempt.bound_ip != identity.ip or attempt.submitted_at is not None
            or attempt.status not in ACTIVE | CONTROL_ONLY or time.time() >= identity.expires):
        raise StreamDenied
    if time_left(attempt.exam, attempt, now_utc()) <= 0:
        raise StreamDenied
    return attempt


@dataclass(frozen=True)
class State:
    status: str
    strikes: int
    revision: int
    seconds: int = field(compare=False)
    warning_id: int = field(compare=False)

    @classmethod
    def from_attempt(cls, attempt):
        control = attempt.control
        return cls(attempt.status, attempt.violation_count, control.revision if control else 0,
                   remaining(attempt.exam, attempt), control.warning_id if control else 0)

    def message(self, config, event=None):
        data = {
            "type": "state_sync", "status": self.status, "strikes": self.strikes,
            "remaining_seconds": self.seconds,
            "max_strikes": config.max_strikes, "locked": self.status == "LOCKED_CHEATING",
        }
        if event:
            if event.event_type == "technical_error":
                category = "technical"
            elif event.rules[0] in ("light_tip", "low_light"):
                category = "lighting"
            else:
                category = "tip" if event.event_type == "advisory" else "behavior"
            data.update(type=event.event_type, message=event.message, priority=event.priority,
                        category=category)
        return data


def read_state(identity):
    with SessionLocal() as db:
        attempt = _attempt(db, identity)
        return State.from_attempt(attempt)


def warnings_since(attempt_id, after, through):
    with SessionLocal() as db:
        rows = (db.query(TelemetryLog).filter_by(attempt_id=attempt_id, event_type="ADMIN_WARN")
                .filter(TelemetryLog.id > after, TelemetryLog.id <= through)
                .order_by(TelemetryLog.id).all())
        return [json.loads(row.details)["message"] for row in rows]


def _persist(identity, previous, event, analysis, buffer, jpeg):
    """Commit the decision before attempting the separate loopback TCP alert."""
    with SessionLocal() as db:
        attempt = _attempt(db, identity, lock=True)
        current = State.from_attempt(attempt)
        if current != previous:
            return current, False  # Discard a stale decision after an examiner action.
        evidence = buffer.record(jpeg, flagged=analysis) if event.save_evidence else None
        if event.locked:
            freeze_timer(attempt, now_utc())
            attempt.status = "LOCKED_CHEATING"
        elif event.event_type == "needs_review":
            attempt.status = "NEEDS_REVIEW"
        attempt.violation_count += event.strike_delta
        state = State.from_attempt(attempt)
        details = asdict(event)
        if evidence:
            details["evidence"] = asdict(evidence)
            details["observation"] = {
                "face_count": analysis.face_count, "brightness": analysis.brightness,
                "yaw_deg": analysis.yaw_deg, "pitch_deg": analysis.pitch_deg,
                "phone": analysis.confidence("cell phone"), "book": analysis.confidence("book"),
            }
        log(db, attempt, identity.ip, 0, "PROCTOR_" + event.event_type.upper(), json.dumps(details))
        db.commit()
    if event.alert:
        payload = (f"ALERT PROCTOR attempt={identity.attempt_id} user={identity.user_id} "
                   f"incident={event.incident_id} rules={','.join(event.rules)} "
                   f"status={state.status} strikes={state.strikes}")
        delivered = alert(payload)
        with SessionLocal() as db:
            attempt = db.get(ExamAttempt, identity.attempt_id)
            if attempt:
                log(db, attempt, identity.ip, 0, "SOCKET_ALERT", json.dumps({
                    "incident_id": event.incident_id, "delivered": delivered, "port": 9000,
                    "payload": payload,
                }))
                db.commit()
    return state, True


class ProctorRuntime:
    def __init__(self, analyzer, config):
        self.analyzer = analyzer
        self.config = config
        self.recent = {}

    def resume(self, identity, state):
        cached = self.recent.pop((identity.attempt_id, identity.user_id), None)
        if cached:
            policy, revision, timer = cached
            timer.cancel()
            if policy.strikes == state.strikes and revision == state.revision:
                return policy
            return policy.after_intervention(state.strikes)
        return self.new_policy(state)

    def new_policy(self, state):
        return ProctorPolicy(self.config, strikes=min(state.strikes, self.config.max_strikes))

    def retain(self, identity, policy, revision):
        policy.interrupt()
        key = identity.attempt_id, identity.user_id
        timer = asyncio.get_running_loop().call_later(60, self.recent.pop, key, None)
        self.recent[key] = policy, revision, timer

    def close(self):
        for _, _, timer in self.recent.values():
            timer.cancel()
        self.recent.clear()
        if self.analyzer:
            self.analyzer.close()


def build_runtime():
    config = PolicyConfig.from_env()
    try:
        analyzer = ProctorAnalyzer()
    except (OSError, RuntimeError, ValueError):
        # Keep login and existing exams available during model installation.
        logger.exception("Proctor unavailable. Verify the local models and restart the API.")
        analyzer = None
    return ProctorRuntime(analyzer, config)


def _process(runtime, policy, buffer, identity, state, jpeg, received):
    """CPU, disk, SQL and TCP work runs on a worker thread, never the socket loop."""
    analysis = None
    try:
        if jpeg is None:
            raise InvalidFrame("Camera idle")
        analysis = runtime.analyzer.analyze(jpeg)
    except InvalidFrame:
        buffer.clear()
        event = policy.technical_error(now=received)
    except (RuntimeError, OSError, ValueError, cv2.error):
        logger.exception("Proctor analysis failed")
        buffer.clear()
        event = policy.technical_error(now=received)
    else:
        event = policy.evaluate(analysis, now=received)
        if not event or not event.save_evidence:
            buffer.record(jpeg)
    if not event:
        return state, policy, None
    state, accepted = _persist(identity, state, event, analysis, buffer, jpeg)
    if not accepted:
        buffer.clear()
        return state, runtime.new_policy(state), state.message(runtime.config)
    response = None if event.admin_only else state.message(runtime.config, event)
    return state, policy, response


async def _unavailable(ws, state, config, message):
    await ws.send_json(dict(state.message(config), type="technical_error", category="technical",
                            priority="info", message=message))
    await ws.close(code=1013)


async def _receive(ws, queue):
    # Drain the transport while inference runs. Only the newest pending frame matters.
    while True:
        packet = await ws.receive()
        if packet["type"] == "websocket.disconnect":
            item = None
        else:
            jpeg = packet.get("bytes")
            if jpeg is None or len(jpeg) > MAX_FRAME_BYTES:
                item = 1003 if jpeg is None else 1009
            else:
                item = (time.monotonic(), jpeg)
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(item)
        if not isinstance(item, tuple):
            return


@router.websocket("/ws/proctor/{attempt_id}")
async def proctor_socket(ws: WebSocket, attempt_id: int):
    runtime = ws.app.state.proctor
    with ExitStack() as stack:
        try:
            identity = authenticate(ws, attempt_id)
            state = await run_in_threadpool(read_state, identity)
            buffer = stack.enter_context(ws.app.state.recorder.session(attempt_id))
            policy = runtime.resume(identity, state)
        except (StreamDenied, ValueError):
            await ws.close(code=1008)
            return
        except SQLAlchemyError:
            logger.exception("Cannot check exam status")
            await ws.close(code=1013)
            return

        await ws.accept()
        queue = asyncio.Queue(maxsize=1)
        reader = asyncio.create_task(_receive(ws, queue))
        idle_reported = False
        last_warning = state.warning_id
        try:
            await ws.send_json(state.message(runtime.config))
            if runtime.analyzer is None:
                await _unavailable(ws, state, runtime.config, "Camera analysis unavailable.")
                return
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=POLL_SECONDS)
                except asyncio.TimeoutError:
                    item = (time.monotonic(), None)
                if item is None:
                    return
                if isinstance(item, int):
                    await ws.close(code=item)
                    return
                received, jpeg = item
                current = await run_in_threadpool(read_state, identity)
                if current.warning_id > last_warning:
                    messages = await run_in_threadpool(warnings_since, attempt_id, last_warning, current.warning_id)
                    for message in messages:
                        await ws.send_json(dict(current.message(runtime.config), type="admin_message",
                                                category="examiner", message=message))
                    last_warning = current.warning_id
                if current != state:
                    buffer.clear()
                    resumed = state.status in CONTROL_ONLY and current.status in ACTIVE
                    policy = policy.after_intervention(current.strikes)
                    state = current
                    idle_reported = False
                    update = state.message(runtime.config)
                    if resumed:
                        update["type"] = "unlocked"
                    await ws.send_json(update)
                    # Never analyze a frame sent before a resume.
                    continue
                # Review may intentionally stop the camera while the socket stays open.
                report_idle = state.status == "IN_PROGRESS" and not idle_reported
                if state.status in ACTIVE and (jpeg is not None or report_idle):
                    idle_reported = jpeg is None
                    state, policy, response = await run_in_threadpool(
                        _process, runtime, policy, buffer, identity, state, jpeg, received
                    )
                    if state.status in CONTROL_ONLY:
                        buffer.clear()
                    if response:
                        await ws.send_json(response)
                await asyncio.sleep(max(0, received + MIN_INTERVAL - time.monotonic()))
        except StreamDenied:
            await ws.close(code=1008)
        except (OSError, SQLAlchemyError, cv2.error):
            logger.exception("Proctor storage unavailable")
            await _unavailable(ws, state, runtime.config, "Camera recording unavailable. Please reconnect.")
        except WebSocketDisconnect:
            pass
        finally:
            reader.cancel()
            if state.strikes == policy.strikes:
                runtime.retain(identity, policy, state.revision)
            with suppress(asyncio.CancelledError, WebSocketDisconnect):
                await reader
