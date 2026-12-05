"""Login and identity.

Who the user is comes ONLY from the signed session cookie — never from the URL,
the request body, or anything the LLM produces.
"""
from dataclasses import asdict, dataclass

import bcrypt
from fastapi import HTTPException, Request

from app.db import pool


@dataclass(frozen=True)
class Principal:
    user_id: int
    role: str                        # 'student' | 'instructor'
    name: str
    student_id: str | None = None
    instructor_id: str | None = None


def check_login(username: str, password: str) -> Principal | None:
    with pool.connection() as conn:
        row = conn.execute(
            """
            SELECT u.user_id, u.password_hash, u.role, u.student_id, u.instructor_id,
                   COALESCE(s.name, i.name) AS name
            FROM users u
            LEFT JOIN students s    ON s.student_id = u.student_id
            LEFT JOIN instructors i ON i.instructor_id = u.instructor_id
            WHERE upper(u.username) = upper(%s)          -- B11202012 or b11202012
            """,
            (username,),
        ).fetchone()
    if row is None or not bcrypt.checkpw(password.encode(), row["password_hash"].encode()):
        return None
    return Principal(
        user_id=row["user_id"], role=row["role"], name=row["name"],
        student_id=row["student_id"], instructor_id=row["instructor_id"],
    )


def hash_password(password: str) -> str:
    """Helper for creating new accounts: python -c "from app.auth import hash_password; print(hash_password('pw'))" """
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


# ---------- session helpers ----------
def save_session(request: Request, principal: Principal) -> None:
    request.session.clear()
    request.session["user"] = asdict(principal)


def clear_session(request: Request) -> None:
    request.session.clear()


# ---------- FastAPI dependencies ----------
def current_user(request: Request) -> Principal:
    data = request.session.get("user")
    if not data:
        raise HTTPException(401, detail={"ok": False, "code": "NOT_LOGGED_IN"})
    return Principal(**data)


def require_student(request: Request) -> Principal:
    user = current_user(request)
    if user.role != "student":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    return user


def require_instructor(request: Request) -> Principal:
    user = current_user(request)
    if user.role != "instructor":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    return user
