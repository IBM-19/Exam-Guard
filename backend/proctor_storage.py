"""Proctor storage settings shared by the setup command and the backend."""

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")


def storage_path(name: str, default: str) -> Path:
    value = os.getenv(name, default).strip()
    if not value:
        raise ValueError(f"{name} must specify a private directory")
    path = (ROOT / Path(value).expanduser()).resolve()
    public = (ROOT / "uploads").resolve()
    if path.is_relative_to(public) or public.is_relative_to(path):
        raise ValueError(f"{name} must be separate from public uploads")
    return path


def positive_int(name: str, default: int) -> int:
    value = int(os.getenv(name, str(default)))
    if value < 1:
        raise ValueError(f"{name} must be positive")
    return value


PROCTOR_MODELS_DIR = storage_path("PROCTOR_MODELS_DIR", "private_storage/models")
EVIDENCE_DIR = storage_path("EVIDENCE_DIR", "private_storage/evidence")
if EVIDENCE_DIR.is_relative_to(PROCTOR_MODELS_DIR) or PROCTOR_MODELS_DIR.is_relative_to(EVIDENCE_DIR):
    raise ValueError("Model and evidence directories must be separate")

EVIDENCE_RETENTION_DAYS = positive_int("EVIDENCE_RETENTION_DAYS", 7)
MAX_EVIDENCE_STORAGE_MB = positive_int("MAX_EVIDENCE_STORAGE_MB", 500)
