"""CPU analysis of one exam-room JPEG. No persistence, strikes or lock decisions."""

import math
import os
from contextlib import ExitStack
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from threading import Lock

import cv2
import mediapipe as mp
import numpy as np
from PIL import Image

from backend.proctor_storage import PROCTOR_MODELS_DIR


# Match the canvas in ExamRoomView.vue. Check dimensions before allocating pixels.
WIDTH, HEIGHT = 320, 240
MAX_FRAME_BYTES = 256 * 1024
OBJECT_LABELS = ("cell phone", "book")
Box = tuple[int, int, int, int]  # left, top, right, bottom in pixels


class InvalidFrame(ValueError):
    """A camera/transport error, never a missing-face observation."""


def decode_jpeg(jpeg: bytes) -> np.ndarray:
    if not isinstance(jpeg, bytes) or not 0 < len(jpeg) <= MAX_FRAME_BYTES:
        raise InvalidFrame("Expected a binary JPEG of at most 256 KiB")
    if not jpeg.endswith(b"\xff\xd9"):
        raise InvalidFrame("Incomplete JPEG")
    try:
        with Image.open(BytesIO(jpeg), formats=["JPEG"]) as image:
            if image.size != (WIDTH, HEIGHT):
                raise InvalidFrame("Expected a 320x240 frame")
            return np.asarray(image.convert("RGB"))
    except (OSError, Image.DecompressionBombError) as exc:
        raise InvalidFrame("Cannot decode camera JPEG") from exc


@dataclass(frozen=True)
class DetectedObject:
    label: str
    confidence: float
    box: Box


@dataclass(frozen=True)
class FrameAnalysis:
    brightness: float
    low_light: bool
    faces: tuple[Box, ...] = ()
    hands: tuple[Box, ...] = ()
    objects: tuple[DetectedObject, ...] = ()
    yaw_deg: float | None = None
    pitch_deg: float | None = None
    hand_near_ear: bool = False
    hand_near_mouth: bool = False

    @property
    def face_count(self) -> int | None:
        # None means the lighting check skipped inference. Zero means no face detected.
        return None if self.low_light else len(self.faces)

    def head_turned(self, yaw_limit: float = 30, pitch_limit: float = 25) -> bool:
        """Approximate head orientation, not eye gaze or intent."""
        return ((self.yaw_deg is not None and abs(self.yaw_deg) >= yaw_limit)
                or (self.pitch_deg is not None and abs(self.pitch_deg) >= pitch_limit))

    def confidence(self, label: str) -> float:
        return max((obj.confidence for obj in self.objects if obj.label == label), default=0.0)


def _clip_box(left, top, right, bottom) -> Box:
    return (max(0, min(WIDTH - 1, int(left))), max(0, min(HEIGHT - 1, int(top))),
            max(0, min(WIDTH - 1, int(right))), max(0, min(HEIGHT - 1, int(bottom))))


def _point(landmark):
    return landmark.x * WIDTH, landmark.y * HEIGHT


def _landmark_box(landmarks) -> Box:
    xs, ys = zip(*map(_point, landmarks))
    return _clip_box(min(xs), min(ys), max(xs), max(ys))


def _head_angles(matrix):
    # The third column gives the face's forward axis in camera coordinates.
    x, y, z = matrix[:3, 2]
    if not np.isfinite([x, y, z]).all() or math.hypot(x, y, z) < 1e-6:
        return None, None
    return (math.degrees(math.atan2(x, z)),
            math.degrees(math.atan2(-y, math.hypot(x, z))))


def _hand_proximity(face, hands):
    # Face mesh cheek edges approximate ears. Use fingertips rather than the
    # wrist and scale the distance with face size, not a fixed pixel radius.
    left, right = _point(face[234]), _point(face[454])
    radius = 0.22 * math.dist(left, right)
    tips = [_point(hand[i]) for hand in hands for i in (4, 8, 12, 16, 20)]

    def near(a, b):
        return any(min(math.dist(tip, a), math.dist(tip, b)) < radius for tip in tips)

    return near(left, right), near(_point(face[13]), _point(face[14]))


