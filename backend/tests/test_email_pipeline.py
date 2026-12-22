from datetime import datetime, timedelta, timezone

import pytest

from app.models import (
    Application, ApplicationEmail, Contact, EmailSendAttempt, SuppressionEntry, SystemSetting,
)
from app.security import encrypt_secret
from app.services import email_validation as ev
from app.services.application_flow import prepare_email_application, send_ready_applications
from app.services.common import get_all_settings, set_setting
from app.services.discovery.pipeline import process_raw_post
from app.services.gmail import GmailAuthError, GmailRateLimited, get_user
from app.services.sending import evaluate_policy, send_email
from tests.test_discovery import EMAIL_POST, NOW


def ok_resolver(domain):
    return True, True, None


def bad_resolver(domain):
    return False, False, "domain does not exist"


def no_provider(email):
    return None


class FakeSender:
    def __init__(self, exc=None):
        self.sent, self.exc = [], exc

    def send(self, db, msg):
        if self.exc:
            raise self.exc
        self.sent.append(msg)
        return {"id": f"gm{len(self.sent)}", "threadId": "th1", "rfc_message_id": msg["Message-ID"]}


@pytest.fixture
def connected(db):
    u = get_user(db)
    u.gmail_token_encrypted = encrypt_secret("{}")
    u.gmail_address, u.gmail_auth_ok = "me@example.org", True
    db.commit()


def make_app(db, post=EMAIL_POST, **prep):
    out = process_raw_post(db, post, get_all_settings(db), now=NOW)
    db.commit()
    app = db.query(Application).filter_by(job_id=out.job_id).one()
    summary = prepare_email_application(db, app, use_llm=False, resolver=prep.get("resolver", ok_resolver),
                                        provider=no_provider, fetch_secondary=False)
    return app, summary


def enable_auto(db):
    set_setting(db, "auto_send_enabled", True)
    db.commit()


# ---------------- email validation ----------------
def test_validation_layers():
    assert ev.verify_email("not-an-email", resolver=ok_resolver, provider=no_provider).status == "INVALID"
    assert ev.verify_email("a@nonexistent-domain.invalid", resolver=ok_resolver, provider=no_provider).status == "INVALID"
    assert ev.verify_email("a@example.com", resolver=ok_resolver, provider=no_provider).status == "UNSUPPORTED_DOMAIN"
    assert ev.verify_email("a@fake-company.in", resolver=bad_resolver, provider=no_provider).status == "INVALID"
    assert ev.verify_email("a@mailinator.com", resolver=ok_resolver, provider=no_provider).status == "UNSUPPORTED_DOMAIN"
    transient = lambda d: (False, False, "transient DNS error: Timeout")
    assert ev.verify_email("a@acme.com", resolver=transient, provider=no_provider).status == "UNKNOWN"


def test_verified_requires_company_association():
    v = ev.verify_email("careers@acmeai.com", company_name="Acme AI", evidence={"in_post": True, "source_url": "u"},
                        resolver=ok_resolver, provider=no_provider)
    assert v.status == "VERIFIED" and v.company_associated
    free = ev.verify_email("someone@gmail.com", company_name="Acme AI", evidence={"in_post": True},
                           resolver=ok_resolver, provider=no_provider)
    assert free.status != "VERIFIED"
    unsourced = ev.verify_email("careers@acmeai.com", company_name="Acme AI", evidence={},
                                resolver=ok_resolver, provider=no_provider)
    assert unsourced.status != "VERIFIED"


def test_provider_accept_all_and_invalid():
    acc = ev.verify_email("careers@acmeai.com", company_name="Acme AI", evidence={"in_post": True},
                          resolver=ok_resolver, provider=lambda e: {"status": "accept_all"})
    assert acc.status == "ACCEPT_ALL"
    inv = ev.verify_email("careers@acmeai.com", company_name="Acme AI", evidence={"in_post": True},
                          resolver=ok_resolver, provider=lambda e: {"status": "invalid"})
    assert inv.status == "INVALID"
    err = ev.verify_email("careers@acmeai.com", company_name="Acme AI", evidence={"in_post": True},
                          resolver=ok_resolver, provider=lambda e: {"error": "hunter rate limited"})
    assert err.status != "INVALID"


