"""Convert consecutive frame observations into recommendations for one exam attempt."""

import math
import os
import time
from dataclasses import dataclass, fields
from uuid import uuid4

from backend.proctor_ai import FrameAnalysis


@dataclass(frozen=True)
class PolicyConfig:
    max_strikes: int = 3
    auto_lock_on_max_strikes: bool = False
    instant_lock_high_conf: bool = False
    no_face_seconds: float = 5.0
    multiple_faces_seconds: float = 3.0
    object_confidence: float = 0.75
    object_frames: int = 2
    yaw_degrees: float = 30.0
    pitch_degrees: float = 25.0
    look_tip_seconds: float = 1.0
    looking_away_seconds: float = 5.0
    hand_seconds: float = 4.0
    low_light_seconds: float = 9.0
    no_face_cooldown: float = 15.0
    multiple_faces_cooldown: float = 20.0
    object_cooldown: float = 20.0
    looking_away_cooldown: float = 15.0
    hand_cooldown: float = 25.0
    low_light_cooldown: float = 20.0
    max_gap_seconds: float = 1.5
    merge_seconds: float = 2.0

    def __post_init__(self):
        for field in fields(self):
            value = getattr(self, field.name)
            if field.type is bool:
                if type(value) is not bool:
                    raise ValueError(f"{field.name} must be true or false")
            elif not math.isfinite(value) or value <= 0:
                raise ValueError(f"{field.name} must be finite and positive")
        if type(self.max_strikes) is not int or type(self.object_frames) is not int or self.object_frames < 2:
            raise ValueError("Use whole numbers for max_strikes and object_frames (at least 2 frames)")
        if not 0.2 <= self.object_confidence <= 1:
            raise ValueError("object_confidence must be between the detector floor (0.2) and 1")
        if self.yaw_degrees > 180 or self.pitch_degrees > 90:
            raise ValueError("Invalid head angle limits")
        if self.look_tip_seconds >= self.looking_away_seconds:
            raise ValueError("The head-position tip must precede the warning")

    @classmethod
    def from_env(cls):
        values = {}
        for field in fields(cls):
            key = field.name.upper()
            if key not in ("MAX_STRIKES", "AUTO_LOCK_ON_MAX_STRIKES", "INSTANT_LOCK_HIGH_CONF"):
                key = "PROCTOR_" + key
            if key not in os.environ:
                continue
            raw = os.environ[key].strip()
            if field.type is bool:
                if raw.lower() not in ("true", "false"):
                    raise ValueError(f"{key} must be true or false")
                values[field.name] = raw.lower() == "true"
            else:
                try:
                    values[field.name] = field.type(raw)
                except ValueError as exc:
                    raise ValueError(f"Invalid number for {key}") from exc
        return cls(**values)


@dataclass(frozen=True)
class PolicyEvent:
    event_type: str
    rules: tuple[str, ...]
    message: str
    strikes: int
    max_strikes: int
    strike_delta: int = 0
    priority: str = "info"
    save_evidence: bool = False
    alert: bool = False
    admin_only: bool = False
    incident_id: str | None = None

    @property
    def locked(self) -> bool:
        return self.event_type == "locked"


@dataclass
class _Run:
    started: float
    samples: int = 0
    fired: bool = False
    advised: bool = False


_MESSAGES = {
    "phone": "A possible phone was detected. Please keep phones out of view.",
    "book": "A possible book was detected. Please check the exam rules.",
    "multiple_faces": "More than one face is visible. Please check your surroundings.",
    "no_face": "Please move back into the camera view.",
    "looking_away": "Please face the screen when possible.",
}


