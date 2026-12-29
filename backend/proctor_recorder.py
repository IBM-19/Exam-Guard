"""Short, silent replays and private snapshots for the single API worker."""

import asyncio
import logging
import re
import tempfile
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from uuid import uuid4

import cv2

from backend.proctor_ai import HEIGHT, WIDTH, FrameAnalysis, annotate_jpeg, decode_jpeg
from backend.proctor_storage import EVIDENCE_DIR, EVIDENCE_RETENTION_DAYS, MAX_EVIDENCE_STORAGE_MB


FPS = 2.5
WINDOW_SECONDS = 8
MAX_FRAMES = int(FPS * WINDOW_SECONDS)
STALE_SECONDS = 2
SNAPSHOT = "snapshot.jpg"
REPLAY = "replay.webm"
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Evidence:
    attempt_id: int
    key: str
    duration_seconds: float

    @property
    def snapshot(self) -> str:
        return f"{self.key}/{SNAPSHOT}"

    @property
    def replay(self) -> str:
        return f"{self.key}/{REPLAY}"


def _write_replay(path: Path, frames: tuple[tuple[float, bytes], ...]) -> float:
    """Sample by arrival time, ending on the flagged frame. Never pad a short history."""
    end = frames[-1][0]
    count = min(MAX_FRAMES, 1 + round((end - frames[0][0]) * FPS))
    # Chrome can end playback before play() resolves on a one-frame WebM.
    # Encode that one still twice at double rate, keeping the original duration.
    repeats = 2 if count == 1 else 1
    writer = cv2.VideoWriter(
        str(path), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"VP80"), FPS * repeats, (WIDTH, HEIGHT)
    )
    try:
        if not writer.isOpened():
            raise OSError("WebM/VP8 encoder unavailable")
        for index in reversed(range(count)):
            target = end - index / FPS
            _, jpeg = min(frames, key=lambda frame: abs(frame[0] - target))
            bgr = cv2.cvtColor(decode_jpeg(jpeg), cv2.COLOR_RGB2BGR)
            for _ in range(repeats):
                writer.write(bgr)
    finally:
        writer.release()

    # VideoWriter.write has no success return value. Reject truncated output.
    reader = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        if not reader.isOpened() or not all(reader.read()[0] for _ in range(count * repeats)):
            raise OSError("Incomplete WebM replay")
    finally:
        reader.release()
    return count / FPS


class AttemptBuffer:
    """A session owns only compressed frames. Decoded images are never queued."""

    def __init__(self, recorder, attempt_id: int):
        self._recorder = recorder
        self._attempt_id = attempt_id
        self._frames = deque(maxlen=MAX_FRAMES)
        self._lock = Lock()
        self._closed = False

    def record(self, jpeg: bytes, *, flagged: FrameAnalysis | None = None) -> Evidence | None:
        """Pass the matching analysis only when the policy requests evidence."""
        decode_jpeg(jpeg)  # Reject bad frames before they can reach Live Peek or the replay.
        with self._lock:
            if self._closed:
                raise RuntimeError("Recording session ended")
            now = time.monotonic()
            if self._frames and now - self._frames[-1][0] >= STALE_SECONDS:
                self._frames.clear()
            while self._frames and now - self._frames[0][0] >= WINDOW_SECONDS:
                self._frames.popleft()
            self._frames.append((now, jpeg))
            if flagged is None:
                return None
            history = tuple(self._frames)
        # Encoding runs outside the buffer lock so Live Peek stays responsive.
        return self._recorder._save(self._attempt_id, history, flagged)

    def peek(self) -> bytes | None:
        with self._lock:
            if self._frames and time.monotonic() - self._frames[-1][0] < STALE_SECONDS:
                return self._frames[-1][1]
            return None

    def clear(self):
        """Drop pre-pause footage without ending the control connection."""
        with self._lock:
            self._frames.clear()

    def close(self):
        with self._lock:
            self._closed = True
            self._frames.clear()


