"""POST /api/chat — natural-language requests handled by the LangGraph agent."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent import graph
from app.auth import Principal, current_user

router = APIRouter(prefix="/api", tags=["chat"])


# 聊天請求內容：訊息長度限制 1–1000 字
class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


# 聊天 API：學生與教師都可以用，身分從 session 取得後交給 LangGraph Agent
@router.post("/chat")
def chat(body: ChatBody, user: Principal = Depends(current_user)):
    # 管理者頁面沒有聊天機器人：管理操作只能透過有確認步驟的介面
    if user.role == "admin":
        raise HTTPException(403, detail={"ok": False, "code": "FORBIDDEN"})
    try:
        answer = graph.chat(user, body.message)
    # Ollama 沒有啟動或連不上時回傳 503
    except graph.AssistantUnavailable as e:
        raise HTTPException(503, detail={"ok": False, "code": "ASSISTANT_UNAVAILABLE", "message": str(e)})
    return {"answer": answer}
