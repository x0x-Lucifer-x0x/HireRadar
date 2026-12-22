"""API Usage dashboard endpoints."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..services import usage
from ..services.common import audit
from .deps import Auth, DB

router = APIRouter(prefix="/api/v1/usage", dependencies=[Auth])


class LimitBody(BaseModel):
    value: int | None = Field(default=None, ge=1, le=100_000_000)   # None = do not track a limit
    unit: str = "requests"
    period: str = "month"
    warn_pct: int = Field(default=90, ge=50, le=99)
    auto_stop: bool = True


def _check(provider: str) -> None:
    if provider not in usage.PROVIDERS:
        raise HTTPException(404, detail={"code": "unknown_provider", "message": f"Unknown API: {provider}"})


@router.get("")
def get_usage(db: Session = DB):
    return usage.summary(db)


@router.post("/{provider}/disconnect")
def disconnect(provider: str, db: Session = DB):
    _check(provider)
    usage.set_disabled(db, provider, True)
    audit(db, "api.disconnected", "api", provider, actor="user")
    db.commit()
    return {"ok": True}


@router.post("/{provider}/reconnect")
def reconnect(provider: str, db: Session = DB):
    _check(provider)
    usage.set_disabled(db, provider, False)
    audit(db, "api.reconnected", "api", provider, actor="user")
    db.commit()
    return {"ok": True}


@router.put("/{provider}/limit")
def put_limit(provider: str, body: LimitBody, db: Session = DB):
    _check(provider)
    if body.unit not in usage.UNITS or body.period not in usage.PERIODS:
        raise HTTPException(422, detail={"code": "bad_limit", "message": "unit must be requests/tokens/credits and period day/month/once"})
    usage.set_limit(db, provider, unit=body.unit, value=body.value, period=body.period,
                    warn_pct=body.warn_pct, auto_stop=body.auto_stop)
    audit(db, "api.limit_changed", "api", provider, detail=body.model_dump(), actor="user")
    db.commit()
    return {"ok": True}