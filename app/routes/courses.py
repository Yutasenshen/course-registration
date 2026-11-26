"""GET /api/courses?q="""
from fastapi import APIRouter, Depends, Query

from app import registration_service as svc
from app.auth import Principal, current_user

router = APIRouter(prefix="/api", tags=["courses"])


@router.get("/courses")
def search_courses(q: str = Query("", max_length=100), user: Principal = Depends(current_user)):
    return svc.search_sections(q)
