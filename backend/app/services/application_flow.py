"""Orchestrates: contacts -> email drafts (one per recipient) -> independent verification -> optional send."""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Application, ApplicationEmail, ApplicationEvent, ApplicationStatus, EmailVerificationStatus, JobResumeMatch,
)
from .common import audit, get_all_settings
from .contacts import discover_contacts
from .email_gen import generate_email
from .resume_engine import ensure_local, file_hash
from .sending import record_verification, send_email
from .verifier import verify_application_email

log = logging.getLogger(__name__)


def prepare_email_application(db: Session, app: Application, *, use_llm: bool = True, resolver=None, provider=None,
                              fetch_secondary: bool = True) -> dict:
    """Builds send-ready drafts. Never sends. Returns a summary."""
    s = get_all_settings(db)
    job = app.job
    summary = {"application_id": app.id, "drafts": 0, "verified": 0, "blocked": 0, "reasons": []}
    if app.method != "EMAIL":
        summary["reasons"].append("not an email application")
        return summary
    if app.status in (ApplicationStatus.SENT.value, ApplicationStatus.CLOSED.value, ApplicationStatus.REPLIED.value):
        summary["reasons"].append(f"application already {app.status}")
        return summary
    if app.resume_id is None:
        app.status = ApplicationStatus.REVIEW_REQUIRED.value
        summary["reasons"].append("no resume selected")
        return summary
    from ..models import ResumeFile
    resume = db.get(ResumeFile, app.resume_id)
    if resume is None or not resume.enabled_for_automation or ensure_local(resume) is None:
        app.status = ApplicationStatus.REVIEW_REQUIRED.value
        summary["reasons"].append("selected resume is missing or excluded from automation")
        return summary
    match = db.get(JobResumeMatch, app.match_id) if app.match_id else None

    app.status = ApplicationStatus.PROCESSING.value
    contacts = discover_contacts(db, job, max_contacts=int(s["max_contacts_per_job"]), resolver=resolver,
                                 provider=provider, fetch_secondary=fetch_secondary,
                                 require_provider=bool(s.get("provider_required_for_verified")))
    if not contacts:
        app.status = ApplicationStatus.REVIEW_REQUIRED.value
        app.review_reasons = list({*(app.review_reasons or []), "No recipient could be found or verified"})
        summary["reasons"].append("no usable contacts")
        db.commit()
        return summary
    app.status = ApplicationStatus.CONTACT_DISCOVERED.value

    local_resume = ensure_local(resume)
    att_hash = file_hash(local_resume)
    soft_only = 0
    for contact, check in contacts:
        existing = db.scalar(select(ApplicationEmail).where(ApplicationEmail.application_id == app.id,
                                                            ApplicationEmail.recipient_email == contact.email))
        if existing and existing.status in ("SENT", "SENDING"):
            continue  # never redraft something already sent
        draft = generate_email(job, resume, match, contact, use_llm=use_llm)
        if existing is None:
            existing = ApplicationEmail(application_id=app.id, contact_id=contact.id, recipient_email=contact.email,
                                        recipient_name=contact.name, subject=draft.subject, body=draft.body,
                                        generator=draft.generator)
            db.add(existing)
        else:
            existing.subject, existing.body, existing.generator, existing.status = draft.subject, draft.body, draft.generator, "DRAFT"
            existing.manually_approved, existing.approved_codes, existing.approved_at = False, None, None  # new text: approval no longer applies
        existing.attachment_path, existing.attachment_hash = str(local_resume), att_hash
        db.flush()
        summary["drafts"] += 1
        report = verify_application_email(db, existing, use_llm=use_llm,
                                          min_recipient_status=s["min_email_verification"], match=match)
        record_verification(db, existing, report, application=app)
        if report.verification_status == "PASSED":
            summary["verified"] += 1
        else:
            summary["blocked"] += 1
            summary["reasons"].extend(f["title"] for f in report.findings if f["level"] in ("HARD", "SOFT"))
            if report.can_approve_anyway:
                soft_only += 1

    if summary["verified"] > 0:
        app.status = ApplicationStatus.READY_TO_SEND.value
    elif soft_only and soft_only == summary["blocked"]:
        app.status = ApplicationStatus.REVIEW_REQUIRED.value  # only soft problems: a person can approve anyway
    else:
        app.status = ApplicationStatus.VERIFICATION_FAILED.value
    summary["can_approve_anyway"] = bool(soft_only)
    db.add(ApplicationEvent(application_id=app.id, event_type="prepared", detail=summary))
    audit(db, "application.prepared", "application", app.id, summary)
    db.commit()
    return summary


def send_ready_applications(db: Session, *, sender=None, use_llm: bool = True) -> dict:
    """Automatic sending pass. No-ops unless AUTO_SEND is explicitly enabled."""
    s = get_all_settings(db)
    out = {"attempted": 0, "sent": 0, "blocked": 0, "halted": False, "skipped": None}
    if not s["auto_send_enabled"]:
        out["skipped"] = "AUTO_SEND_ENABLED is off"
        return out
    if s["send_halted"]:
        out["skipped"] = f"sending halted: {s.get('send_halt_reason')}"
        out["halted"] = True
        return out
    ready = db.scalars(select(Application).where(Application.method == "EMAIL",
                                                 Application.status == ApplicationStatus.READY_TO_SEND.value)
                       .order_by(Application.id)).all()
    for app in ready:
        emails = db.scalars(select(ApplicationEmail).where(ApplicationEmail.application_id == app.id,
                                                           ApplicationEmail.status == "VERIFIED",
                                                           ApplicationEmail.manually_approved.is_(False))  # manual-only
                            .order_by(ApplicationEmail.id)).all()
        for email in emails:
            out["attempted"] += 1
            ok, reasons = send_email(db, email, automatic=True, sender=sender, use_llm=use_llm)
            if ok:
                out["sent"] += 1
            else:
                out["blocked"] += 1
                if get_all_settings(db)["send_halted"]:
                    out["halted"] = True
                    return out  # stop everything on auth / unexpected / limit errors
                if any("Daily limit" in r for r in reasons):
                    return out
    return out
