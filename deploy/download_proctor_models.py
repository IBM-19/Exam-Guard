"""Run python -m deploy.download_proctor_models from the project root."""

import argparse
import hashlib
import shutil
import tempfile
from pathlib import Path
from urllib.request import urlopen

from backend.proctor_storage import EVIDENCE_DIR, PROCTOR_MODELS_DIR

BASE_URL = "https://storage.googleapis.com/mediapipe-models/"
# Versioned Google MediaPipe Tasks artifacts. Keep each digest tied to its URL.
MODELS = {
    "face_landmarker/face_landmarker/float16/1/face_landmarker.task":
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    "hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task":
        "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1",
    "object_detector/efficientdet_lite0/int8/1/efficientdet_lite0.tflite":
        "0720bf247bd76e6594ea28fa9c6f7c5242be774818997dbbeffc4da460c723bb",
}


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def ensure_model(source: str, expected: str, check_only: bool) -> None:
    target = PROCTOR_MODELS_DIR / Path(source).name
    if target.is_file() and digest(target) == expected:
        print(f"Verified {target.name}")
        return
    if check_only:
        raise ValueError(f"Missing or corrupt model: {target.name}")

    print(f"Downloading {target.name}", flush=True)
    with tempfile.TemporaryDirectory(dir=PROCTOR_MODELS_DIR) as work:
        pending = Path(work) / target.name
        with urlopen(BASE_URL + source, timeout=60) as response, pending.open("wb") as output:
            shutil.copyfileobj(response, output)
        if digest(pending) != expected:
            raise ValueError(f"Checksum mismatch for {target.name}")
        pending.replace(target)
    print(f"Installed and verified {target.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify offline without changing files")
    args = parser.parse_args()
    try:
        for path in (PROCTOR_MODELS_DIR, EVIDENCE_DIR):
            if not args.check:
                path.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not path.is_dir():
                raise ValueError(f"Missing directory: {path}")
        for source, expected in MODELS.items():
            ensure_model(source, expected, args.check)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Proctor setup failed: {exc}\n")


if __name__ == "__main__":
    main()