class ProctorAnalyzer:
    """Own one instance per API worker. Use a context manager or call close().

    IMAGE mode keeps no tracking history between students. Serialize access to
    the shared native models. Call from a worker thread, outside the event loop.
    """

    def __init__(self, models_dir: Path = PROCTOR_MODELS_DIR, *, low_light_limit: float | None = None):
        if low_light_limit is None:
            low_light_limit = float(os.getenv("PROCTOR_LOW_LIGHT_LIMIT", "35"))
        if not 0 < low_light_limit < 255:
            raise ValueError("Brightness limit must be between 0 and 255")
        self.low_light_limit = low_light_limit
        self._lock = Lock()
        self._closed = False
        vision = mp.tasks.vision

        def cpu(filename):
            return mp.tasks.BaseOptions(
                model_asset_path=str(models_dir / filename),
                delegate=mp.tasks.BaseOptions.Delegate.CPU,
            )

        # Clean up earlier models even if a later model fails to load.
        with ExitStack() as stack:
            face_options = vision.FaceLandmarkerOptions(
                base_options=cpu("face_landmarker.task"), num_faces=3,
                output_facial_transformation_matrixes=True,
            )
            hand_options = vision.HandLandmarkerOptions(
                base_options=cpu("hand_landmarker.task"), num_hands=2,
            )
            object_options = vision.ObjectDetectorOptions(
                base_options=cpu("efficientdet_lite0.tflite"),
                # Keep weak candidates for measurement. The policy sets its own alert threshold.
                category_allowlist=list(OBJECT_LABELS), score_threshold=0.2, max_results=6,
            )
            self._face = stack.enter_context(vision.FaceLandmarker.create_from_options(face_options))
            self._hand = stack.enter_context(vision.HandLandmarker.create_from_options(hand_options))
            self._object = stack.enter_context(vision.ObjectDetector.create_from_options(object_options))
            self._models = stack.pop_all()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        with self._lock:
            self._closed = True
            self._models.close()

    def analyze(self, jpeg: bytes) -> FrameAnalysis:
        rgb = decode_jpeg(jpeg)
        brightness = float(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).mean())
        with self._lock:
            if self._closed:
                raise RuntimeError("Analyzer is closed")
            if brightness < self.low_light_limit:
                return FrameAnalysis(brightness, low_light=True)
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            result = self._face.detect(image)
            hands = self._hand.detect(image).hand_landmarks
            detections = self._object.detect(image).detections

        faces = result.face_landmarks
        yaw = pitch = None
        ear = mouth = False
        # With multiple people we cannot assign a head or a hand to the candidate.
        if len(faces) == 1:
            if result.facial_transformation_matrixes:
                yaw, pitch = _head_angles(result.facial_transformation_matrixes[0])
            ear, mouth = _hand_proximity(faces[0], hands)

        objects = []
        for detection in detections:
            b = detection.bounding_box
            box = _clip_box(b.origin_x, b.origin_y, b.origin_x + b.width, b.origin_y + b.height)
            for category in detection.categories:
                if category.category_name in OBJECT_LABELS:
                    objects.append(DetectedObject(category.category_name, category.score, box))

        return FrameAnalysis(
            brightness=brightness, low_light=False,
            faces=tuple(map(_landmark_box, faces)), hands=tuple(map(_landmark_box, hands)),
            objects=tuple(objects), yaw_deg=yaw, pitch_deg=pitch,
            hand_near_ear=ear, hand_near_mouth=mouth,
        )


def annotate_jpeg(jpeg: bytes, result: FrameAnalysis) -> bytes:
    """Render only when a caller needs a review image. Nothing is saved here."""
    frame = cv2.cvtColor(decode_jpeg(jpeg), cv2.COLOR_RGB2BGR)

    def caption(text, x, y, color):
        size, _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.4, 1)
        origin = (max(2, min(x, WIDTH - size[0] - 3)), max(12, min(y, HEIGHT - 4)))
        for ink, thickness in (((0, 0, 0), 3), (color, 1)):
            cv2.putText(frame, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.4, ink,
                        thickness, cv2.LINE_AA)

    def draw(box, label, color):
        x, y, right, bottom = box
        cv2.rectangle(frame, (x, y), (right, bottom), color, 2)
        caption(label, x, y - 4 if y > 16 else bottom + 13, color)

    for box in result.faces:
        draw(box, "Face", (100, 235, 100))
    for box in result.hands:
        draw(box, "Hand", (250, 215, 80))
    for obj in result.objects:
        draw(obj.box, f"{obj.label} {obj.confidence:.0%}", (30, 180, 255))

    text = "Low light - check camera" if result.low_light else f"Faces: {result.face_count}"
    if result.yaw_deg is not None and result.pitch_deg is not None:
        text += f"  Yaw {result.yaw_deg:.0f}  Pitch {result.pitch_deg:.0f}"
    near = [name for name, found in (("ear", result.hand_near_ear), ("mouth", result.hand_near_mouth)) if found]
    if near:
        caption("Hand near " + " / ".join(near), 4, HEIGHT - 22, (250, 215, 80))
    caption(text, 4, HEIGHT - 6, (255, 255, 255))
    ok, encoded = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise RuntimeError("Could not encode annotated JPEG")
    return encoded.tobytes()
