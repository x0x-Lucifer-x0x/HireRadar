import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app as fastapi_app
from app.models import ApplicationEvent, AuditLog
from app.security import issue_token
from app.services.application_flow import send_ready_applications
from app.services.common import set_setting
from app.services.sending import approve_anyway, evaluate_policy, send_email
from app.services.verification_messages import M, explain_send_reason, summarize
from app.services.verifier import verify_application_email
from tests.test_email_pipeline import FakeSender, connected, enable_auto, make_app  # noqa: F401

client = TestClient(fastapi_app)
H = {"Authorization": f"Bearer {issue_token()}"}


def _soft_fail(db, two_resumes):
    """A draft that fails only because the greeting is missing (a wording problem a person can judge)."""
    app, _ = make_app(db)
    e = app.emails[0]
    assert e.status == "VERIFIED"
    e.body = e.body.replace("Dear ", "Greetings to the ", 1).replace("Hello ", "Greetings to the ", 1)
    db.commit()
    return app, e


def test_every_verifier_code_has_a_plain_message():
    src = Path("app/services/verifier.py").read_text()
    used = set(re.findall(r'r\.add\("([A-Z_]+)"', src))
    assert used and used <= set(M), used - set(M)
    for code, m in M.items():
        assert m.level in ("HARD", "SOFT", "WARN") and m.title and m.fix, code
        assert "CRITICAL" not in m.title and "_" not in m.title, code


def test_levels_for_safety_items_are_hard():
    for code in ("SUPPRESSED", "RECIPIENT_NOT_VERIFIED", "NO_COMPANY_ASSOCIATION", "ATTACH_MISSING", "UNSUPPORTED_SKILLS",
                 "UNSUPPORTED_METRIC", "PLACEHOLDER", "INJECTION_TEXT", "RESUME_CHANGED", "NO_RESUME"):
        assert M[code].level == "HARD", code
    for code in ("COMPANY_MISSING", "TITLE_MISSING", "NO_SALUTATION"):
        assert M[code].level == "SOFT", code


def test_soft_failure_can_be_approved_and_sent_in_two_steps(db, two_resumes, connected):
    app, e = _soft_fail(db, two_resumes)
    rep = verify_application_email(db, e, use_llm=False)
    assert rep.verification_status == "FAILED" and rep.can_approve_anyway
    assert {f["code"] for f in rep.findings if f["level"] == "SOFT"} == {"NO_SALUTATION"}

    sender = FakeSender()
    ok, reasons = send_email(db, e, automatic=False, sender=sender, use_llm=False)  # blocked without approval
    assert not ok and not sender.sent
    assert db.get(type(app), app.id).status == "REVIEW_REQUIRED"      # needs a person, not "failed"

    ok, info = approve_anyway(db, e, use_llm=False, note="checked the post")                   # step 1
    assert ok and info["codes"] == ["NO_SALUTATION"]
    ok, reasons = send_email(db, e, automatic=False, sender=sender, use_llm=False)             # step 2
    assert ok, reasons
    assert len(sender.sent) == 1 and e.status == "SENT"
    ev = db.query(ApplicationEvent).filter_by(application_id=app.id, event_type="approved_anyway").one()
    assert ev.detail["codes"] == ["NO_SALUTATION"] and ev.detail["note"] == "checked the post"
    assert db.query(AuditLog).filter_by(action="verification.approved_anyway").count() == 1


def test_hard_failures_can_never_be_approved(db, two_resumes, connected):
    app, e = _soft_fail(db, two_resumes)
    e.body += "\nI improved model accuracy by 97% in production."    # a number the resume doesn't show: hard
    db.commit()
    ok, info = approve_anyway(db, e, use_llm=False)
    assert not ok and info["blocking"] and not e.manually_approved
    sender = FakeSender()
    assert not send_email(db, e, automatic=False, sender=sender, use_llm=False)[0] and not sender.sent


