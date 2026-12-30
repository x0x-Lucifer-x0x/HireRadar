from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session




from ..config import get_settings
from ..db import SessionLocal
from ..models import (
    Application, ApplicationEmail, ApplicationEvent, ApplicationStatus, Company, Contact, DiscoveryQuery, EmailReply, JobPost,
    JobResumeMatch, JobSource, ResumeFile, SchedulerRun, SourceProvider, SuppressionEntry,
)
from ..security import (
    SecurityConfigError, encryption_configured, issue_token, is_within, verify_password,
)
from ..services import analytics as analytics_svc
from ..services import candidate, gmail, scheduling
from ..services.application_flow import prepare_email_application
from ..services.app_counts import APPLIED_STATUSES, application_counts
from ..services.common import audit, get_all_settings, set_setting
from ..services.contacts import is_suppressed
from ..services.discovery.pipeline import import_manual
from ..services.discovery.providers import provider_status
from ..services.email_validation import verify_email
from ..services.llm import router_status
from ..services.matching import match_job
from ..services.resume_engine import archive_processed_copy, process_resume, save_upload, scan_resume_directory
from ..services.sending import approve_anyway, record_verification, send_email
from ..services.verification_messages import explain_send_reason
from ..services.verifier import verify_application_email
from .deps import Auth, DB, page_params
from .serializers import application_dict, email_dict, iso, job_dict, resume_dict

log = logging.getLogger(__name__)
public = APIRouter(prefix="/api/v1")
router = APIRouter(prefix="/api/v1", dependencies=[Auth])


def not_found(what: str):
    return HTTPException(404, detail={"code": "not_found", "message": f"{what} not found"})


