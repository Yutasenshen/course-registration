"""POST /api/login, POST /api/logout, GET /api/me"""
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.agent import graph
from app.auth import Principal, check_login, clear_session, current_user, save_session

router = APIRouter(prefix="/api", tags=["session"])


class LoginBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=128)


# 登入：驗證帳密後把身分存進 session
@router.post("/login")
def login(body: LoginBody, request: Request):
    principal = check_login(body.username.strip(), body.password)
    if principal is None:
        raise HTTPException(401, detail={"ok": False, "code": "BAD_LOGIN"})
    save_session(request, principal)
    return {"ok": True, "role": principal.role, "name": principal.name}


# 登出：清除這位使用者的聊天記憶與 session
@router.post("/logout")
def logout(request: Request):
    data = request.session.get("user")
    if data:
        graph.forget(Principal(**data))
    clear_session(request)
    return {"ok": True}


# 目前登入者的基本資料，網頁用來顯示名字與角色
@router.get("/me")
def me(user: Principal = Depends(current_user)):
    return {"user_id": user.user_id, "name": user.name, "role": user.role}
