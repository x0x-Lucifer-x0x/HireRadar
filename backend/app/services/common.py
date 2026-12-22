"""Shared helpers: audit logging and runtime (DB-backed) settings."""
from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import AuditLog, SystemSetting


def audit(db: Session, action: str, entity: str | None = None, entity_id: Any = None,
          detail: dict | None = None, actor: str = "system") -> None:
    db.add(AuditLog(actor=actor, action=action, entity=entity,
                    entity_id=None if entity_id is None else str(entity_id), detail=detail))


def default_runtime_settings() -> dict[str, Any]:
    s = get_settings()
    return {
        "auto_send_enabled": s.auto_send_enabled,
        "daily_send_limit": s.daily_send_limit,
        "max_contacts_per_job": s.max_contacts_per_job,
        "company_cooldown_days": s.company_cooldown_days,
        "match_threshold": 60,
        "max_experience_years": 3.0,
        "min_email_verification": "VERIFIED",
        "scheduler_paused": False,
        "weekday_schedule": ["08:30", "10:45", "13:30", "16:30", "19:30"],
        "weekend_schedule": ["10:00", "17:00"],
        "extra_keywords": [],
        "extra_categories": {},
        "enable_nontechnical_roles": False,
        "enabled_cities": ["Pune", "Hyderabad", "Noida", "Bengaluru", "Gurugram",
                           "Delhi NCR", "Ahmedabad", "Mumbai"],
        "reply_tracking_enabled": False,
        "reply_auto_respond": False,
        "retention_days": 365,
        "adaptive_scheduling_enabled": True,
        "send_halted": False,          # circuit breaker: set automatically on auth/unexpected/limit errors
        "send_halt_reason": None,
        "provider_required_for_verified": False,
    }


def get_setting(db: Session, key: str) -> Any:
    row = db.get(SystemSetting, key)
    if row is not None:
        return row.value
    return default_runtime_settings()[key]


def get_all_settings(db: Session) -> dict[str, Any]:
    out = default_runtime_settings()
    for row in db.query(SystemSetting).all():
        if row.key in out:
            out[row.key] = row.value
    return out


def set_setting(db: Session, key: str, value: Any, actor: str = "user") -> None:
    if key not in default_runtime_settings():
        raise KeyError(f"Unknown setting: {key}")
    row = db.get(SystemSetting, key)
    old = row.value if row else default_runtime_settings()[key]
    if row:
        row.value = value
    else:
        db.add(SystemSetting(key=key, value=value))
    audit(db, "setting.changed", "setting", key, {"old": old, "new": value}, actor=actor)