def paged(items: list, total: int, page: int, size: int) -> dict:
    return {"items": items, "total": total, "page": page, "page_size": size,
            "pages": max(1, -(-total // size))}


# ------------------------------------------------------------------ auth + health
class LoginBody(BaseModel):
    password: str = Field(min_length=1, max_length=200)


@public.post("/auth/login")
def login(body: LoginBody):
    try:
        if not verify_password(body.password):
            raise HTTPException(401, detail={"code": "invalid_credentials", "message": "Incorrect password"})
        return {"token": issue_token()}
    except SecurityConfigError as exc:
        raise HTTPException(503, detail={"code": "not_configured", "message": str(exc)})


@public.get("/auth/status")
def auth_status():
    s = get_settings()
    return {"configured": bool(s.admin_password and s.secret_key),
            "missing": [k for k, v in (("ADMIN_PASSWORD", s.admin_password), ("SECRET_KEY", s.secret_key)) if not v]}


# ------------------------------------------------------------------ dashboard / analytics
@router.get("/dashboard")
def dashboard(db: Session = DB):
    kpis = analytics_svc.dashboard_kpis(db)
    review = db.scalars(select(Application).where(Application.status.in_(
        ("REVIEW_REQUIRED", "VERIFICATION_FAILED", "SEND_FAILED"))).order_by(Application.updated_at.desc()).limit(8)).all()
    recent = db.scalars(select(Application).where(Application.status == "SENT").order_by(Application.sent_at.desc()).limit(8)).all()
    replies = db.scalars(select(EmailReply).order_by(EmailReply.id.desc()).limit(8)).all()
    s = get_all_settings(db)
    return {"kpis": kpis, "needs_attention": [application_dict(db, a) for a in review],
            "recent_sent": [application_dict(db, a) for a in recent],
            "recent_replies": [{"id": r.id, "from": r.from_address, "subject": r.subject, "classification": r.classification,
                                "snippet": r.snippet, "received_at": iso(r.received_at)} for r in replies],
            "system": {"auto_send_enabled": s["auto_send_enabled"], "send_halted": s["send_halted"],
                       "send_halt_reason": s["send_halt_reason"], "scheduler_paused": s["scheduler_paused"],
                       "gmail_connected": bool(gmail.get_user(db).gmail_auth_ok),
                       "indexed_resumes": db.scalar(select(func.count(ResumeFile.id)).where(ResumeFile.index_status == "INDEXED")) or 0}}


@router.get("/analytics")
def analytics(start: datetime | None = None, end: datetime | None = None,
              period: str = Query("all", pattern="^(day|week|month|year|all)$"), db: Session = DB):
    """period = day / week / month / year / all. Explicit start/end (custom range) wins over period."""
    return analytics_svc.analytics(db, start, end, None if (start or end) else period)



# ------------------------------------------------------------------ jobs
@router.get("/jobs")
def list_jobs(q: str | None = None, city: str | None = None, source: str | None = None,
              method: str | None = None, relevant: bool | None = None, page: int = 1, page_size: int = 25,
              db: Session = DB):
    page, size = page_params(page, page_size)
    stmt = select(JobPost)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(JobPost.company_name.ilike(like), JobPost.job_title.ilike(like), JobPost.raw_text.ilike(like)))
    for col, val in ((JobPost.city, city), (JobPost.source_name, source), (JobPost.application_method, method),
                     (JobPost.is_relevant, relevant)):
        if val is not None:
            stmt = stmt.where(col == val)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(JobPost.discovered_at.desc()).offset((page - 1) * size).limit(size)).all()
    return paged([job_dict(j) for j in rows], total, page, size)


@router.get("/jobs/{job_id}")
def get_job(job_id: int, db: Session = DB):
    j = db.get(JobPost, job_id)
    if not j:
        raise not_found("Job")
    app = db.scalar(select(Application).where(Application.job_id == job_id))
    return {**job_dict(j, detail=True), "application": application_dict(db, app) if app else None}


class ImportBody(BaseModel):
    url: str = Field(min_length=8, max_length=2000, pattern=r"^https?://")
    text: str | None = Field(default=None, max_length=20000)
    title: str = Field(default="", max_length=300)


@router.post("/jobs/import")
def import_post(body: ImportBody, db: Session = DB):
    out = import_manual(db, body.url, body.text, body.title)
    audit(db, "job.imported", "job", out.job_id, {"status": out.status}, actor="user")
    db.commit()
    return {"status": out.status, "job_id": out.job_id, "reason": out.reason}


# ------------------------------------------------------------------ discovery
def _run_discovery_bg(adapters: list[str] | None):
    from ..workers.tasks import run_manual_discovery
    run_manual_discovery(adapters)


@router.post("/discovery/run", status_code=202)
def run_discovery_now(background: BackgroundTasks, adapters: list[str] | None = None):
    from ..services.discovery.adapters import ADAPTERS
    bad = [a for a in (adapters or []) if a not in ADAPTERS]
    if bad:
        raise HTTPException(422, detail={"code": "invalid_adapter", "message": f"Unknown adapters: {bad}"})
    try:
        from ..workers.tasks import run_manual_discovery
        run_manual_discovery.delay(adapters)
        return {"accepted": True, "executed_in": "celery-worker"}
    except Exception:
        # Broker unreachable (e.g. local dev without Redis): run in-process rather than silently doing nothing.
        background.add_task(_run_discovery_bg, adapters)
        return {"accepted": True, "executed_in": "api-background",
                "note": "Redis/Celery unreachable; running inside the API process"}


@router.get("/discovery/history")
def discovery_history(page: int = 1, page_size: int = 20, db: Session = DB):
    page, size = page_params(page, page_size)
    total = db.scalar(select(func.count(SchedulerRun.id))) or 0
    runs = db.scalars(select(SchedulerRun).order_by(SchedulerRun.id.desc()).offset((page - 1) * size).limit(size)).all()
    items = []
    for r in runs:
        qs = db.scalars(select(DiscoveryQuery).where(DiscoveryQuery.run_id == r.id).limit(200)).all()
        items.append({"id": r.id, "key": r.run_key, "kind": r.kind, "trigger": r.trigger, "status": r.status,
                      "started_at": iso(r.started_at), "finished_at": iso(r.finished_at), "stats": r.stats, "error": r.error,
                      "queries": [{"provider": q.provider, "query": q.query_text, "results": q.result_count,
                                   "cached": q.cached, "error": q.error} for q in qs]})
    return paged(items, total, page, size)


# ------------------------------------------------------------------ resumes
class ResumePatch(BaseModel):
    enabled_for_automation: bool | None = None
    manual_tags: list[str] | None = Field(default=None, max_length=30)


@router.get("/resumes")
def list_resumes(db: Session = DB):
    return {"items": [resume_dict(r) for r in db.scalars(select(ResumeFile).order_by(ResumeFile.id)).all()]}


@router.post("/resumes/scan")
def scan_resumes(db: Session = DB):
    return scan_resume_directory(db)


@router.post("/resumes/upload", status_code=201)
async def upload_resume(file: UploadFile = File(...), db: Session = DB):
    content = await file.read(10 * 1024 * 1024 + 1)
    try:
        r = save_upload(db, file.filename or "resume", content)
    except ValueError as exc:
        raise HTTPException(422, detail={"code": "invalid_upload", "message": str(exc)})
    audit(db, "resume.uploaded", "resume", r.id, {"filename": r.filename}, actor="user")
    db.commit()
    return resume_dict(r)


@router.get("/resumes/compare")
def compare_resumes(ids: list[int] = Query(..., min_length=2, max_length=4), db: Session = DB):
    rows = [db.get(ResumeFile, i) for i in ids]
    if any(r is None for r in rows):
        raise not_found("Resume")
    sets = [{s.skill for s in r.skills} for r in rows]
    common = set.intersection(*sets)
    return {"resumes": [resume_dict(r) for r in rows], "common_skills": sorted(common),
            "unique_skills": {r.filename: sorted(s - set.union(*[x for x in sets if x is not s]) if len(sets) > 1 else s)
                              for r, s in zip(rows, sets)}}


@router.get("/resumes/{rid}")
def get_resume(rid: int, db: Session = DB):
    r = db.get(ResumeFile, rid)
    if not r:
        raise not_found("Resume")
    return resume_dict(r, detail=True)


@router.patch("/resumes/{rid}")
def patch_resume(rid: int, body: ResumePatch, db: Session = DB):
    r = db.get(ResumeFile, rid)
    if not r:
        raise not_found("Resume")
    if body.enabled_for_automation is not None:
        if body.enabled_for_automation and r.index_status != "INDEXED":
            raise HTTPException(409, detail={"code": "not_indexed", "message": "Only indexed resumes can be enabled"})
        r.enabled_for_automation = body.enabled_for_automation
    if body.manual_tags is not None:
        r.manual_tags = [t.strip()[:60] for t in body.manual_tags if t.strip()]
    audit(db, "resume.updated", "resume", rid, body.model_dump(exclude_none=True), actor="user")
    db.commit()
    return resume_dict(r)


@router.post("/resumes/{rid}/process")
def reprocess_resume(rid: int, db: Session = DB):
    r = db.get(ResumeFile, rid)
    if not r:
        raise not_found("Resume")
    base = get_settings().assets_path / "resumes"
    if not is_within(base, Path(r.path)):
        raise HTTPException(403, detail={"code": "forbidden_path", "message": "Resume path is outside the resumes directory"})
    process_resume(db, r)
    archive_processed_copy(r)
    db.commit()
    return resume_dict(r)


@router.get("/resumes/{rid}/matches")
def resume_matches(rid: int, db: Session = DB):
    if not db.get(ResumeFile, rid):
        raise not_found("Resume")
    rows = db.execute(select(JobResumeMatch, JobPost).join(JobPost, JobPost.id == JobResumeMatch.job_id)
                      .where(JobResumeMatch.resume_id == rid).order_by(JobResumeMatch.score.desc()).limit(100)).all()
    return {"items": [{"job": job_dict(j), "score": m.score, "selected": m.is_selected,
                       "matching_skills": m.matching_skills, "missing_skills": m.missing_skills,
                       "eligibility_status": m.eligibility_status} for m, j in rows]}


# ------------------------------------------------------------------ contacts
@router.get("/contacts")
def list_contacts(status: str | None = None, page: int = 1, page_size: int = 25, db: Session = DB):
    page, size = page_params(page, page_size)
    stmt = select(Contact)
    if status:
        stmt = stmt.where(Contact.verification_status == status)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = db.scalars(stmt.order_by(Contact.id.desc()).offset((page - 1) * size).limit(size)).all()
    return paged([{"id": c.id, "name": c.name, "designation": c.designation, "email": c.email, "company": c.company_name,
                   "email_type": c.email_type, "verification_status": c.verification_status,
                   "confidence_score": c.confidence_score, "discovery_source": c.discovery_source,
                   "source_urls": [s.source_url for s in c.sources], "suppressed": is_suppressed(db, c.email)} for c in rows],
                 total, page, size)


@router.post("/contacts/{cid}/verify")
def reverify_contact(cid: int, db: Session = DB):
    from ..models import ContactVerification
    c = db.get(Contact, cid)
    if not c:
        raise not_found("Contact")
    company = db.get(Company, c.company_id) if c.company_id else None
    ev = {"in_post": any(s.discovery_source == "post" for s in c.sources),
          "published_on_company_site": any(s.discovery_source == "company_site" for s in c.sources),
          "provider_source": any(s.discovery_source == "hunter" for s in c.sources),
          "source_url": c.sources[0].source_url if c.sources else None}
    chk = verify_email(c.email, company_name=c.company_name,
                       company_domain=company.domain if company and company.domain_verified else None,
                       evidence=ev, designation=c.designation,
                       require_provider=bool(get_all_settings(db).get("provider_required_for_verified")))
    c.verification_status, c.confidence_score = chk.status, chk.confidence
    db.add(ContactVerification(contact_id=c.id, status=chk.status, layers=chk.layers,
                               company_associated=chk.company_associated, provider=chk.provider))
    db.commit()
    return {"status": chk.status, "layers": chk.layers, "notes": chk.notes, "company_associated": chk.company_associated}


# ------------------------------------------------------------------ applications
@router.get("/applications/counts")
def application_counts_route(db: Session = DB):
    return application_counts(db)


@router.get("/applications")
def list_applications(method: str | None = None, status: str | None = None, q: str | None = None,
                      tab: str = Query("active", pattern="^(active|applied|all)$"),
                      history: bool = False, min_score: float | None = None, page: int = 1, page_size: int = 20,
                      db: Session = DB):
    """Newest-found first. `tab=active` is work still to do; `tab=applied` is everything finished with."""
    page, size = page_params(page, page_size)
    stmt = select(Application).join(JobPost, JobPost.id == Application.job_id)
    if method:
        stmt = stmt.where(Application.method == method)
    if status:
        stmt = stmt.where(Application.status.in_(status.split(",")))
    if history:
        tab = "applied"
        stmt = stmt.where(Application.status.in_(APPLIED_STATUSES + ("SEND_FAILED",)))
    elif tab == "active":
        stmt = stmt.where(Application.status.notin_(APPLIED_STATUSES))
    elif tab == "applied":
        stmt = stmt.where(Application.status.in_(APPLIED_STATUSES))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(JobPost.company_name.ilike(like), JobPost.job_title.ilike(like)))
    if min_score is not None:
        stmt = stmt.join(JobResumeMatch, JobResumeMatch.id == Application.match_id).where(JobResumeMatch.score >= min_score)
    total = db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    if tab == "applied":  # most recently finished first
        order = (func.coalesce(Application.sent_at, Application.applied_at, Application.updated_at).desc(), Application.id.desc())
    else:  # most recently FOUND by us first (not the post's own date)
        order = (JobPost.discovered_at.desc(), Application.id.desc())
    rows = db.scalars(stmt.order_by(*order).offset((page - 1) * size).limit(size)).all()
    return paged([application_dict(db, a) for a in rows], total, page, size)



