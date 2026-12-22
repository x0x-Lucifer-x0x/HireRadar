"""Configurable retention: purge old, non-applied, non-relevant discovery records. Audit logs and sent
applications are never auto-deleted."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import Application, DiscoveryQuery, JobPost, QueryCacheEntry
from .common import audit, get_setting


def apply_retention(db: Session, now: datetime | None = None) -> dict:
    days = int(get_setting(db, "retention_days"))
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    keep = select(Application.job_id)
    old = db.scalars(select(JobPost).where(JobPost.discovered_at < cutoff, JobPost.is_relevant.is_(False),
                                           JobPost.id.not_in(keep))).all()
    n = len(old)
    for j in old:
        db.delete(j)
    q = db.execute(delete(DiscoveryQuery).where(DiscoveryQuery.created_at < cutoff)).rowcount
    db.execute(delete(QueryCacheEntry).where(QueryCacheEntry.expires_at < datetime.now(timezone.utc)))
    audit(db, "retention.applied", detail={"jobs_deleted": n, "queries_deleted": q, "older_than_days": days})
    db.commit()
    return {"jobs_deleted": n, "queries_deleted": q}
