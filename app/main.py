"""FastAPI entry point.

Run from the project root:
    uvicorn app.main:app --reload
Then open http://localhost:8000/
"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from app.config import HTTPS_ONLY, SESSION_SECRET
from app.db import pool
from app.routes import admin, chat, courses, enrollments, instructor, session

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
# 伺服器啟動時開啟連線池，關閉時釋放連線
async def lifespan(app: FastAPI):
    pool.open(wait=True, timeout=10)
    yield
    pool.close()


app = FastAPI(title="Course Registration API", lifespan=lifespan)

# Signed session cookie: HttpOnly, SameSite=Lax; Secure when HTTPS_ONLY=true (deployment).
# session 中介層：用 SESSION_SECRET 簽章 cookie，防止使用者竄改身分
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    same_site="lax",
    https_only=HTTPS_ONLY,
    max_age=8 * 3600,  # 登入 8 小時後過期
)

# 註冊所有 /api 路由
for module in (session, courses, enrollments, instructor, chat, admin):
    app.include_router(module.router)

# The frontend (static/index.html, student.html, ...). Mounted last so /api/* wins.
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