@router.get("/review")
def review_queue(db: Session = DB):
    rows = db.scalars(select(Application).where(Application.status.in_(
        ("REVIEW_REQUIRED", "VERIFICATION_FAILED", "SEND_FAILED"))).order_by(Application.updated_at.desc()).limit(100)).all()
    dups = db.scalars(select(JobPost).where(JobPost.repost_of_id.is_not(None)).order_by(JobPost.id.desc()).limit(30)).all()
    return {"applications": [application_dict(db, a) for a in rows], "duplicate_conflicts": [job_dict(j) for j in dups],
            "low_confidence_jobs": [job_dict(j) for j in db.scalars(select(JobPost).where(
                JobPost.needs_manual_content.is_(True)).order_by(JobPost.id.desc()).limit(30)).all()]}


def _app(db: Session, aid: int) -> Application:
    a = db.get(Application, aid)
    if not a:
        raise not_found("Application")
    return a


@router.get("/applications/{aid}")
def get_application(aid: int, db: Session = DB):
    return application_dict(db, _app(db, aid), detail=True)


class AppPatch(BaseModel):
    status: str | None = Field(default=None, pattern=r"^(APPLIED|NOT_INTERESTED|SAVED|CLOSED|MATCHED|REVIEW_REQUIRED)$")
    notes: str | None = Field(default=None, max_length=4000)
    applied_at: datetime | None = None


