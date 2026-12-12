"""Turn a service result {"ok": False, "code": ...} into an HTTP error response."""
from fastapi import HTTPException

# 錯誤代碼對應的 HTTP 狀態碼；其他規則不符（衝堂、超修等）一律 409
STATUS = {
    "FORBIDDEN": 403,
    "SECTION_NOT_FOUND": 404,
    "NOT_ENROLLED": 404,
    "BAD_GRADE": 422,
    "STUDENT_NOT_FOUND": 404,
    "COURSE_NOT_FOUND": 404,
    "USER_NOT_FOUND": 404,
    "REASON_REQUIRED": 422,
    "BAD_TIME": 422,
    "BAD_SLOT": 422,
    "BAD_CAPACITY": 422,
    "BAD_PASSWORD": 422,
    "BAD_COURSE": 422,
    "BAD_COURSE_ID": 422,
    "BAD_SECTION_ID": 422,
}


def raise_if_failed(result: dict) -> dict:
    """Return the result on success; otherwise raise 4xx with the result as the body's detail."""
    # service 回傳失敗時轉成 HTTP 錯誤，錯誤代碼放在回應內容
    if result.get("ok") is False:
        raise HTTPException(STATUS.get(result["code"], 409), detail=result)
    return result
