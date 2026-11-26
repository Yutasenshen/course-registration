"""POST /api/chat — natural-language requests handled by the LangGraph agent."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.agent import graph
from app.auth import Principal, current_user

router = APIRouter(prefix="/api", tags=["chat"])


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@router.post("/chat")
def chat(body: ChatBody, user: Principal = Depends(current_user)):
    try:
        answer = graph.chat(user, body.message)
    except graph.AssistantUnavailable as e:
        raise HTTPException(503, detail={"ok": False, "code": "ASSISTANT_UNAVAILABLE", "message": str(e)})
    return {"answer": answer}