@router.patch("/applications/{aid}")
def patch_application(aid: int, body: AppPatch, db: Session = DB):
    a = _app(db, aid)
    if body.status:
        if a.method == "EMAIL" and body.status in ("APPLIED", "SAVED"):
            raise HTTPException(409, detail={"code": "invalid_transition", "message": "Email applications are sent by the system"})
        if a.status in ("SENT", "SENDING") and body.status in ("MATCHED", "REVIEW_REQUIRED"):
            raise HTTPException(409, detail={"code": "invalid_transition", "message": "Already sent"})
        a.status = body.status
        if body.status == "APPLIED":
            a.applied_at = body.applied_at or datetime.now(timezone.utc)
    if body.notes is not None:
        a.notes = body.notes
    db.add(ApplicationEvent(application_id=a.id, event_type="user_update", detail=body.model_dump(mode="json", exclude_none=True)))
    audit(db, "application.updated", "application", a.id, body.model_dump(mode="json", exclude_none=True), actor="user")
    db.commit()
    return application_dict(db, a)


@router.post("/applications/{aid}/rematch")
def rematch(aid: int, db: Session = DB):
    a = _app(db, aid)
    selected, _ = match_job(db, a.job)
    a.resume_id, a.match_id = (selected.resume_id if selected else None), None
    if selected:
        a.match_id = db.scalar(select(JobResumeMatch.id).where(JobResumeMatch.job_id == a.job_id, JobResumeMatch.is_selected.is_(True)))
    db.commit()
    return application_dict(db, a, detail=True)


