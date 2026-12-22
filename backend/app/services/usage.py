"""API usage metering, free-tier limits and the on/off switch for every external API we call.

- record(): count requests / tokens / credits per provider per day (failures never break the caller).
- Limits are editable per provider. At `warn_pct` (default 90%) the dashboard warns; at 100% the API is switched
  off automatically when `auto_stop` is on. You can also disconnect/reconnect any API by hand.
- "Disconnect" switches the API off inside this app; it does not delete your key from .env.
"""
from __future__ import annotations

import functools
import logging
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import SessionLocal
from ..models import ApiControl, ApiUsageDay

log = logging.getLogger(__name__)

UNITS = ("requests", "tokens", "credits")
PERIODS = ("day", "month", "once")

# label, kind, unit shown by default. `limit` = (unit, value, period). All limits are ESTIMATES taken from public
# free-tier pages at build time; free tiers change, so every limit is editable in the dashboard.
PROVIDERS: dict[str, dict] = {
    "serper":     {"label": "Serper",       "kind": "Search", "limit": ("requests", 2500, "once")},
    "tavily":     {"label": "Tavily",       "kind": "Search", "limit": ("credits", 1000, "month")},
    "exa":        {"label": "Exa",          "kind": "Search", "limit": ("requests", 2500, "month")},
    "groq":       {"label": "Groq",         "kind": "AI model", "limit": ("tokens", 200000, "day")},
    "gemini":     {"label": "Google Gemini", "kind": "AI model", "limit": ("requests", 250, "day")},
    "openrouter": {"label": "OpenRouter",   "kind": "AI model", "limit": ("requests", 50, "day")},
    "hunter":     {"label": "Hunter",       "kind": "Email check", "limit": ("requests", 25, "month")},
    "x":          {"label": "X (Twitter)",  "kind": "Social", "limit": None},
    "reddit":     {"label": "Reddit",       "kind": "Social", "limit": None},
}


class ProviderDisabled(Exception):
    """Raised when an API has been disconnected (by you or by auto-stop)."""


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _configured(name: str) -> bool:
    s = get_settings()
    return bool({"serper": s.serper_api_key, "tavily": s.tavily_api_key, "exa": s.exa_api_key,
                 "groq": s.groq_api_key, "gemini": s.gemini_api_key, "openrouter": s.openrouter_api_key,
                 "hunter": s.hunter_api_key, "x": s.x_bearer_token,
                 "reddit": s.reddit_client_id and s.reddit_client_secret}.get(name))


def get_control(db: Session, provider: str) -> ApiControl:
    c = db.get(ApiControl, provider)
    if c is None:
        d = PROVIDERS[provider]["limit"]
        c = ApiControl(provider=provider, limit_unit=d[0] if d else "requests", limit_value=d[1] if d else None,
                       period=d[2] if d else "month", warn_pct=90, auto_stop=True, limit_is_estimate=True)
        db.add(c)
        db.flush()
    return c


def _period_start(period: str, today: date) -> date | None:
    if period == "day":
        return today
    if period == "month":
        return today.replace(day=1)
    return None  # "once" = since the beginning


def _sum_expr(unit: str):
    if unit == "tokens":
        return func.coalesce(func.sum(ApiUsageDay.tokens_in + ApiUsageDay.tokens_out), 0)
    return func.coalesce(func.sum(ApiUsageDay.credits if unit == "credits" else ApiUsageDay.requests), 0)


def used_in_period(db: Session, provider: str, unit: str, period: str) -> int:
    q = select(_sum_expr(unit)).where(ApiUsageDay.provider == provider)
    start = _period_start(period, _today())
    if start:
        q = q.where(ApiUsageDay.day >= start)
    return int(db.scalar(q) or 0)


