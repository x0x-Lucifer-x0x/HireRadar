"""Single source of truth for application tabs and counts.

The list endpoint, the sidebar badges, the tab labels and the dashboard all use these
definitions, so the numbers cannot disagree.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Application, JobPost
from .sending import start_of_today_utc

# Finished with: sent, applied, answered, closed or dismissed. These live on the "Applied" tab.
APPLIED_STATUSES = ("SENT", "APPLIED", "REPLIED", "CLOSED", "NOT_INTERESTED")
# Needs a person to look at it. These stay on the "Active" tab.
ATTENTION_STATUSES = ("REVIEW_REQUIRED", "VERIFICATION_FAILED", "SEND_FAILED")


def application_counts(db: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = start_of_today_utc(now)

    out = {m: {"active": 0, "applied": 0, "needs_review": 0, "found_today": 0} for m in ("EMAIL", "LINK")}
    rows = db.execute(select(Application.method, Application.status, func.count())
                      .group_by(Application.method, Application.status)).all()
    for method, status, n in rows:
        bucket = out.get(method)
        if bucket is None:  # UNKNOWN method: not shown on either page
            continue
        if status in APPLIED_STATUSES:
            bucket["applied"] += n
        else:
            bucket["active"] += n
            if status in ATTENTION_STATUSES:
                bucket["needs_review"] += n

    for method, n in db.execute(select(Application.method, func.count())
                                .join(JobPost, JobPost.id == Application.job_id)
                                .where(JobPost.discovered_at >= today, Application.status.notin_(APPLIED_STATUSES))
                                .group_by(Application.method)).all():
        if method in out:
            out[method]["found_today"] = n

    return {
        "email": out["EMAIL"], "link": out["LINK"],
        "active": out["EMAIL"]["active"] + out["LINK"]["active"],
        "applied": out["EMAIL"]["applied"] + out["LINK"]["applied"],
        "needs_review": out["EMAIL"]["needs_review"] + out["LINK"]["needs_review"],
        "found_today": out["EMAIL"]["found_today"] + out["LINK"]["found_today"],
    }