@router.post("/applications/{aid}/prepare")
def prepare(aid: int, db: Session = DB):
    a = _app(db, aid)
    if a.resume_id is None and a.status != "SENT":
        # Job was found before any resume existed (or before one was enabled): match it now.
        selected, _ = match_job(db, a.job)
        if selected:
            a.resume_id = selected.resume_id
            a.match_id = db.scalar(select(JobResumeMatch.id).where(JobResumeMatch.job_id == a.job_id,
                                                                    JobResumeMatch.is_selected.is_(True)))
            db.commit()
    return prepare_email_application(db, a)


@router.get("/applications/{aid}/preview-email")
def preview_email(aid: int, db: Session = DB):
    a = _app(db, aid)
    return {"emails": [email_dict(e) for e in a.emails]}


@router.post("/applications/{aid}/verify-email")
def verify_email_endpoint(aid: int, db: Session = DB):
    a = _app(db, aid)
    out = []
    for e in a.emails:
        if e.status in ("SENT", "SENDING"):
            continue
        rep = verify_application_email(db, e, min_recipient_status=get_all_settings(db)["min_email_verification"],
                                       match=db.get(JobResumeMatch, a.match_id) if a.match_id else None)
        record_verification(db, e, rep, application=a)
        out.append({"email_id": e.id, **rep.to_dict()})
    db.commit()
    return {"reports": out}

class ApproveBody(BaseModel):
    confirm: bool = False
    note: str | None = Field(None, max_length=500)


@router.post("/applications/{aid}/approve-anyway")
def approve_anyway_endpoint(aid: int, body: ApproveBody, db: Session = DB):
    """Accept the SOFT findings ("could not confirm") on this application's unsent emails.
    Manual mode only, requires explicit confirmation, never overrides anything hard, and is logged."""
    if not body.confirm:
        raise HTTPException(400, detail={"code": "confirm_required", "message": "Confirm that you have checked the listed items."})
    if get_all_settings(db)["auto_send_enabled"]:
        raise HTTPException(409, detail={"code": "auto_send_on", "message": "Approve anyway only works in manual mode. Turn auto-send off in Settings first."})
    a = _app(db, aid)
    results = []
    for e in list(a.emails):
        if e.status in ("SENT", "SENDING"):
            continue
        ok, info = approve_anyway(db, e, note=body.note)
        results.append({"email_id": e.id, "recipient": e.recipient_email, "approved": ok, **info})
    if not results:
        raise HTTPException(409, detail={"code": "nothing_to_approve", "message": "No unsent emails. Prepare the email first."})
    return {"results": results}