class ProctorRecorder:
    """One per process. The caller handles authentication and attempt ownership."""

    def __init__(self):
        self._sessions: dict[int, AttemptBuffer] = {}
        self._sessions_lock = Lock()
        self._storage_lock = Lock()

    @contextmanager
    def session(self, attempt_id: int):
        """Use around the socket receive loop so disconnect always releases RAM."""
        buffer = AttemptBuffer(self, attempt_id)
        with self._sessions_lock:
            if attempt_id in self._sessions:
                raise ValueError("Attempt already has an active recorder")
            self._sessions[attempt_id] = buffer
        try:
            yield buffer
        finally:
            with self._sessions_lock:
                self._sessions.pop(attempt_id)
                buffer.close()

    def live_peek(self, attempt_id: int) -> bytes | None:
        with self._sessions_lock:
            active = self._sessions.get(attempt_id)
            return active.peek() if active else None

    def connected(self, attempt_id: int) -> bool:
        with self._sessions_lock:
            return attempt_id in self._sessions

    def clear_attempt(self, attempt_id: int):
        with self._sessions_lock:
            active = self._sessions.get(attempt_id)
            if active:
                active.clear()

    def _save(self, attempt_id: int, frames, analysis: FrameAnalysis) -> Evidence:
        key = "eg-" + uuid4().hex
        with self._storage_lock:
            EVIDENCE_DIR.mkdir(parents=True, mode=0o700, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=EVIDENCE_DIR, prefix=f".pending-{key}-") as work:
                folder = Path(work)
                (folder / SNAPSHOT).write_bytes(annotate_jpeg(frames[-1][1], analysis))
                duration = _write_replay(folder / REPLAY, frames)
                size = sum(path.stat().st_size for path in folder.iterdir())
                self._prune(reserve=size)
                # Publish both files in one rename on the same filesystem.
                folder.rename(EVIDENCE_DIR / key)
        return Evidence(attempt_id, key, duration)

    def cleanup(self) -> int:
        with self._storage_lock:
            return self._prune(reserve=0)

    def _prune(self, reserve: int) -> int:
        """Remove expired event pairs, then the oldest pairs needed for space."""
        limit = MAX_EVIDENCE_STORAGE_MB * 1024 * 1024
        if reserve > limit:
            raise OSError("Single recording exceeds the evidence storage limit")
        if not EVIDENCE_DIR.exists():
            return 0
        now = time.time()
        cutoff = now - EVIDENCE_RETENTION_DAYS * 86400
        entries = []
        total = reserve
        for folder in EVIDENCE_DIR.iterdir():
            pending = re.fullmatch(r"\.pending-eg-[0-9a-f]{32}-[a-z0-9_]{8}", folder.name)
            if not pending and not re.fullmatch(r"eg-[0-9a-f]{32}", folder.name):
                continue
            if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent != EVIDENCE_DIR:
                continue
            created = folder.stat().st_mtime
            # A crashed encoder may leave an unpublished folder. Never prune a live write.
            if pending and now - created < 3600:
                continue
            files = list(folder.iterdir())
            if any(p.name not in (SNAPSHOT, REPLAY) or p.is_symlink() or not p.is_file() for p in files):
                continue
            size = sum(p.stat().st_size for p in files)
            entries.append((0 if pending else created, folder, files, size))
            total += size
        removed = 0
        for created, folder, files, size in sorted(entries):
            if created > cutoff and total <= limit:
                break
            for path in files:
                path.unlink()
            folder.rmdir()
            total -= size
            removed += 1
        return removed

    async def maintain(self):
        """Sweep on startup and hourly even if no new incident arrives."""
        while True:
            try:
                await asyncio.to_thread(self.cleanup)
            except OSError:
                logger.exception("Could not clean up expired proctor evidence")
            await asyncio.sleep(3600)
