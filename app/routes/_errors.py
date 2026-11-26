"""Turn a service result {"ok": False, "code": ...} into an HTTP error response."""
from fastapi import HTTPException

STATUS = {
    "FORBIDDEN": 403,
    "SECTION_NOT_FOUND": 404,
    "NOT_ENROLLED": 404,
    "BAD_GRADE": 422,
}


def raise_if_failed(result: dict) -> dict:
    """Return the result on success; otherwise raise 4xx with the result as the body's detail."""
    if result.get("ok") is False:
        raise HTTPException(STATUS.get(result["code"], 409), detail=result)
    return result