@router.post("/applications/{aid}/send")
def send_application(aid: int, db: Session = DB):
    """Manual send of verified emails. Goes through exactly the same policy as automatic sending."""
    a = _app(db, aid)
    results = []
    for e in list(a.emails):
        if e.status in ("SENT", "SENDING"):
            continue
        ok, reasons = send_email(db, e, automatic=False)
        results.append({"email_id": e.id, "recipient": e.recipient_email, "sent": ok, "reasons": reasons,
                        "messages": [explain_send_reason(r) for r in reasons]})
    if not results:
        raise HTTPException(409, detail={"code": "nothing_to_send", "message": "No unsent emails; run prepare first"})
    return {"results": results}


# ------------------------------------------------------------------ replies, suppression
@router.get("/replies")
def list_replies(db: Session = DB):
    rows = db.scalars(select(EmailReply).order_by(EmailReply.id.desc()).limit(100)).all()
    out = []
    for r in rows:
        e = db.get(ApplicationEmail, r.application_email_id) if r.application_email_id else None
        job = e and db.get(Application, e.application_id).job
        out.append({"id": r.id, "classification": r.classification, "from": r.from_address, "subject": r.subject,
                    "snippet": r.snippet, "received_at": iso(r.received_at),
                    "company": job.company_name if job else None, "job_title": job.job_title if job else None,
                    "application_id": e.application_id if e else None})
    return {"items": out}


class SuppressBody(BaseModel):
    kind: str = Field(pattern=r"^(email|domain)$")
    value: str = Field(min_length=3, max_length=320)
    reason: str | None = Field(default=None, max_length=300)


@router.get("/suppression")
def list_suppression(db: Session = DB):
    return {"items": [{"id": s.id, "kind": s.kind, "value": s.value, "reason": s.reason, "created_at": iso(s.created_at)}
                      for s in db.scalars(select(SuppressionEntry).order_by(SuppressionEntry.id.desc())).all()]}


@router.post("/suppression", status_code=201)
def add_suppression(body: SuppressBody, db: Session = DB):
    val = body.value.strip().lower()
    if db.scalar(select(SuppressionEntry.id).where(SuppressionEntry.kind == body.kind, SuppressionEntry.value == val)):
        raise HTTPException(409, detail={"code": "exists", "message": "Already suppressed"})
    db.add(SuppressionEntry(kind=body.kind, value=val, reason=body.reason))
    audit(db, "suppression.added", detail={"kind": body.kind, "value": val}, actor="user")
    db.commit()
    return {"ok": True}


@router.delete("/suppression/{sid}", status_code=204)
def remove_suppression(sid: int, db: Session = DB):
    s = db.get(SuppressionEntry, sid)
    if not s:
        raise not_found("Suppression entry")
    db.delete(s)
    audit(db, "suppression.removed", detail={"value": s.value}, actor="user")
    db.commit()
    return Response(status_code=204)


# ------------------------------------------------------------------ settings / providers / sources
@router.get("/settings")
def get_settings_endpoint(db: Session = DB):
    s = get_settings()
    cfg = get_all_settings(db)
    providers = provider_status() + [
        *[{"name": f"llm:{r['name']}", "configured": r["configured"], "state": r["state"], "model": r["model"],
           "missing": [] if r["configured"] else [{"groq": "GROQ_API_KEY", "gemini": "GEMINI_API_KEY",
                                                    "openrouter": "OPENROUTER_API_KEY"}[r["name"]]],
           "purpose": "LLM router (tried in order; deterministic fallbacks used when none are available)"}
          for r in router_status()],
        {"name": "x", "configured": bool(s.x_bearer_token), "missing": [] if s.x_bearer_token else ["X_BEARER_TOKEN"]},
        {"name": "reddit", "configured": bool(s.reddit_client_id and s.reddit_client_secret),
         "missing": [k for k, v in (("REDDIT_CLIENT_ID", s.reddit_client_id), ("REDDIT_CLIENT_SECRET", s.reddit_client_secret)) if not v]},
        {"name": "hunter", "configured": bool(s.hunter_api_key), "missing": [] if s.hunter_api_key else ["HUNTER_API_KEY"]},
        {"name": "gmail_oauth", "configured": gmail.oauth_configured(), "missing": gmail.missing_config()},
    ]
    usage = {p.name: {"requests_used": p.requests_used, "cost_estimate_usd": round(p.cost_estimate_usd, 4),
                      "monthly_quota": p.monthly_quota, "enabled": p.enabled} for p in db.scalars(select(SourceProvider)).all()}
    srcs = db.scalars(select(JobSource)).all()
    u = gmail.get_user(db)
    return {"settings": cfg, "providers": providers, "provider_usage": usage,
            "sources": [{"id": x.id, "adapter": x.adapter, "label": x.label, "url": x.url, "enabled": x.enabled} for x in srcs],
            "gmail": {"connected": bool(u.gmail_auth_ok), "address": u.gmail_address},
            "encryption_configured": encryption_configured(), "candidate_profile": candidate.load_profile(),
            "env_defaults": {"timezone": s.timezone}}