# ---------------- TEST 3: send-ready application ----------------
def test_prepare_produces_verified_draft_with_correct_resume(db, two_resumes):
    app, summary = make_app(db)
    assert summary["verified"] == 1, summary
    assert app.status == "READY_TO_SEND"
    em = db.query(ApplicationEmail).one()
    assert em.recipient_email == "careers@acmeai.com" and em.status == "VERIFIED"
    assert em.attachment_path == two_resumes[0].path  # AI resume, not the web resume
    assert "Acme AI" in em.body and "AI Engineer" in em.subject and "Alex Tester" in em.body
    assert "Dear Hiring Team at Acme AI," in em.body
    assert "[" not in em.body


def test_invalid_domain_never_becomes_ready(db, two_resumes):
    app, summary = make_app(db, resolver=bad_resolver)
    assert app.status in ("REVIEW_REQUIRED", "VERIFICATION_FAILED")
    assert db.query(ApplicationEmail).filter_by(status="VERIFIED").count() == 0


# ---------------- verifier catches fabrication ----------------
def test_verifier_blocks_unsupported_claims(db, two_resumes, connected):
    app, _ = make_app(db)
    em = db.query(ApplicationEmail).one()
    em.body = em.body.replace("Thank you for your time",
                              "I have 4 years of experience with Kubernetes and improved accuracy by 35%.\n\nThank you for your time")
    em.status = "DRAFT"
    db.commit()
    enable_auto(db)
    sender = FakeSender()
    ok, reasons = send_email(db, em, automatic=True, sender=sender, use_llm=False)
    assert not ok and sender.sent == []
    db.refresh(em)
    assert em.status == "BLOCKED"


@pytest.mark.parametrize("mutation", [
    lambda e: setattr(e, "body", e.body.replace("Acme AI", "Globex")),
    lambda e: setattr(e, "body", e.body.replace("Dear Hiring Team at Acme AI,", "Dear [Name],")),
    lambda e: setattr(e, "body", e.body.replace("Alex Tester", "Someone Else")),
    lambda e: setattr(e, "attachment_path", "/nonexistent/resume.pdf"),
])
def test_verifier_blocks_wrong_details(db, two_resumes, connected, mutation):
    app, _ = make_app(db)
    em = db.query(ApplicationEmail).one()
    mutation(em)
    em.status = "DRAFT"
    db.commit()
    enable_auto(db)
    sender = FakeSender()
    ok, _ = send_email(db, em, automatic=True, sender=sender, use_llm=False)
    assert not ok and not sender.sent


def test_wrong_resume_attachment_blocked(db, two_resumes, connected):
    app, _ = make_app(db)
    em = db.query(ApplicationEmail).one()
    em.attachment_path = two_resumes[1].path  # the web resume
    em.status = "DRAFT"
    db.commit()
    enable_auto(db)
    ok, _ = send_email(db, em, automatic=True, sender=FakeSender(), use_llm=False)
    assert not ok


# ---------------- TEST 4: sending ----------------
def test_auto_send_off_by_default_sends_nothing(db, two_resumes, connected):
    make_app(db)
    sender = FakeSender()
    out = send_ready_applications(db, sender=sender, use_llm=False)
    assert out["skipped"] and sender.sent == []


def test_auto_send_sends_once_with_attachment_and_updates_status(db, two_resumes, connected):
    app, _ = make_app(db)
    enable_auto(db)
    sender = FakeSender()
    out = send_ready_applications(db, sender=sender, use_llm=False)
    assert out["sent"] == 1
    msg = sender.sent[0]
    assert msg["To"] == "careers@acmeai.com" and msg["Cc"] is None and msg["Bcc"] is None
    atts = list(msg.iter_attachments())
    assert len(atts) == 1 and atts[0].get_filename() == "ai_resume.txt"
    db.refresh(app)
    em = db.query(ApplicationEmail).one()
    assert app.status == "SENT" and em.status == "SENT" and em.gmail_message_id == "gm1" and em.sent_at
    # TEST 7: duplicate protection - a second pass never resends
    out2 = send_ready_applications(db, sender=sender, use_llm=False)
    assert len(sender.sent) == 1 and out2["attempted"] == 0
    ok, reasons = send_email(db, em, automatic=False, sender=sender, use_llm=False)
    assert not ok and len(sender.sent) == 1


def test_manual_send_works_when_auto_off(db, two_resumes, connected):
    make_app(db)
    em = db.query(ApplicationEmail).one()
    sender = FakeSender()
    ok, _ = send_email(db, em, automatic=False, sender=sender, use_llm=False)
    assert ok and len(sender.sent) == 1


