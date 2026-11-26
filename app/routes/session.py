"""POST /api/login, POST /api/logout, GET /api/me"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.agent import graph
from app.auth import Principal, check_login, clear_session, current_user, save_session

router = APIRouter(prefix="/api", tags=["session"])


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


@router.post("/login")
def login(body: LoginBody, request: Request):
    principal = check_login(body.username.strip(), body.password)
    if principal is None:
        raise HTTPException(401, detail={"ok": False, "code": "BAD_LOGIN"})
    save_session(request, principal)
    return {"ok": True, "role": principal.role, "name": principal.name}


@router.post("/logout")
def logout(request: Request):
    data = request.session.get("user")
    if data:
        graph.forget(Principal(**data))
    clear_session(request)
    return {"ok": True}


@router.get("/me")
def me(user: Principal = Depends(current_user)):
    return {"user_id": user.user_id, "name": user.name, "role": user.role}
