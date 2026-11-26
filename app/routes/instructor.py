"""Instructor: my sections, roster, grades."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import registration_service as svc
from app.auth import Principal, require_instructor
from app.routes._errors import raise_if_failed

router = APIRouter(prefix="/api", tags=["instructor"])


class GradeBody(BaseModel):
    grade: str | None = Field(default=None, max_length=2)   # null = clear the grade


@router.get("/instructor/sections")
def my_sections(user: Principal = Depends(require_instructor)):
    return svc.instructor_sections(user)


@router.get("/sections/{section_id}/roster")
def roster(section_id: str, user: Principal = Depends(require_instructor)):
    return raise_if_failed(svc.get_roster(user, section_id))


@router.put("/sections/{section_id}/grades/{student_id}")
def update_grade(section_id: str, student_id: str, body: GradeBody, user: Principal = Depends(require_instructor)):
    return raise_if_failed(svc.set_grade(user, section_id, student_id, body.grade))
