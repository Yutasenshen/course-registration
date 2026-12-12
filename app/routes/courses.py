"""GET /api/courses?q=&dept=&area=, GET /api/course-filters"""
from fastapi import APIRouter, Depends, Query

from app import registration_service as svc
from app.auth import Principal, current_user

router = APIRouter(prefix="/api", tags=["courses"])


# 課程搜尋 API：關鍵字、系所、通識向度三個篩選條件；登入即可使用
@router.get("/courses")
def search_courses(q: str = Query("", max_length=100),
                   dept: str = Query("", max_length=3, description="ET, CS, ME, MI, DT or GEN (general education)"),
                   area: str = Query("", max_length=1, description="general education area A-F"),
                   user: Principal = Depends(current_user)):
    return svc.search_sections(q, dept, area)


# 下拉選單的選項（系所與通識向度）
@router.get("/course-filters")
def course_filters(user: Principal = Depends(current_user)):
    """Choices for the department and general education area menus."""
    return svc.catalog_filters()
