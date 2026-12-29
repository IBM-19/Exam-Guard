from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import relationship
from backend.database import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    full_name = Column(String(150), nullable=False)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default="user", nullable=False)  # "user" or "admin"
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    attempts = relationship("ExamAttempt", back_populates="student")


class Exam(Base):
    __tablename__ = "exams"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, default="", nullable=False)
    duration_minutes = Column(Integer, default=30, nullable=False)
    questions_json = Column(Text, nullable=False)       # JSON list of questions (no answers)
    answer_key_enc = Column(Text, nullable=False)       # Fernet-encrypted JSON answer key
    access_pin_enc = Column(Text, nullable=False)       # Fernet-encrypted 6-digit exam PIN
    allowed_subnet = Column(String(64), nullable=True)  # Optional CIDR e.g. "192.168.1.0/24"
    is_active = Column(Boolean, default=True, nullable=False)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    attempts = relationship("ExamAttempt", back_populates="exam")


class ExamAttempt(Base):
    __tablename__ = "exam_attempts"

    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey("exams.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    bound_ip = Column(String(64), nullable=False)       # Client IP locked at /start
    status = Column(String(30), default="IN_PROGRESS", nullable=False)
    score = Column(Float, nullable=True)
    violation_count = Column(Integer, default=0, nullable=False)
    started_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)

    exam = relationship("Exam", back_populates="attempts")
    student = relationship("User", back_populates="attempts")
    logs = relationship("TelemetryLog", back_populates="attempt")
    control = relationship("AttemptControl", uselist=False, cascade="all, delete-orphan")


class AttemptControl(Base):
    """Optional per-attempt state. Existing attempts need no backfill."""
    __tablename__ = "attempt_controls"

    attempt_id = Column(Integer, ForeignKey("exam_attempts.id", ondelete="CASCADE"), primary_key=True)
    paused_at = Column(DateTime(timezone=True))
    paused_seconds = Column(Float, nullable=False, default=0)
    resume_status = Column(String(30), nullable=False, default="IN_PROGRESS")
    revision = Column(Integer, nullable=False, default=0)
    warning_id = Column(Integer, nullable=False, default=0)


class TelemetryLog(Base):
    __tablename__ = "telemetry_logs"

    id = Column(Integer, primary_key=True, index=True)
    attempt_id = Column(Integer, ForeignKey("exam_attempts.id"), nullable=False)
    event_type = Column(String(50), nullable=False)     # HEARTBEAT, IP_MISMATCH, SOCKET_ALERT, SUBMIT
    source_ip = Column(String(64), nullable=False)
    rtt_ms = Column(Float, nullable=True)
    details = Column(Text, default="", nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow, nullable=False)

    attempt = relationship("ExamAttempt", back_populates="logs")