class SettingsBody(BaseModel):
    values: dict


EDITABLE = {"daily_send_limit": int, "max_contacts_per_job": int, "company_cooldown_days": int, "match_threshold": (int, float),
            "max_experience_years": (int, float), "min_email_verification": str, "weekday_schedule": list,
            "weekend_schedule": list, "extra_keywords": list, "extra_categories": dict, "enable_nontechnical_roles": bool,
            "enabled_cities": list, "reply_tracking_enabled": bool, "retention_days": int,
            "adaptive_scheduling_enabled": bool, "provider_required_for_verified": bool}
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@router.put("/settings")
def update_settings(body: SettingsBody, db: Session = DB):
    errors = {}
    for k, v in body.values.items():
        if k not in EDITABLE:
            errors[k] = "not editable here (auto-send is changed via the dedicated action)"
            continue
        t = EDITABLE[k]
        if not isinstance(v, t) or (isinstance(v, bool) and t is int):
            errors[k] = "wrong type"
        elif k in ("daily_send_limit", "max_contacts_per_job", "company_cooldown_days", "retention_days") and v < 0:
            errors[k] = "must be >= 0"
        elif k in ("weekday_schedule", "weekend_schedule") and not all(isinstance(x, str) and HHMM.match(x) for x in v):
            errors[k] = "times must be HH:MM"
        elif k == "min_email_verification" and v not in ("VERIFIED", "PROBABLY_VALID"):
            errors[k] = "VERIFIED or PROBABLY_VALID"
        elif k == "match_threshold" and not 0 <= v <= 100:
            errors[k] = "0-100"
    if errors:
        raise HTTPException(422, detail={"code": "invalid_settings", "message": "Invalid settings", "fields": errors})
    for k, v in body.values.items():
        set_setting(db, k, v, actor="user")
    db.commit()
    return {"settings": get_all_settings(db)}


class EnableAutoBody(BaseModel):
    enable: bool
    confirm: str = ""


@router.post("/settings/auto-send")
def auto_send(body: EnableAutoBody, db: Session = DB):
    """One-time deliberate action. Enabling requires Gmail connected, a resume indexed and a typed confirmation."""
    if body.enable:
        problems = []
        if body.confirm != "ENABLE AUTO SEND":
            problems.append('type the confirmation phrase "ENABLE AUTO SEND"')
        if not gmail.get_user(db).gmail_auth_ok:
            problems.append("connect Gmail first")
        if not db.scalar(select(func.count(ResumeFile.id)).where(ResumeFile.index_status == "INDEXED", ResumeFile.enabled_for_automation.is_(True))):
            problems.append("add at least one processed resume")
        if problems:
            raise HTTPException(409, detail={"code": "cannot_enable", "message": "; ".join(problems)})
        set_setting(db, "send_halted", False, actor="user")
        set_setting(db, "send_halt_reason", None, actor="user")
    set_setting(db, "auto_send_enabled", body.enable, actor="user")
    db.commit()
    return {"auto_send_enabled": body.enable}


@router.post("/settings/resume-sending")
def resume_sending(db: Session = DB):
    set_setting(db, "send_halted", False, actor="user")
    set_setting(db, "send_halt_reason", None, actor="user")
    db.commit()
    return {"send_halted": False}


class SourceBody(BaseModel):
    adapter: str = Field(pattern=r"^(rss|company_site)$")
    label: str = Field(min_length=1, max_length=200)
    url: str = Field(pattern=r"^https://", max_length=1000)


@router.post("/sources", status_code=201)
def add_source(body: SourceBody, db: Session = DB):
    if db.scalar(select(JobSource.id).where(JobSource.adapter == body.adapter, JobSource.url == body.url)):
        raise HTTPException(409, detail={"code": "exists", "message": "Source already added"})
    db.add(JobSource(adapter=body.adapter, label=body.label, url=body.url))
    db.commit()
    return {"ok": True}