class ProctorPolicy:
    """Use one instance per attempt, in frame order. Only the server supplies time."""

    def __init__(self, config: PolicyConfig | None = None, *, strikes: int = 0):
        self.config = config or PolicyConfig.from_env()
        if type(strikes) is not int or not 0 <= strikes <= self.config.max_strikes:
            raise ValueError("Invalid initial strike count")
        self.strikes = strikes
        self._runs: dict[str, _Run] = {}
        self._ready_at: dict[str, float] = {}
        self._last_time = -math.inf
        self._last_incident = -math.inf
        self._incident_id = None
        self._locked = False

    def interrupt(self):
        """Break continuity on pause or disconnect. Keep strikes and cooldowns."""
        self._runs.clear()

    def after_intervention(self, strikes):
        """Start a new incident after review without immediately repeating a dismissed flag."""
        updated = ProctorPolicy(self.config, strikes=min(strikes, self.config.max_strikes))
        updated._ready_at = self._ready_at.copy()
        return updated

    def _time(self, now):
        now = time.monotonic() if now is None else now
        if not math.isfinite(now) or now < self._last_time:
            raise ValueError("Frame times must be finite and nondecreasing")
        if now - self._last_time >= self.config.max_gap_seconds:
            self.interrupt()
        self._last_time = now
        return now

    def _notice(self, rule, message, now, cooldown, *, run=None, technical=False):
        if run and (run.advised or run.fired):
            return None
        if now < self._ready_at.get(rule, -math.inf):
            return None
        if run:
            run.advised = True
        self._ready_at[rule] = now + cooldown
        return PolicyEvent("technical_error" if technical else "advisory", (rule,), message,
                           self.strikes, self.config.max_strikes)

    def technical_error(self, *, now: float | None = None) -> PolicyEvent | None:
        """Invalid JPEG, camera loss or unavailable AI. Never treat this as no face."""
        now = self._time(now)
        self.interrupt()
        if not self._locked:
            return self._notice("technical", "Camera analysis interrupted. Please check your connection.",
                                now, 5, technical=True)

    def _observe(self, rule, now, seconds, cooldown, samples=1):
        run = self._runs.setdefault(rule, _Run(now))
        run.samples += 1
        if run.fired or now - run.started < seconds or run.samples < samples:
            return False
        if now < self._ready_at.get(rule, -math.inf):
            return False
        run.fired = True
        self._ready_at[rule] = now + cooldown
        return True

    def evaluate(self, frame: FrameAnalysis, *, now: float | None = None) -> PolicyEvent | None:
        """Return at most one event for a frame. No database, file or network I/O."""
        if self._locked:
            return None
        now = self._time(now)
        c = self.config
        if frame.low_light:
            self._runs = {k: v for k, v in self._runs.items() if k == "low_light"}
            if self._observe("low_light", now, c.low_light_seconds, c.low_light_cooldown):
                return PolicyEvent("needs_review", ("low_light",), "Camera visibility needs review.",
                                   self.strikes, c.max_strikes, priority="normal",
                                   save_evidence=True, alert=True, incident_id=uuid4().hex)
            return self._notice("light_tip", "Please improve the lighting or check your camera.",
                                now, c.low_light_cooldown, run=self._runs["low_light"])

        # Order by priority. A phone and a book cannot complete each other's streak.
        phone = frame.confidence("cell phone")
        strict_phone = c.instant_lock_high_conf and phone >= max(0.75, c.object_confidence)
        single = frame.face_count == 1
        conditions = {
            "phone": (phone >= c.object_confidence, 0, c.object_cooldown, 1 if strict_phone else c.object_frames),
            "book": (frame.confidence("book") >= c.object_confidence, 0, c.object_cooldown, c.object_frames),
            "multiple_faces": (frame.face_count > 1, c.multiple_faces_seconds, c.multiple_faces_cooldown, 1),
            "no_face": (frame.face_count == 0, c.no_face_seconds, c.no_face_cooldown, 1),
            "looking_away": (single and frame.head_turned(c.yaw_degrees, c.pitch_degrees),
                             c.looking_away_seconds, c.looking_away_cooldown, 1),
            "hand": (single and (frame.hand_near_ear or frame.hand_near_mouth),
                     c.hand_seconds, c.hand_cooldown, 1),
        }
        for rule in list(self._runs):
            if rule not in conditions or not conditions[rule][0]:
                del self._runs[rule]
        # Overlap with a previously flagged behavior is still the same incident.
        overlap = any(run.fired and name != "hand" for name, run in self._runs.items())
        fired = []
        for name, (present, seconds, cooldown, samples) in conditions.items():
            if present and self._observe(name, now, seconds, cooldown, samples):
                fired.append(name)
        # After an examiner unlock, honor the cooldown from the prior phone incident.
        strict_phone = strict_phone and self._runs["phone"].fired
        if strict_phone and "phone" not in fired:
            # A weaker phone detection may already be under review in this run.
            fired.insert(0, "phone")
        if fired == ["hand"]:
            return PolicyEvent("advisory", ("hand",), "Hand near ear or mouth.", self.strikes,
                               c.max_strikes, admin_only=True)
        if fired:
            separate = not overlap and now - self._last_incident >= c.merge_seconds
            if separate:
                self._last_incident = now
                self._incident_id = uuid4().hex
            return self._incident(tuple(fired), separate, strict_phone)

        look = self._runs.get("looking_away")
        if look and not look.fired and now - look.started >= c.look_tip_seconds:
            return self._notice("look_tip", _MESSAGES["looking_away"], now,
                                c.looking_away_cooldown, run=look)
        return None

    def _incident(self, rules, separate, strict_phone):
        c = self.config
        delta = int(separate and self.strikes < c.max_strikes)
        self.strikes += delta
        at_limit = self.strikes == c.max_strikes
        critical = "phone" in rules or "book" in rules
        multiple = "multiple_faces" in rules
        self._locked = (
            (at_limit and c.auto_lock_on_max_strikes)
            or strict_phone or (c.instant_lock_high_conf and multiple)
        )
        review = critical or multiple or at_limit
        event_type = "locked" if self._locked else "needs_review" if review else "warning"
        priority = "critical" if critical else "high" if review else "normal"
        message = _MESSAGES[rules[0]]
        if at_limit and not self._locked:
            message += " The strike limit was reached. An examiner will review your attempt."
        return PolicyEvent(event_type, rules, message, self.strikes, c.max_strikes,
                           strike_delta=delta, priority=priority, save_evidence=True, alert=review,
                           incident_id=self._incident_id)
