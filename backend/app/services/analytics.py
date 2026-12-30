"""Analytics computed only from real rows. Empty data yields empty/zero results, never simulated values."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import (
    Application, ApplicationEmail, Contact, DiscoveryQuery, EmailReply, JobPost, JobResumeMatch, ResumeFile,
    SchedulerRun,
)
from .common import get_setting
from .app_counts import application_counts
from .sending import start_of_today_utc, _tz


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


PERIODS = ("day", "week", "month", "year", "all")


def period_start(period: str, now: datetime | None = None) -> datetime | None:
    """day = since local midnight; week/month/year = rolling 7/30/365 days; all = no lower bound."""
    now = now or datetime.now(timezone.utc)
    return {"day": start_of_today_utc(now), "week": now - timedelta(days=7), "month": now - timedelta(days=30),
            "year": now - timedelta(days=365)}.get(period)


def _between(col, start, end):
    return [c for c in (col >= start if start else None, col <= end if end else None) if c is not None]


def period_metrics(db: Session, start: datetime | None = None, end: datetime | None = None) -> dict:
    """The activity numbers shown on the dashboard (today) and on Analytics (any period). One definition for both."""
    def one(stmt):
        return db.scalar(stmt) or 0

    job_r = _between(JobPost.discovered_at, start, end)
    return {
        "scans_run": one(select(func.count(SchedulerRun.id)).where(SchedulerRun.kind == "discovery",
                                                                   *_between(SchedulerRun.started_at, start, end))),
        "posts_found": one(select(func.count(JobPost.id)).where(*job_r)),
        "relevant": one(select(func.count(JobPost.id)).where(JobPost.is_relevant.is_(True), *job_r)),
        "new_jobs": one(select(func.count(Application.id)).join(JobPost, JobPost.id == Application.job_id).where(*job_r)),
        "drafts_prepared": one(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
            *_between(ApplicationEmail.created_at, start, end))),
        "emails_sent": one(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
            ApplicationEmail.status == "SENT", *_between(ApplicationEmail.sent_at, start, end))),
        "links_applied": one(select(func.count(Application.id)).where(
            Application.method == "LINK", Application.status == "APPLIED",
            *_between(func.coalesce(Application.applied_at, Application.updated_at), start, end))),
    }


def dashboard_kpis(db: Session, now: datetime | None = None) -> dict:
    """Dashboard = today only (+ what is waiting on you right now). Totals live on Analytics."""
    now = now or datetime.now(timezone.utc)
    counts = application_counts(db, now)
    today = period_metrics(db, start_of_today_utc(now))
    return {
        **{f"today_{k}": v for k, v in today.items()},
        "needs_review": counts["needs_review"],
        "external_pending": counts["link"]["active"],
        "email_active": counts["email"]["active"],
        "found_today": counts["found_today"],
        # kept for older clients
        "jobs_discovered_today": today["posts_found"],
        "relevant_opportunities": db.scalar(select(func.count(JobPost.id)).where(JobPost.is_relevant.is_(True))) or 0,
        "email_applications_sent": db.scalar(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
            ApplicationEmail.status == "SENT")) or 0,
        "sent_today": today["emails_sent"],
        "replies": db.scalar(select(func.count(EmailReply.id))) or 0,
    }


def _experience_bucket(fresher: bool | None, min_years: float | None) -> str:
    if fresher is True and min_years in (None, 0.0):
        return "Fresher / 0 yrs"
    if min_years is None:
        return "Unknown"
    return f"{min_years:g}+ yrs"


def analytics(db: Session, start: datetime | None = None, end: datetime | None = None, period: str | None = None) -> dict:
    """Everything is filtered to the range by the date of the event itself (job found, email sent, contact added...).
    All aggregation happens in SQL so this stays fast as data grows."""
    if period and period in PERIODS and start is None:
        start = period_start(period)
    job_r = _between(JobPost.discovered_at, start, end)
    sent_r = [ApplicationEmail.status == "SENT", *_between(ApplicationEmail.sent_at, start, end)]
    rel = JobPost.is_relevant.is_(True)

    def rows(stmt):
        return db.execute(stmt).all()

    total = db.scalar(select(func.count(JobPost.id)).where(*job_r)) or 0
    relevant = db.scalar(select(func.count(JobPost.id)).where(rel, *job_r)) or 0

    jobs_by_city = {k: n for k, n in rows(select(func.coalesce(JobPost.city, "Unknown"), func.count()).where(rel, *job_r)
                                          .group_by(JobPost.city))}
    jobs_by_role = {k: n for k, n in rows(select(func.coalesce(JobPost.job_category, "Uncategorised"), func.count()).where(rel, *job_r)
                                          .group_by(JobPost.job_category))}
    by_exp: Counter = Counter()
    for fresher, yrs, n in rows(select(JobPost.fresher_eligible, JobPost.experience_min_years, func.count())
                                .where(rel, *job_r).group_by(JobPost.fresher_eligible, JobPost.experience_min_years)):
        by_exp[_experience_bucket(fresher, yrs)] += n

    sent_times = db.execute(select(ApplicationEmail.application_id, ApplicationEmail.sent_at).where(*sent_r)).all()
    sent_apps = {a for a, _ in sent_times}
    per_day: Counter = Counter()
    for _, t in sent_times:
        if t:
            per_day[_aware(t).astimezone(_tz()).date().isoformat()] += 1

    sources = [{"source": k, "discovered": n, "relevant": int(r or 0)} for k, n, r in rows(
        select(JobPost.source_name, func.count(), func.sum(case((rel, 1), else_=0))).where(*job_r).group_by(JobPost.source_name))]
    providers = [{"provider": p, "queries": n, "results": int(r or 0), "errors": int(e or 0)} for p, n, r, e in rows(
        select(DiscoveryQuery.provider, func.count(DiscoveryQuery.id), func.sum(DiscoveryQuery.result_count),
               func.sum(case((DiscoveryQuery.error.is_not(None), 1), else_=0)))
        .where(*_between(DiscoveryQuery.created_at, start, end)).group_by(DiscoveryQuery.provider))]

    resume_rows = [{"resume": name, "sent": int(sent), "replies": int(rep)} for name, sent, rep in rows(
        select(ResumeFile.filename, func.count(func.distinct(ApplicationEmail.id)),
               func.count(func.distinct(EmailReply.application_email_id)))
        .select_from(ApplicationEmail)
        .join(Application, Application.id == ApplicationEmail.application_id)
        .join(ResumeFile, ResumeFile.id == Application.resume_id)
        .outerjoin(EmailReply, EmailReply.application_email_id == ApplicationEmail.id)
        .where(*sent_r).group_by(ResumeFile.filename))]

    # match score buckets 0-19, 20-39, ... 100
    dist: dict[str, int] = {}
    sc = JobResumeMatch.score
    bucket = case((sc >= 100, 5), (sc >= 80, 4), (sc >= 60, 3), (sc >= 40, 2), (sc >= 20, 1), else_=0)  # portable (no floor/cast quirks)
    for b, n in rows(select(bucket, func.count()).join(JobPost, JobPost.id == JobResumeMatch.job_id)
                     .where(JobResumeMatch.is_selected.is_(True), rel, *job_r).group_by(bucket)):
        dist["100" if b >= 5 else f"{b * 20}-{b * 20 + 19}"] = n

    c_r = _between(Contact.created_at, start, end)
    contacts_total = db.scalar(select(func.count(Contact.id)).where(*c_r)) or 0
    verified = db.scalar(select(func.count(Contact.id)).where(Contact.verification_status == "VERIFIED", *c_r)) or 0
    invalid = db.scalar(select(func.count(Contact.id)).where(
        Contact.verification_status.in_(("INVALID", "UNSUPPORTED_DOMAIN")), *c_r)) or 0

    email_apps = db.scalar(select(func.count(Application.id)).join(JobPost, JobPost.id == Application.job_id)
                           .where(Application.method == "EMAIL", rel, *job_r)) or 0
    with_recipient = db.scalar(select(func.count(func.distinct(Application.id))).join(JobPost, JobPost.id == Application.job_id)
                               .join(ApplicationEmail, ApplicationEmail.application_id == Application.id)
                               .where(Application.method == "EMAIL", rel, *job_r)) or 0
    replied_apps = db.scalar(select(func.count(func.distinct(ApplicationEmail.application_id)))
                             .join(EmailReply, EmailReply.application_email_id == ApplicationEmail.id).where(*sent_r)) or 0

    link_pending = db.scalar(select(func.count(Application.id)).join(JobPost, JobPost.id == Application.job_id).where(
        Application.method == "LINK", Application.status.in_(("NEW", "MATCHED", "SAVED", "REVIEW_REQUIRED")), rel, *job_r)) or 0
    link_applied = period_metrics(db, start, end)["links_applied"]

    return {
        "period": period or ("custom" if (start or end) else "all"),
        "activity": period_metrics(db, start, end),
        "total_posts_discovered": total,
        "relevant_opportunities": relevant,
        "jobs_by_city": jobs_by_city,
        "jobs_by_role": jobs_by_role,
        "jobs_by_experience": dict(by_exp),
        "applications_sent": len(sent_apps),
        "link_applications_pending": link_pending,
        "link_applications_applied": link_applied,
        "resume_performance": resume_rows,
        "match_distribution": dist,
        "contact_discovery_success": {"email_applications": email_apps, "with_recipient": with_recipient,
                                      "rate": (with_recipient / email_apps) if email_apps else None},
        "invalid_email_rate": (invalid / contacts_total) if contacts_total else None,
        "verified_contacts": verified,
        "reply_rate": (replied_apps / len(sent_apps)) if sent_apps else None,
        "applications_by_day": dict(sorted(per_day.items())),
        "discovery_source_performance": sources,
        "provider_performance": providers,
    }
