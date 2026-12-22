from __future__ import annotations

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from ..db import get_db
from ..security import SecurityConfigError, verify_token


def require_auth(authorization: str | None = Header(default=None)) -> str:
    """Bearer token (not a cookie), so browsers never attach it automatically: no CSRF exposure."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Authentication required"})
    try:
        ok = verify_token(authorization.split(" ", 1)[1].strip())
    except SecurityConfigError:
        ok = False
    if not ok:
        raise HTTPException(401, detail={"code": "unauthorized", "message": "Invalid or expired token"})
    return "admin"


DB = Depends(get_db)
Auth = Depends(require_auth)


def page_params(page: int = 1, page_size: int = 25) -> tuple[int, int]:
    return max(1, page), min(max(1, page_size), 100)
