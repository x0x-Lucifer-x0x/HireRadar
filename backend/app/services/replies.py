"""Reply tracking (read-only). Never replies automatically."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from email.utils import parseaddr

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import (
    Application, ApplicationEmail, ApplicationEvent, ApplicationStatus, EmailReply, ReplyClass,
)

RULES: list[tuple[ReplyClass, re.Pattern]] = [
    (ReplyClass.INTERVIEW, re.compile(r"\b(interview|schedule a (?:call|meeting|discussion)|shortlisted|available for a (?:call|chat)|"
                                      r"technical round|hr round|invite you to)\b", re.I)),
    (ReplyClass.ASSESSMENT, re.compile(r"\b(assessment|online test|coding (?:test|challenge|round)|assignment|take-?home|hackerrank|"
                                       r"codility|aptitude)\b", re.I)),
    (ReplyClass.REJECTION, re.compile(r"\b(regret to inform|unfortunately|not (?:be )?moving forward|will not be proceeding|"
                                      r"not selected|other candidates|position has been filled|unable to offer)\b", re.I)),
    (ReplyClass.INFO_REQUEST, re.compile(r"\b(please (?:share|send|provide|confirm)|could you (?:share|send|provide|confirm)|"
                                         r"notice period|expected (?:ctc|salary)|current (?:ctc|location)|cgpa|updated resume)\b", re.I)),
]
AUTO_REPLY = re.compile(r"(auto-?reply|automatic reply|out of office|do not reply|no-?reply@|delivery status notification|"
                        r"mailer-daemon|undeliverable)", re.I)


def classify_reply(subject: str, text: str) -> str:
    blob = f"{subject}\n{text}"
    # rejection wins over friendly openers like "Thank you for applying ... unfortunately"
    order = [ReplyClass.REJECTION, ReplyClass.INTERVIEW, ReplyClass.ASSESSMENT, ReplyClass.INFO_REQUEST]
    rules = dict(RULES)
    for cls in order:
        if rules[cls].search(blob):
            return cls.value
    if len(text.strip()) > 20:
        return ReplyClass.GENERAL.value
    return ReplyClass.UNCLEAR.value


def match_reply(db: Session, *, thread_id: str | None, in_reply_to: str | None, references: str | None,
                from_addr: str | None, subject: str | None) -> ApplicationEmail | None:
    if thread_id:
        e = db.scalar(select(ApplicationEmail).where(ApplicationEmail.gmail_thread_id == thread_id))
        if e:
            return e
    for mid in [in_reply_to] + (references or "").split():
        if mid:
            e = db.scalar(select(ApplicationEmail).where(ApplicationEmail.rfc_message_id == mid.strip()))
            if e:
                return e
    if from_addr and subject:
        addr = parseaddr(from_addr)[1].lower()
        cand = db.scalars(select(ApplicationEmail).where(ApplicationEmail.recipient_email == addr,
                                                         ApplicationEmail.status == "SENT")).all()
        clean = re.sub(r"^(re|fwd?):\s*", "", subject, flags=re.I).strip().lower()
        for e in cand:
            if clean and clean == e.subject.strip().lower():
                return e
    return None


def record_reply(db: Session, *, message_id: str, thread_id: str | None, in_reply_to: str | None,
                 references: str | None, from_addr: str | None, subject: str | None, snippet: str,
                 received_at: datetime | None) -> EmailReply | None:
    if db.scalar(select(EmailReply.id).where(EmailReply.gmail_message_id == message_id)):
        return None
    if AUTO_REPLY.search(f"{from_addr or ''} {subject or ''}"):
        return None
    sent = match_reply(db, thread_id=thread_id, in_reply_to=in_reply_to, references=references,
                       from_addr=from_addr, subject=subject)
    if sent is None or (sent.gmail_message_id == message_id):
        return None
    r = EmailReply(application_email_id=sent.id, gmail_message_id=message_id, gmail_thread_id=thread_id,
                   from_address=from_addr, subject=subject, snippet=snippet[:1000],
                   classification=classify_reply(subject or "", snippet), received_at=received_at)
    db.add(r)
    app = db.get(Application, sent.application_id)
    if app.status in (ApplicationStatus.SENT.value, ApplicationStatus.REPLIED.value):
        app.status = ApplicationStatus.REPLIED.value
    db.add(ApplicationEvent(application_id=app.id, event_type="reply", detail={"class": r.classification}))
    return r


def poll_gmail_replies(db: Session) -> dict:
    """Reads (never sends) threads of sent applications and records replies from other senders."""
    from googleapiclient.discovery import build
    from .gmail import GmailAuthError, _credentials, get_user
    out = {"checked_threads": 0, "new_replies": 0}
    user = get_user(db)
    try:
        service = build("gmail", "v1", credentials=_credentials(db), cache_discovery=False)
    except GmailAuthError as exc:
        return {**out, "error": str(exc)}
    me = (user.gmail_address or "").lower()
    threads = {e.gmail_thread_id for e in db.scalars(select(ApplicationEmail).where(
        ApplicationEmail.status == "SENT", ApplicationEmail.gmail_thread_id.is_not(None))).all()}
    for tid in threads:
        out["checked_threads"] += 1
        try:
            th = service.users().threads().get(userId="me", id=tid, format="metadata",
                                               metadataHeaders=["From", "Subject", "In-Reply-To", "References", "Date"]).execute()
        except Exception:
            continue
        for m in th.get("messages", []):
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            frm = h.get("from", "")
            if me and me in frm.lower():
                continue
            ts = datetime.fromtimestamp(int(m.get("internalDate", 0)) / 1000, tz=timezone.utc) if m.get("internalDate") else None
            if record_reply(db, message_id=m["id"], thread_id=tid, in_reply_to=h.get("in-reply-to"),
                            references=h.get("references"), from_addr=frm, subject=h.get("subject"),
                            snippet=m.get("snippet", ""), received_at=ts):
                out["new_replies"] += 1
    db.commit()
    return out
