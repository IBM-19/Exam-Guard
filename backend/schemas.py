from typing import List, Literal, Optional, Union
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, model_validator


def ok(data=None, code=200):
    return JSONResponse(status_code=code, content={"success": True, "data": data, "error": None})


class Question(BaseModel):
    type: Literal["mcq", "subjective"] = "mcq"
    q: str = Field(min_length=1)
    image_url: Optional[str] = None
    options: List[str] = Field(default_factory=list)
    strictness: Literal["easy", "normal", "hard"] = "normal"
    marks: float = Field(default=1.0, gt=0, le=100)

    @model_validator(mode="after")
    def validate_question_fields(self):
        if self.type == "mcq" and len(self.options) < 2:
            raise ValueError("MCQ questions require at least 2 options")
        return self


class ExamCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=1000)
    duration_minutes: int = Field(gt=0, le=600)
    questions: List[Question] = Field(min_length=1)
    answer_key: List[Union[int, str]]
    access_pin: str = Field(min_length=4, max_length=20)


class ExamUpdate(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1, max_length=200)
    description: Optional[str] = Field(default=None, max_length=1000)
    duration_minutes: Optional[int] = Field(default=None, gt=0, le=600)
    questions: Optional[List[Question]] = None
    answer_key: Optional[List[Union[int, str]]] = None
    access_pin: Optional[str] = Field(default=None, min_length=4, max_length=20)


class StartIn(BaseModel):
    pin: str


class HeartbeatIn(BaseModel):
    sent_at: float


class ViolationIn(BaseModel):
    reason: str = Field(default="Tab switch or window focus lost", min_length=1, max_length=255)


class SubmitIn(BaseModel):
    answers: List[Union[int, str]]