"""Student: GET/POST /api/enrollments, DELETE /api/enrollments/{section_id}"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import registration_service as svc
from app.auth import Principal, require_student
from app.routes._errors import raise_if_failed

router = APIRouter(prefix="/api", tags=["enrollments"])


class SectionBody(BaseModel):
    section_id: str = Field(min_length=1, max_length=16)


# 我的課表（限學生）
@router.get("/enrollments")
def my_enrollments(user: Principal = Depends(require_student)):
    return svc.get_enrollments(user)


# 網頁加選（限學生）：呼叫和聊天機器人相同的 add_enrollment
@router.post("/enrollments", status_code=201)
def add(body: SectionBody, user: Principal = Depends(require_student)):
    return raise_if_failed(svc.add_enrollment(user, body.section_id))


# 網頁退選（限學生）：呼叫和聊天機器人相同的 drop_enrollment
@router.delete("/enrollments/{section_id}")
def drop(section_id: str, user: Principal = Depends(require_student)):
    return raise_if_failed(svc.drop_enrollment(user, section_id))