def record(provider: str, *, requests: int = 0, tokens_in: int = 0, tokens_out: int = 0, credits: int = 0,
           errors: int = 0, rate_limited: int = 0) -> None:
    """Add to today's counters, then auto-stop the API if it reached its limit. Never raises."""
    if provider not in PROVIDERS:
        return
    try:
        with SessionLocal() as db:
            row = db.scalar(select(ApiUsageDay).where(ApiUsageDay.provider == provider, ApiUsageDay.day == _today()))
            if row is None:
                row = ApiUsageDay(provider=provider, day=_today(), requests=0, tokens_in=0, tokens_out=0,
                                  credits=0, errors=0, rate_limited=0)
                db.add(row)
            row.requests += requests; row.tokens_in += tokens_in; row.tokens_out += tokens_out
            row.credits += credits; row.errors += errors; row.rate_limited += rate_limited
            db.flush()
            c = get_control(db, provider)
            if c.limit_value and c.auto_stop and not c.disabled:
                used = used_in_period(db, provider, c.limit_unit, c.period)
                if used >= c.limit_value:
                    c.disabled, c.disabled_at = True, datetime.now(timezone.utc)
                    c.disabled_reason = f"Auto-stopped: reached the limit of {c.limit_value:,} {c.limit_unit} ({_period_text(c.period)})"
                    log.warning("API %s auto-stopped at its limit", provider)
            db.commit()
    except Exception as exc:  # never break the real call, but do not hide the problem either
        log.warning("API usage could not be recorded for %s (%s: %s). Did you run the database migration (alembic upgrade head)?",
                    provider, type(exc).__name__, str(exc)[:150])


def is_blocked(provider: str) -> bool:
    try:
        with SessionLocal() as db:
            c = db.get(ApiControl, provider)
            return bool(c and c.disabled)
    except Exception:
        return False


def blocked_providers(db: Session) -> set[str]:
    return {c.provider for c in db.scalars(select(ApiControl).where(ApiControl.disabled.is_(True))).all()}


_RAISE = object()


def metered(provider: str, *, credits: int = 0, on_blocked=_RAISE):
    """Decorator: refuse to call a disconnected API, and count every call (success or failure)."""
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*a, **k):
            if not _configured(provider):  # no key: the wrapped function will skip itself; nothing to count
                return fn(*a, **k)
            if is_blocked(provider):
                if on_blocked is _RAISE:
                    raise ProviderDisabled(provider)
                return on_blocked
            try:
                out = fn(*a, **k)
            except Exception as exc:
                from .discovery.http import RateLimited
                record(provider, errors=1, rate_limited=1 if isinstance(exc, RateLimited) else 0)
                raise
            record(provider, requests=1, credits=credits)
            return out
        return wrapper
    return deco


def set_disabled(db: Session, provider: str, disabled: bool, reason: str | None = None) -> ApiControl:
    c = get_control(db, provider)
    c.disabled = disabled
    c.disabled_reason = (reason or ("Disconnected by you" if disabled else None))
    c.disabled_at = datetime.now(timezone.utc) if disabled else None
    return c


def set_limit(db: Session, provider: str, *, unit: str, value: int | None, period: str, warn_pct: int,
              auto_stop: bool) -> ApiControl:
    c = get_control(db, provider)
    c.limit_unit, c.limit_value, c.period, c.warn_pct, c.auto_stop = unit, value, period, warn_pct, auto_stop
    c.limit_is_estimate = False  # the user has set it on purpose
    # raising the limit above current usage re-enables an API that was auto-stopped
    if c.disabled and c.disabled_reason and c.disabled_reason.startswith("Auto-stopped") and value:
        if used_in_period(db, provider, unit, period) < value:
            c.disabled, c.disabled_reason, c.disabled_at = False, None, None
    return c


def _period_text(period: str) -> str:
    return {"day": "per day, UTC", "month": "per month", "once": "one-time credits"}[period]


def _resets(period: str) -> str | None:
    t = _today()
    if period == "day":
        return (t + timedelta(days=1)).isoformat()
    if period == "month":
        return (t.replace(day=28) + timedelta(days=4)).replace(day=1).isoformat()
    return None