@router.delete("/sources/{sid}", status_code=204)
def delete_source(sid: int, db: Session = DB):
    s = db.get(JobSource, sid)
    if not s:
        raise not_found("Source")
    db.delete(s)
    db.commit()
    return Response(status_code=204)


@router.put("/candidate-profile")
def put_profile(body: dict, db: Session = DB):
    return candidate.save_profile(body, db)


# ------------------------------------------------------------------ scheduler
@router.get("/scheduler")
def scheduler_status(db: Session = DB):
    s = get_all_settings(db)
    now = datetime.now(timezone.utc)
    today = scheduling.slots_for_day(now, s)
    runs = db.scalars(select(SchedulerRun).order_by(SchedulerRun.id.desc()).limit(15)).all()
    return {"paused": s["scheduler_paused"], "timezone": get_settings().timezone,
            "weekday_schedule": s["weekday_schedule"], "weekend_schedule": s["weekend_schedule"],
            "today_slots": [x.strftime("%H:%M") for x in today],
            "pending_catchup": [scheduling.slot_key(x) for x in scheduling.due_slots(db, now)],
            "adaptive": {**scheduling.analyze_posting_patterns(db), "enabled": s["adaptive_scheduling_enabled"]},
            "recent_runs": [{"key": r.run_key, "trigger": r.trigger, "status": r.status, "started_at": iso(r.started_at)} for r in runs]}


@router.post("/scheduler/pause")
def pause(db: Session = DB):
    set_setting(db, "scheduler_paused", True, actor="user"); db.commit()
    return {"paused": True}


@router.post("/scheduler/resume")
def resume(db: Session = DB):
    set_setting(db, "scheduler_paused", False, actor="user"); db.commit()
    return {"paused": False}


@router.post("/scheduler/recalibrate")
def recalibrate(db: Session = DB):
    return scheduling.recalibrate(db)


# ------------------------------------------------------------------ gmail
@router.get("/gmail/status")
def gmail_status(db: Session = DB):
    u = gmail.get_user(db)
    return {"configured": gmail.oauth_configured(), "missing": gmail.missing_config(), "connected": bool(u.gmail_auth_ok),
            "address": u.gmail_address}


@router.get("/gmail/connect")
def gmail_connect(db: Session = DB):
    try:
        url, state, verifier = gmail.authorization_url()
    except gmail.GmailAuthError as exc:
        raise HTTPException(503, detail={"code": "not_configured", "message": str(exc)})
    from ..models import SystemSetting
    row = db.get(SystemSetting, "_gmail_oauth_state")
    payload = {"state": state, "verifier": verifier, "at": datetime.now(timezone.utc).isoformat()}
    if row:
        row.value = payload
    else:
        db.add(SystemSetting(key="_gmail_oauth_state", value=payload))
    db.commit()
    return {"url": url}


@public.get("/gmail/callback")
def gmail_callback(code: str, state: str, db: Session = DB):
    from ..models import SystemSetting
    row = db.get(SystemSetting, "_gmail_oauth_state")
    ok = bool(row and row.value and row.value.get("state") == state)
    if ok:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(row.value["at"])
        ok = age.total_seconds() < 600
    if not ok:
        raise HTTPException(400, detail={"code": "bad_state", "message": "OAuth state mismatch or expired"})
    db.delete(row)
    try:
        email = gmail.handle_callback(db, code, state, row.value.get("verifier"))
    except Exception as exc:
        db.rollback()
        reason = str(exc)[:200]  # Google's error text, e.g. invalid_grant or redirect_uri_mismatch
        log.warning("gmail oauth failed: %s: %s", type(exc).__name__, reason)
        raise HTTPException(400, detail={"code": "oauth_failed", "message": "Google rejected the authorization", "reason": reason})
    audit(db, "gmail.connected", detail={"address": email}, actor="user")
    db.commit()
    from fastapi.responses import RedirectResponse
    return RedirectResponse(f"{get_settings().cors_origins.split(',')[0]}/settings?gmail=connected")


@router.post("/gmail/disconnect")
def gmail_disconnect(db: Session = DB):
    u = gmail.get_user(db)
    u.gmail_token_encrypted, u.gmail_auth_ok = None, False
    set_setting(db, "auto_send_enabled", False, actor="user")
    audit(db, "gmail.disconnected", actor="user")
    db.commit()
    return {"connected": False}
