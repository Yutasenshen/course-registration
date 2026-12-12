"""Login and identity.

Who the user is comes ONLY from the signed session cookie — never from the URL,
the request body, or anything the LLM produces.
"""
from dataclasses import asdict, dataclass

import bcrypt
from fastapi import HTTPException, Request

from app.db import pool


@dataclass(frozen=True)
# 登入者的身分資料，存在 session 裡；frozen=True 表示建立後不能修改
class Principal:
    user_id: int
    role: str                        # 'student' | 'instructor' | 'admin'
    name: str
    student_id: str | None = None
    instructor_id: str | None = None


# 登入驗證：用帳號查出使用者，再以 bcrypt 比對密碼雜湊
def check_login(username: str, password: str) -> Principal | None:
    with pool.connection() as conn:
        row = conn.execute(
            """
            SELECT u.user_id, u.password_hash, u.role, u.student_id, u.instructor_id, u.active,
                   COALESCE(s.name, i.name, u.display_name, u.username) AS name
            FROM users u
            LEFT JOIN students s    ON s.student_id = u.student_id
            LEFT JOIN instructors i ON i.instructor_id = u.instructor_id
            WHERE upper(u.username) = upper(%s)          -- B11202012 or b11202012
            """,
            (username,),
        ).fetchone()
    # 帳號不存在或密碼錯誤都回傳 None，不透露是哪一項錯
    if row is None or not bcrypt.checkpw(password.encode(), row["password_hash"].encode()):
        return None
    # 帳號被管理者停用時不能登入
    if not row["active"]:
        return None
    return Principal(
        user_id=row["user_id"], role=row["role"], name=row["name"],
        student_id=row["student_id"], instructor_id=row["instructor_id"],
    )


# 產生 bcrypt 密碼雜湊（含隨機 salt），資料庫只存雜湊值
def hash_password(password: str) -> str:
    """Helper for creating new accounts: python -c "from app.auth import hash_password; print(hash_password('pw'))" """
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


# ---------- session helpers ----------
# 登入成功後把身分寫進簽章過的 session cookie
def save_session(request: Request, principal: Principal) -> None:
    request.session.clear()
    request.session["user"] = asdict(principal)


def clear_session(request: Request) -> None:
    request.session.clear()


# ---------- FastAPI dependencies ----------
# 從 session 取出目前登入者；沒有登入就回傳 401
def current_user(request: Request) -> Principal:
    data = request.session.get("user")
    if not data:
        raise HTTPException(401, detail={"ok": False, "code": "NOT_LOGGED_IN"})
    # 帳號登入後被停用：下一個請求就視為登出
    with pool.connection() as conn:
        row = conn.execute("SELECT active FROM users WHERE user_id = %s", (data["user_id"],)).fetchone()
    if row is None or not row["active"]:
        request.session.clear()
        raise HTTPException(401, detail={"ok": False, "code": "NOT_LOGGED_IN"})
    return Principal(**data)


# 只允許學生呼叫的 API 使用；其他角色回傳 403
def require_student(request: Request) -> Principal:
    user = current_user(request)
    if user.role != "student":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    return user


# 只允許教師呼叫的 API 使用；其他角色回傳 403
def require_instructor(request: Request) -> Principal:
    user = current_user(request)
    if user.role != "instructor":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    return user


# 只允許管理者呼叫的 API 使用；其他角色回傳 403
def require_admin(request: Request) -> Principal:
    user = current_user(request)
    if user.role != "admin":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    return user
