"""Deterministic send policy + sending. The LLM never reaches this code path: only backend rules decide.

Order of defence (every one must pass, all re-evaluated at send time):
  halted? -> gmail connected? -> auto-send flag (automatic only) -> not already sent/claimed ->
  suppression -> contact cap -> daily new-employer cap -> company-domain cooldown ->
  fresh independent verification PASSED -> atomic claim -> send -> record.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    Application, ApplicationEmail, ApplicationEvent, ApplicationStatus, EmailSendAttempt, EmailVerificationReport, JobPost,
)
from .common import audit, get_all_settings, set_setting
from .contacts import is_suppressed
from .gmail import GmailAuthError, GmailRateLimited, GmailSender, GmailSendError, build_mime, get_user
from .verification_messages import summarize
from .verifier import verify_application_email

log = logging.getLogger(__name__)


@dataclass
class PolicyDecision:
    allowed: bool
    reasons: list[str] = field(default_factory=list)
    halt: bool = False


def _tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def start_of_today_utc(now: datetime | None = None) -> datetime:
    now = (now or datetime.now(timezone.utc)).astimezone(_tz())
    return now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def sent_today_applications(db: Session, now: datetime | None = None) -> int:
    """Distinct applications (= new employer applications) with at least one email sent today."""
    since = start_of_today_utc(now)
    return db.scalar(select(func.count(func.distinct(ApplicationEmail.application_id))).where(
        ApplicationEmail.status == "SENT", ApplicationEmail.sent_at >= since)) or 0


def halt_sending(db: Session, reason: str) -> None:
    set_setting(db, "send_halted", True, actor="system")
    set_setting(db, "send_halt_reason", reason, actor="system")
    audit(db, "send.halted", detail={"reason": reason})


def _domain(addr: str) -> str:
    return addr.split("@", 1)[1].lower()


def evaluate_policy(db: Session, email: ApplicationEmail, *, automatic: bool, now: datetime | None = None) -> PolicyDecision:
    now = now or datetime.now(timezone.utc)
    s = get_all_settings(db)
    d = PolicyDecision(True)

    def deny(msg: str, halt: bool = False):
        d.allowed = False
        d.reasons.append(msg)
        d.halt = d.halt or halt

    if s["send_halted"]:
        deny(f"Sending is halted: {s.get('send_halt_reason') or 'unspecified'}")
    user = get_user(db)
    if not user.gmail_token_encrypted or not user.gmail_auth_ok:
        deny("Gmail is not connected or authorization failed")
    if automatic and not s["auto_send_enabled"]:
        deny("AUTO_SEND_ENABLED is off")
    if email.status in ("SENT", "SENDING"):
        deny(f"Email already {email.status}")
    elif email.status != "VERIFIED":
        deny(f"Email status is {email.status}, not VERIFIED")
    app = db.get(Application, email.application_id)
    if app.method != "EMAIL":
        deny("Application is not an email application")
    if is_suppressed(db, email.recipient_email):
        deny("Recipient is on the suppression list")

    # one initial email per recipient per job, enforced here and by a DB unique constraint
    dup = db.scalar(select(func.count(ApplicationEmail.id)).where(
        ApplicationEmail.recipient_email == email.recipient_email, ApplicationEmail.application_id == email.application_id,
        ApplicationEmail.status.in_(("SENT", "SENDING")), ApplicationEmail.id != email.id))
    if dup:
        deny("An initial email to this recipient for this job was already sent")

    sent_for_job = db.scalar(select(func.count(ApplicationEmail.id)).where(
        ApplicationEmail.application_id == email.application_id, ApplicationEmail.status.in_(("SENT", "SENDING")))) or 0
    already_sending_this_app = sent_for_job > 0
    if sent_for_job >= int(s["max_contacts_per_job"]):
        deny(f"Per-job recipient limit reached ({s['max_contacts_per_job']})")

    # daily cap counts NEW employer applications; extra recipients of an already-started application are free
    if not already_sending_this_app and sent_today_applications(db, now) >= int(s["daily_send_limit"]):
        deny(f"Daily limit of {s['daily_send_limit']} new applications reached")

    cool = int(s["company_cooldown_days"])
    since = now - timedelta(days=cool)
    recent = db.execute(select(ApplicationEmail.application_id, ApplicationEmail.recipient_email).where(
        ApplicationEmail.status.in_(("SENT", "SENDING")), ApplicationEmail.sent_at >= since,
        ApplicationEmail.application_id != email.application_id)).all()
    # SENDING rows have no sent_at; include them explicitly
    sending = db.execute(select(ApplicationEmail.application_id, ApplicationEmail.recipient_email).where(
        ApplicationEmail.status == "SENDING", ApplicationEmail.application_id != email.application_id)).all()
    if any(_domain(r[1]) == _domain(email.recipient_email) for r in list(recent) + list(sending)):
        deny(f"Company-domain cooldown ({cool} days) active for {_domain(email.recipient_email)}")

    # verification must be recent and passed
    rep = db.scalar(select(EmailVerificationReport).where(EmailVerificationReport.application_email_id == email.id)
                    .order_by(EmailVerificationReport.id.desc()))
    if rep is None:
        deny("No passing independent verification report")
    elif rep.verification_status == "PASSED" and rep.approval_recommendation == "APPROVE":
        pass
    elif not automatic and approval_covers(email, rep.findings):
        pass  # a person approved these exact soft findings; nothing hard is present
    elif email.manually_approved:
        deny("The checks changed after you approved anyway; review the new problems")
    elif rep.verification_status != "PASSED" or rep.approval_recommendation != "APPROVE":
        deny("No passing independent verification report")
    elif now - rep.created_at.replace(tzinfo=rep.created_at.tzinfo or timezone.utc) > timedelta(hours=24):
        deny("Verification report is older than 24 hours; re-verify")
    return d


def approval_covers(email: ApplicationEmail, findings: list[dict] | None) -> bool:
    """True when a person approved anyway AND the current findings contain nothing hard and nothing new."""
    if not email.manually_approved or not findings:
        return False
    sm = summarize(findings)
    return bool(sm["soft"]) and not sm["hard"] and {f["code"] for f in sm["soft"]} <= set(email.approved_codes or [])


def record_verification(db: Session, email: ApplicationEmail, report, *, application: Application) -> None:
    approved = report.verification_status != "PASSED" and approval_covers(email, report.findings)
    if email.manually_approved and not approved and report.verification_status != "PASSED":
        email.manually_approved, email.approved_codes = False, None  # new problems appeared: the approval no longer applies
    db.add(EmailVerificationReport(
        application_email_id=email.id, verification_status=report.verification_status,
        job_details_valid=report.job_details_valid, candidate_details_valid=report.candidate_details_valid,
        email_content_valid=report.email_content_valid, recipient_valid=report.recipient_valid,
        attachment_valid=report.attachment_valid, errors=report.errors, warnings=report.warnings,
        confidence_score=report.confidence_score, approval_recommendation=report.approval_recommendation,
        llm_review=report.llm_review, findings=report.findings))
    if report.verification_status == "PASSED":
        email.status = "VERIFIED"
    elif approved:
        email.status = "VERIFIED"  # stays sendable by a person (never by auto-send)
    else:
        email.status = "BLOCKED"
        sm = summarize(report.findings)
        # Only soft problems -> a person can decide ("Needs review"); anything hard -> failed.
        application.status = (ApplicationStatus.REVIEW_REQUIRED.value if sm["can_approve_anyway"]
                              else ApplicationStatus.VERIFICATION_FAILED.value)
        titles = [f["title"] for f in sm["hard"] + sm["soft"]] or [e.removeprefix("CRITICAL: ") for e in report.errors]
        application.review_reasons = list(dict.fromkeys(titles))[:5]
    db.add(ApplicationEvent(application_id=application.id, event_type="verification",
                            detail={"email_id": email.id, "status": report.verification_status, "errors": report.errors[:5]}))


def approve_anyway(db: Session, email: ApplicationEmail, *, use_llm: bool = True, note: str | None = None) -> tuple[bool, dict]:
    """A person accepts the SOFT findings on this email. Re-verifies first so the decision is on current facts.
    Never allowed when anything hard is present. The approval is stored with the exact finding codes accepted."""
    app = db.get(Application, email.application_id)
    if email.status in ("SENT", "SENDING"):
        return False, {"title": "Already sent", "fix": "Nothing to approve."}
    report = verify_application_email(db, email, use_llm=use_llm,
                                      min_recipient_status=get_all_settings(db)["min_email_verification"])
    email.manually_approved, email.approved_codes = False, None
    record_verification(db, email, report, application=app)
    if report.verification_status == "PASSED":
        db.commit()
        return True, {"title": "Passed", "fix": "All checks passed; no approval needed.", "codes": []}
    sm = summarize(report.findings)
    if sm["hard"]:
        db.commit()
        return False, {"title": "Can't approve anyway", "fix": "These must be fixed first.",
                       "blocking": [{"title": f["title"], "what": f["what"], "fix": f["fix"]} for f in sm["hard"]]}
    codes = sorted({f["code"] for f in sm["soft"]})
    now = datetime.now(timezone.utc)
    email.manually_approved, email.approved_codes, email.approved_at, email.status = True, codes, now, "VERIFIED"
    app.status = ApplicationStatus.READY_TO_SEND.value
    detail = {"email_id": email.id, "codes": codes, "titles": [f["title"] for f in sm["soft"]], "note": (note or "")[:500]}
    db.add(ApplicationEvent(application_id=app.id, event_type="approved_anyway", detail=detail))
    audit(db, "verification.approved_anyway", "application_email", email.id, detail)
    db.commit()
    return True, {"title": "Approved", "fix": "You can send it now.", "codes": codes}


def send_email(db: Session, email: ApplicationEmail, *, automatic: bool, sender: GmailSender | None = None,
               use_llm: bool = True, now: datetime | None = None) -> tuple[bool, list[str]]:
    """Returns (sent, reasons). Never raises for expected failures; every outcome is audited."""
    sender = sender or GmailSender()
    now = now or datetime.now(timezone.utc)
    app = db.get(Application, email.application_id)

    # 1) fresh verification immediately before sending (state may have changed since drafting)
    if email.status in ("VERIFIED", "BLOCKED", "DRAFT"):
        report = verify_application_email(db, email, use_llm=use_llm,
                                          min_recipient_status=get_all_settings(db)["min_email_verification"])
        record_verification(db, email, report, application=app)
        db.flush()
    decision = evaluate_policy(db, email, automatic=automatic, now=now)
    if not decision.allowed:
        db.add(EmailSendAttempt(application_email_id=email.id, outcome="BLOCKED", error="; ".join(decision.reasons)))
        audit(db, "send.blocked", "application_email", email.id, {"reasons": decision.reasons})
        # Temporary conditions (limits, cooldown, halt, Gmail/auto-send not ready) leave the application queued
        # so it is retried later; anything else needs a human.
        temporary = ("Daily limit", "cooldown", "halted", "Gmail is not connected", "AUTO_SEND_ENABLED")
        if (email.status == "VERIFIED" and app.status not in (ApplicationStatus.SENT.value,)
                and not all(any(t in r for t in temporary) for r in decision.reasons)):
            app.status = ApplicationStatus.REVIEW_REQUIRED.value
        db.commit()
        return False, decision.reasons

    # 2) atomic claim: commit SENDING before the network call so a crash can never cause a second send
    updated = db.query(ApplicationEmail).filter(ApplicationEmail.id == email.id, ApplicationEmail.status == "VERIFIED") \
        .update({"status": "SENDING"}, synchronize_session=False)
    db.commit()
    if updated != 1:
        return False, ["Another worker already claimed this email"]
    db.refresh(email)

    user = get_user(db)
    try:
        msg = build_mime(sender=user.gmail_address or "me", to=email.recipient_email, subject=email.subject,
                         body=email.body, attachment=Path(email.attachment_path) if email.attachment_path else None)
        res = sender.send(db, msg)
    except GmailAuthError as exc:
        return _fail(db, email, app, f"Gmail auth failed: {exc}", halt=f"Gmail authentication failed: {exc}"[:300])
    except GmailRateLimited as exc:
        return _fail(db, email, app, f"Gmail rate limit: {exc}", halt="Gmail rate limit reached")
    except GmailSendError as exc:
        return _fail(db, email, app, f"Gmail send error: {exc}", halt=f"Gmail send error: {exc}"[:300])
    except Exception as exc:  # unexpected errors stop sending too
        return _fail(db, email, app, f"Unexpected send error: {type(exc).__name__}", halt="Unexpected sending error")

    email.status, email.sent_at = "SENT", now
    email.gmail_message_id, email.gmail_thread_id, email.rfc_message_id = res.get("id"), res.get("threadId"), res.get("rfc_message_id")
    app.status, app.sent_at = ApplicationStatus.SENT.value, now
    db.add(EmailSendAttempt(application_email_id=email.id, outcome="SENT", gmail_message_id=res.get("id")))
    db.add(ApplicationEvent(application_id=app.id, event_type="sent",
                            detail={"email_id": email.id, "to": email.recipient_email, "automatic": automatic}))
    audit(db, "send.sent", "application_email", email.id, {"to": email.recipient_email, "automatic": automatic,
                                                           "resume": email.attachment_path})
    db.commit()
    return True, []


def _fail(db: Session, email: ApplicationEmail, app: Application, error: str, halt: str) -> tuple[bool, list[str]]:
    # A failed call may or may not have been delivered; keep it out of automatic retry and flag for a human.
    email.status = "SEND_FAILED"
    app.status = ApplicationStatus.SEND_FAILED.value
    db.add(EmailSendAttempt(application_email_id=email.id, outcome="FAILED", error=error))
    db.add(ApplicationEvent(application_id=app.id, event_type="send_failed", detail={"email_id": email.id, "error": error}))
    halt_sending(db, halt)
    audit(db, "send.failed", "application_email", email.id, {"error": error})
    db.commit()
    return False, [error]