def test_auto_send_never_sends_an_approved_email(db, two_resumes, connected):
    app, e = _soft_fail(db, two_resumes)
    ok, _ = approve_anyway(db, e, use_llm=False)
    assert ok and e.manually_approved
    enable_auto(db)
    sender = FakeSender()
    out = send_ready_applications(db, sender=sender, use_llm=False)
    assert out["attempted"] == 0 and not sender.sent               # skipped entirely
    d = evaluate_policy(db, e, automatic=True)
    assert not d.allowed


def test_approval_is_voided_when_new_problems_appear(db, two_resumes, connected):
    app, e = _soft_fail(db, two_resumes)
    assert approve_anyway(db, e, use_llm=False)[0]
    e.body += "\nI am an expert in everything."                      # a new, different problem
    db.commit()
    sender = FakeSender()
    ok, reasons = send_email(db, e, automatic=False, sender=sender, use_llm=False)
    assert not ok and not sender.sent
    assert not e.manually_approved and e.approved_codes is None


def test_endpoint_rules(db, two_resumes, connected):
    app, e = _soft_fail(db, two_resumes)
    url = f"/api/v1/applications/{app.id}/approve-anyway"
    assert client.post(url, json={}, headers=H).status_code == 400                     # must confirm
    set_setting(db, "auto_send_enabled", True); db.commit()
    r = client.post(url, json={"confirm": True}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "auto_send_on"        # manual mode only
    set_setting(db, "auto_send_enabled", False); db.commit()
    r = client.post(url, json={"confirm": True, "note": "ok"}, headers=H)
    assert r.status_code == 200 and r.json()["results"][0]["approved"] is True
    d = client.get(f"/api/v1/applications/{app.id}", headers=H).json()
    assert d["emails"][0]["manually_approved"] is True and d["check_links"]["post"]
    sent = client.post(f"/api/v1/applications/{app.id}/send", headers=H)
    assert sent.status_code == 200


def test_plain_send_messages():
    assert explain_send_reason("Sending is halted: Gmail authentication failed")["title"] == "Sending is paused"
    assert explain_send_reason("Daily limit of 8 new applications reached")["title"].startswith("Today's sending limit")
    assert explain_send_reason("something we never saw")["title"] == "Couldn't send"
    assert summarize([{"level": "SOFT", "code": "A"}])["can_approve_anyway"]
    assert not summarize([{"level": "SOFT", "code": "A"}, {"level": "HARD", "code": "B"}])["can_approve_anyway"]


def test_failure_reasons_ranking(db, two_resumes, connected):
    from app.models import ApplicationEmail
    from app.services.sending import record_verification
    from app.services.verification_stats import failure_reasons
    app, e = _soft_fail(db, two_resumes)
    record_verification(db, e, verify_application_email(db, e, use_llm=False), application=app)
    db.commit()
    out = failure_reasons(db)
    assert out["emails_failed"] == 1 and out["reasons"][0]["reason"] == "Missing salutation"
    assert out["reasons"][0]["level"] == "SOFT"


def test_llm_reviewer_sees_the_whole_resume(db, two_resumes, connected, monkeypatch):
    """Regression: the reviewer was given no projects, so it flagged true statements as unsupported."""
    from app.services import llm
    from app.services.verifier import llm_review, VerificationReport
    app, e = _soft_fail(db, two_resumes)
    seen = {}
    monkeypatch.setattr(llm, "llm_configured", lambda: True)
    monkeypatch.setattr(llm, "complete_json", lambda system, user, **kw: seen.update(user=user, system=system) or {})
    resume = db.get(type(two_resumes[0]), app.resume_id)
    r = VerificationReport()
    llm_review(app.job, resume, e, r, None)   # match=None, as the verifier calls it
    prof = resume.profile
    assert prof.projects, "fixture resume should have projects"
    for p in prof.projects[:8]:
        assert p["name"] in seen["user"]
    assert "complete resume" in seen["system"]