# ---------------- policy ----------------
def test_suppression_list_blocks(db, two_resumes, connected):
    make_app(db)
    db.add(SuppressionEntry(kind="domain", value="acmeai.com", reason="asked not to contact"))
    db.commit()
    enable_auto(db)
    sender = FakeSender()
    out = send_ready_applications(db, sender=sender, use_llm=False)
    assert out["sent"] == 0 and not sender.sent


def test_gmail_not_connected_blocks(db, two_resumes):
    make_app(db)
    enable_auto(db)
    sender = FakeSender()
    assert send_ready_applications(db, sender=sender, use_llm=False)["sent"] == 0
    assert not sender.sent


def test_daily_limit_and_company_cooldown(db, two_resumes, connected):
    from app.models import ApplicationStatus
    app, _ = make_app(db)
    enable_auto(db)
    set_setting(db, "daily_send_limit", 0)
    db.commit()
    assert send_ready_applications(db, sender=FakeSender(), use_llm=False)["sent"] == 0
    set_setting(db, "daily_send_limit", 8)
    db.commit()
    sender = FakeSender()
    assert send_ready_applications(db, sender=sender, use_llm=False)["sent"] == 1
    # a second job at the same company domain inside the cooldown must not be emailed
    from app.services.discovery.adapters import RawPost
    other = RawPost(url="https://x.com/acmeai/status/555", title="", source_name="x", published_at=NOW,
                    text="Acme AI is hiring a Python Developer in Pune. Freshers welcome. Python, FastAPI. Mail careers@acmeai.com")
    app2, summary = make_app(db, post=other)
    em2 = db.query(ApplicationEmail).filter(ApplicationEmail.application_id == app2.id).first()
    assert em2 is not None
    d = evaluate_policy(db, em2, automatic=True)
    assert not d.allowed and any("cooldown" in r.lower() for r in d.reasons)


# ---------------- TEST 7: failures halt sending and never mark SENT ----------------
@pytest.mark.parametrize("exc,expected", [
    (GmailAuthError("expired"), "authentication"),
    (GmailRateLimited("429"), "rate limit"),
    (RuntimeError("boom"), "Unexpected"),
])
def test_send_failures_halt_and_never_mark_sent(db, two_resumes, connected, exc, expected):
    app, _ = make_app(db)
    enable_auto(db)
    sender = FakeSender(exc=exc)
    out = send_ready_applications(db, sender=sender, use_llm=False)
    assert out["sent"] == 0 and out["halted"]
    db.refresh(app)
    em = db.query(ApplicationEmail).one()
    assert app.status == "SEND_FAILED" and em.status == "SEND_FAILED" and em.sent_at is None
    s = get_all_settings(db)
    assert s["send_halted"] and expected.lower() in s["send_halt_reason"].lower()
    # while halted nothing further is attempted, even manually
    ok, reasons = send_email(db, em, automatic=False, sender=FakeSender(), use_llm=False)
    assert not ok
    assert db.query(EmailSendAttempt).filter_by(outcome="FAILED").count() == 1


def test_missing_resume_never_sends(db, connected):
    # no resumes at all
    out = process_raw_post(db, EMAIL_POST, get_all_settings(db), now=NOW)
    db.commit()
    app = db.query(Application).filter_by(job_id=out.job_id).one()
    assert app.resume_id is None and app.status == "REVIEW_REQUIRED"
    s = prepare_email_application(db, app, use_llm=False, resolver=ok_resolver, provider=no_provider, fetch_secondary=False)
    assert s["drafts"] == 0
    enable_auto(db)
    sender = FakeSender()
    assert send_ready_applications(db, sender=sender, use_llm=False)["sent"] == 0 and not sender.sent


def test_link_application_never_emailed(db, two_resumes, connected):
    from tests.test_discovery import LINK_POST
    out = process_raw_post(db, LINK_POST, get_all_settings(db), now=NOW)
    db.commit()
    app = db.query(Application).filter_by(job_id=out.job_id).one()
    assert prepare_email_application(db, app, use_llm=False)["drafts"] == 0
    assert db.query(ApplicationEmail).count() == 0


def test_secrets_encrypted_and_redacted(db):
    from app.security import decrypt_secret, redact
    tok = encrypt_secret('{"refresh_token":"1//abc"}')
    assert "refresh_token" not in tok and decrypt_secret(tok) == '{"refresh_token":"1//abc"}'
    assert "sk-abcdefghijk123" not in redact("key sk-abcdefghijk123 used")
    assert "hunter2" not in redact('password="hunter2"')