def summary(db: Session, days: int = 14) -> dict:
    today = _today()
    since = today - timedelta(days=days - 1)
    rows = db.scalars(select(ApiUsageDay).where(ApiUsageDay.day >= since)).all()
    by: dict[str, dict[date, ApiUsageDay]] = {}
    for r in rows:
        by.setdefault(r.provider, {})[r.day] = r
    month_start = today.replace(day=1)
    out, alerts = [], []
    totals = {"requests_month": 0, "tokens_month": 0, "credits_month": 0}
    for name, meta in PROVIDERS.items():
        c = get_control(db, name)
        used = used_in_period(db, name, c.limit_unit, c.period) if c.limit_value else None
        pct = round(100 * used / c.limit_value, 1) if c.limit_value and used is not None else None
        configured = _configured(name)
        if c.disabled:
            state = "disconnected"
        elif not configured:
            state = "not_configured"
        elif pct is not None and pct >= 100:
            state = "limit_reached"
        elif pct is not None and pct >= c.warn_pct:
            state = "warning"
        else:
            state = "active"
        series = []
        for i in range(days):
            d = since + timedelta(days=i)
            r = by.get(name, {}).get(d)
            series.append({"day": d.isoformat(), "requests": r.requests if r else 0,
                           "tokens": (r.tokens_in + r.tokens_out) if r else 0, "credits": r.credits if r else 0})
        today_row = by.get(name, {}).get(today)
        month = [r for d, r in by.get(name, {}).items() if d >= month_start]
        # "this month" must not be limited to the 14-day window
        m_req = int(db.scalar(select(func.coalesce(func.sum(ApiUsageDay.requests), 0)).where(ApiUsageDay.provider == name, ApiUsageDay.day >= month_start)) or 0)
        m_tok = int(db.scalar(select(func.coalesce(func.sum(ApiUsageDay.tokens_in + ApiUsageDay.tokens_out), 0)).where(ApiUsageDay.provider == name, ApiUsageDay.day >= month_start)) or 0)
        m_cred = int(db.scalar(select(func.coalesce(func.sum(ApiUsageDay.credits), 0)).where(ApiUsageDay.provider == name, ApiUsageDay.day >= month_start)) or 0)
        m_err = int(db.scalar(select(func.coalesce(func.sum(ApiUsageDay.errors), 0)).where(ApiUsageDay.provider == name, ApiUsageDay.day >= month_start)) or 0)
        m_rl = int(db.scalar(select(func.coalesce(func.sum(ApiUsageDay.rate_limited), 0)).where(ApiUsageDay.provider == name, ApiUsageDay.day >= month_start)) or 0)
        del month
        totals["requests_month"] += m_req; totals["tokens_month"] += m_tok; totals["credits_month"] += m_cred
        item = {
            "name": name, "label": meta["label"], "kind": meta["kind"], "configured": configured, "state": state,
            "limit": {"value": c.limit_value, "unit": c.limit_unit, "period": c.period, "period_text": _period_text(c.period),
                      "warn_pct": c.warn_pct, "auto_stop": c.auto_stop, "is_estimate": c.limit_is_estimate,
                      "resets_on": _resets(c.period)},
            "used": used, "percent": pct, "remaining": (max(c.limit_value - used, 0) if c.limit_value and used is not None else None),
            "today": {"requests": today_row.requests if today_row else 0,
                      "tokens_in": today_row.tokens_in if today_row else 0, "tokens_out": today_row.tokens_out if today_row else 0,
                      "credits": today_row.credits if today_row else 0, "errors": today_row.errors if today_row else 0},
            "month": {"requests": m_req, "tokens": m_tok, "credits": m_cred, "errors": m_err, "rate_limited": m_rl},
            "series": series, "disconnected_reason": c.disabled_reason if c.disabled else None,
        }
        out.append(item)
        if state in ("warning", "limit_reached"):
            alerts.append({"provider": name, "label": meta["label"], "state": state, "percent": pct,
                           "message": (f"{meta['label']} has used {pct:g}% of its free limit "
                                      f"({used:,} of {c.limit_value:,} {c.limit_unit}, {_period_text(c.period)}).")})
    db.commit()
    return {"providers": out, "alerts": alerts, "totals": totals, "generated_at": datetime.now(timezone.utc).isoformat()}