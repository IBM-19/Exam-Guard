"""Offline CPU timing and private replay check. Run python -m deploy.verify_proctor."""

import json
import math
import platform
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from backend import proctor_recorder as media
from backend.proctor_ai import HEIGHT, WIDTH, ProctorAnalyzer


def test_frame(index):
    image = np.full((HEIGHT, WIDTH, 3), 145, dtype=np.uint8)
    cv2.circle(image, (40 + 5 * index, 120), 28, (30, 150, 220), -1)
    ok, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 60])
    if not ok:
        raise RuntimeError("Could not generate test JPEG")
    return encoded.tobytes()


def verify_clip(frames, observation):
    # Use the recorder's real encoder with a fixed arrival timeline. Keep the
    # directory separate so its retention sweep cannot remove real evidence.
    history = tuple((i / media.FPS, jpeg) for i, jpeg in enumerate(frames[-media.MAX_FRAMES:]))
    with tempfile.TemporaryDirectory() as work, patch.object(media, "EVIDENCE_DIR", Path(work).resolve()):
        evidence = media.ProctorRecorder()._save(1, history, observation)
        snapshot = cv2.imread(str(Path(work) / evidence.snapshot))
        if snapshot is None or snapshot.shape[:2] != (HEIGHT, WIDTH):
            raise RuntimeError("Snapshot decoding failed")
        clip = cv2.VideoCapture(str(Path(work) / evidence.replay), cv2.CAP_FFMPEG)
        try:
            tag = int(clip.get(cv2.CAP_PROP_FOURCC)).to_bytes(4, "little").decode("ascii").lower()
            fps = clip.get(cv2.CAP_PROP_FPS)
            count = 0
            while True:
                ok, frame = clip.read()
                if not ok:
                    break
                if frame.shape[:2] != (HEIGHT, WIDTH):
                    raise RuntimeError("Incorrect replay resolution")
                count += 1
        finally:
            clip.release()
        if tag not in ("vp80", "vp08") or count != len(history) or not math.isclose(fps, media.FPS):
            raise RuntimeError(f"Unexpected WebM replay: {tag}, {count} frames at {fps} FPS")
        return {"codec": tag, "frames": count, "fps": fps, "seconds": count / fps}


def main():
    frames = [test_frame(i) for i in range(40)]
    analyzer = ProctorAnalyzer()
    timings = []
    try:
        for jpeg in frames[:3]:
            analyzer.analyze(jpeg)
        for jpeg in frames:
            start = time.perf_counter()
            observation = analyzer.analyze(jpeg)
            timings.append((time.perf_counter() - start) * 1000)
            if observation.low_light:
                raise RuntimeError("Low-light skip would invalidate CPU timing")
    finally:
        analyzer.close()
    print(json.dumps({
        "python": platform.python_version(), "opencv": cv2.__version__,
        "synthetic_frames": len(timings), "median_ms": round(statistics.median(timings), 2),
        "p95_ms": round(sorted(timings)[math.ceil(0.95 * len(timings)) - 1], 2),
        "replay": verify_clip(frames, observation),
    }, indent=2))


if __name__ == "__main__":
    main()
