"""Analytics computed only from real rows. Empty data yields empty/zero results, never simulated values."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import (
    Application, ApplicationEmail, Contact, DiscoveryQuery, EmailReply, JobPost, JobResumeMatch, ResumeFile,
)
from .common import get_setting
from .sending import start_of_today_utc, _tz


def _aware(d: datetime | None) -> datetime | None:
    return d if d is None or d.tzinfo else d.replace(tzinfo=timezone.utc)


def dashboard_kpis(db: Session, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    today = start_of_today_utc(now)
    week = now - timedelta(days=7)
    threshold = float(get_setting(db, "match_threshold"))
    return {
        "jobs_discovered_today": db.scalar(select(func.count(JobPost.id)).where(JobPost.discovered_at >= today)) or 0,
        "relevant_opportunities": db.scalar(select(func.count(JobPost.id)).where(JobPost.is_relevant.is_(True))) or 0,
        "email_applications_sent": db.scalar(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
            ApplicationEmail.status == "SENT")) or 0,
        "external_pending": db.scalar(select(func.count(Application.id)).where(
            Application.method == "LINK", Application.status.in_(("NEW", "MATCHED", "SAVED", "REVIEW_REQUIRED")))) or 0,
        "applications_this_week": (db.scalar(select(func.count(Application.id)).where(
            (Application.sent_at >= week) | (Application.applied_at >= week))) or 0),
        "matches_above_threshold": db.scalar(select(func.count(JobResumeMatch.id)).where(
            JobResumeMatch.is_selected.is_(True), JobResumeMatch.score >= threshold)) or 0,
        "needs_review": db.scalar(select(func.count(Application.id)).where(
            Application.status.in_(("REVIEW_REQUIRED", "VERIFICATION_FAILED", "SEND_FAILED")))) or 0,
        "replies": db.scalar(select(func.count(EmailReply.id))) or 0,
        "sent_today": db.scalar(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
            ApplicationEmail.status == "SENT", ApplicationEmail.sent_at >= today)) or 0,
    }


def _range(start: datetime | None, end: datetime | None):
    return start, end


def analytics(db: Session, start: datetime | None = None, end: datetime | None = None) -> dict:
    jq = select(JobPost)
    if start:
        jq = jq.where(JobPost.discovered_at >= start)
    if end:
        jq = jq.where(JobPost.discovered_at <= end)
    jobs = db.scalars(jq).all()
    relevant = [j for j in jobs if j.is_relevant]
    job_ids = {j.id for j in relevant}

    def bucket(exp):
        if exp.fresher_eligible is True and (exp.experience_min_years in (None, 0.0)):
            return "Fresher / 0 yrs"
        if exp.experience_min_years is None:
            return "Unknown"
        return f"{exp.experience_min_years:g}+ yrs"

    apps = [a for a in db.scalars(select(Application)).all() if a.job_id in job_ids]
    emails = db.scalars(select(ApplicationEmail)).all()
    sent_emails = [e for e in emails if e.status == "SENT" and e.application_id in {a.id for a in apps}]
    per_day: Counter = Counter()
    for e in sent_emails:
        if e.sent_at:
            per_day[_aware(e.sent_at).astimezone(_tz()).date().isoformat()] += 1

    # discovery source performance
    src = defaultdict(lambda: {"discovered": 0, "relevant": 0})
    for j in jobs:
        src[j.source_name]["discovered"] += 1
        src[j.source_name]["relevant"] += int(j.is_relevant)
    q_err = db.execute(select(DiscoveryQuery.provider, func.count(DiscoveryQuery.id), func.sum(DiscoveryQuery.result_count),
                              func.sum(case((DiscoveryQuery.error.is_not(None), 1), else_=0))).group_by(DiscoveryQuery.provider)).all()
    provider_perf = [{"provider": p, "queries": n, "results": int(r or 0), "errors": int(e or 0)} for p, n, r, e in q_err]

    # resume performance: replies per resume used for SENT applications
    replies = {r.application_email_id for r in db.scalars(select(EmailReply)).all() if r.application_email_id}
    resume_perf: dict[int, dict] = {}
    for e in sent_emails:
        app = next((a for a in apps if a.id == e.application_id), None)
        if not app or not app.resume_id:
            continue
        row = resume_perf.setdefault(app.resume_id, {"sent": 0, "replies": 0})
        row["sent"] += 1
        row["replies"] += int(e.id in replies)
    names = {r.id: r.filename for r in db.scalars(select(ResumeFile)).all()}
    resume_rows = [{"resume": names.get(k, str(k)), **v} for k, v in resume_perf.items()]

    scores = [m.score for m in db.scalars(select(JobResumeMatch).where(JobResumeMatch.is_selected.is_(True))).all()
              if m.job_id in job_ids]
    dist = Counter(f"{int(s // 20) * 20}-{int(s // 20) * 20 + 19}" if s < 100 else "100" for s in scores)

    contacts = db.scalars(select(Contact)).all()
    verified = sum(1 for c in contacts if c.verification_status == "VERIFIED")
    invalid = sum(1 for c in contacts if c.verification_status in ("INVALID", "UNSUPPORTED_DOMAIN"))
    email_apps = [a for a in apps if a.method == "EMAIL"]
    with_contact = sum(1 for a in email_apps if any(e.application_id == a.id for e in emails))
    reply_rate = (len({e.application_id for e in sent_emails if e.id in replies}) / len({e.application_id for e in sent_emails})
                  if sent_emails else None)

    return {
        "total_posts_discovered": len(jobs),
        "relevant_opportunities": len(relevant),
        "jobs_by_city": dict(Counter(j.city or "Unknown" for j in relevant)),
        "jobs_by_role": dict(Counter(j.job_category or "Uncategorised" for j in relevant)),
        "jobs_by_experience": dict(Counter(bucket(j) for j in relevant)),
        "applications_sent": len({e.application_id for e in sent_emails}),
        "link_applications_pending": sum(1 for a in apps if a.method == "LINK" and a.status in ("NEW", "MATCHED", "SAVED", "REVIEW_REQUIRED")),
        "link_applications_applied": sum(1 for a in apps if a.method == "LINK" and a.status == "APPLIED"),
        "resume_performance": resume_rows,
        "match_distribution": dict(dist),
        "contact_discovery_success": {"email_applications": len(email_apps), "with_recipient": with_contact,
                                      "rate": (with_contact / len(email_apps)) if email_apps else None},
        "invalid_email_rate": (invalid / len(contacts)) if contacts else None,
        "verified_contacts": verified,
        "reply_rate": reply_rate,
        "applications_by_day": dict(sorted(per_day.items())),
        "discovery_source_performance": [{"source": k, **v} for k, v in src.items()],
        "provider_performance": provider_perf,
    }
