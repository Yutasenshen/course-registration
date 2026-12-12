"""Administrator: /api/admin/... (every route requires role = admin), and the add / drop period
for every signed-in user: GET /api/registration-period."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app import admin_service as adm
from app import registration_service as svc
from app.auth import Principal, current_user, require_admin
from app.routes._errors import raise_if_failed

router = APIRouter(prefix="/api", tags=["admin"])


# 加退選開放時段（所有登入者都可以查，學生頁用來顯示尚未開放的頁面）
@router.get("/registration-period")
def registration_period(user: Principal = Depends(current_user)):
    return svc.registration_period()


class SectionBody(BaseModel):
    section_id: str | None = Field(default=None, max_length=9)
    capacity: int
    required: bool = False
    open_year: int | None = None
    open_own_dept: bool = True
    id_parity: str | None = None
    notes: str | None = Field(default=None, max_length=1000)
    notes_zh: str | None = Field(default=None, max_length=1000)
    instructor_ids: list[str] = []
    slots: list[dict] = []
    only_depts: list[str] = []
    excluded_depts: list[str] = []
    confirm: bool = False


class CourseBody(BaseModel):
    course_id: str = Field(min_length=6, max_length=6)
    department: str = Field(min_length=2, max_length=2)
    title: str = Field(min_length=1, max_length=200)
    credits: int
    level: str
    ge_area: str | None = None


class ReasonBody(BaseModel):
    reason: str = Field(default="", max_length=300)


class PeriodBody(BaseModel):
    opens_at: str      # ISO 8601 with offset, e.g. 2027-01-05T09:00:00+08:00
    closes_at: str


class StudentSectionBody(BaseModel):
    student_id: str = Field(min_length=1, max_length=10)
    section_id: str = Field(min_length=1, max_length=16)
    reason: str = Field(default="", max_length=300)


class PasswordBody(BaseModel):
    password: str = Field(min_length=1, max_length=72)


class ActiveBody(BaseModel):
    active: bool


# 表單選項
@router.get("/admin/lookups")
def lookups(admin: Principal = Depends(require_admin)):
    return adm.lookups()


# 班級列表與單一班級
@router.get("/admin/sections")
def sections(q: str = "", dept: str = "", status: str = "", admin: Principal = Depends(require_admin)):
    return adm.list_sections(q, dept, status)


@router.get("/admin/sections/{section_id}")
def section(section_id: str, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.section_detail(section_id))


# 開新班（課號在網址中）、修改班級、取消開課、重新開課
@router.post("/admin/courses/{course_id}/sections", status_code=201)
def create_section(course_id: str, body: SectionBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.create_section(admin, course_id, body.model_dump()))


@router.put("/admin/sections/{section_id}")
def update_section(section_id: str, body: SectionBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.update_section(admin, section_id, body.model_dump()))


@router.post("/admin/sections/{section_id}/cancel")
def cancel_section(section_id: str, body: ReasonBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.cancel_section(admin, section_id, body.reason))


@router.post("/admin/sections/{section_id}/reopen")
def reopen_section(section_id: str, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.reopen_section(admin, section_id))


# 新增課程
@router.post("/admin/courses", status_code=201)
def create_course(body: CourseBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.create_course(admin, body.model_dump()))


# 加退選開放時段
@router.put("/admin/period")
def set_period(body: PeriodBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.set_period(admin, body.opens_at, body.closes_at))


# 選課總覽與操作紀錄
@router.get("/admin/overview")
def overview(admin: Principal = Depends(require_admin)):
    return adm.overview()


@router.get("/admin/log")
def log(limit: int = 200, admin: Principal = Depends(require_admin)):
    return adm.activity_log(limit)


# 代學生加退選
@router.get("/admin/students")
def students(admin: Principal = Depends(require_admin)):
    return adm.students()


@router.get("/admin/students/{student_id}/enrollments")
def student_enrollments(student_id: str, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.student_enrollments(student_id))


@router.post("/admin/enrollments", status_code=201)
def add_for_student(body: StudentSectionBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.admin_add(admin, body.student_id, body.section_id, body.reason))


@router.post("/admin/enrollments/drop")
def drop_for_student(body: StudentSectionBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.admin_drop(admin, body.student_id, body.section_id, body.reason))


# 帳號管理
@router.get("/admin/users")
def users(q: str = "", role: str = "", admin: Principal = Depends(require_admin)):
    return adm.list_users(q, role)


@router.post("/admin/users/{user_id}/password")
def reset_password(user_id: int, body: PasswordBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.reset_password(admin, user_id, body.password))


@router.post("/admin/users/{user_id}/active")
def set_active(user_id: int, body: ActiveBody, admin: Principal = Depends(require_admin)):
    return raise_if_failed(adm.set_active(admin, user_id, body.active))
