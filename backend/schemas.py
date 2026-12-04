from typing import List, Optional
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


def ok(data=None, code=200):
    return JSONResponse(status_code=code, content={"success": True, "data": data, "error": None})


class Question(BaseModel):
    q: str = Field(min_length=1)
    options: List[str] = Field(min_length=2)


class ExamCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    duration_minutes: int = Field(gt=0, le=600)
    questions: List[Question] = Field(min_length=1)
    answer_key: List[int]
    access_pin: str = Field(min_length=4, max_length=20)


class ExamUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    duration_minutes: Optional[int] = Field(default=None, gt=0, le=600)
    questions: Optional[List[Question]] = None
    answer_key: Optional[List[int]] = None
    access_pin: Optional[str] = Field(default=None, min_length=4, max_length=20)


class StartIn(BaseModel):
    pin: str


class HeartbeatIn(BaseModel):
    sent_at: float


class SubmitIn(BaseModel):
    answers: List[int]