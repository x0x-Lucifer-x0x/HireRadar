import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security import issue_token
from tests.conftest import AI_RESUME
from tests.test_discovery import EMAIL_POST, LINK_POST, NOW

client = TestClient(app)
H = {"Authorization": f"Bearer {issue_token()}"}


def test_auth_required_everywhere_except_login_and_health():
    for path in ("/api/v1/dashboard", "/api/v1/jobs", "/api/v1/resumes", "/api/v1/settings", "/api/v1/applications",
                 "/api/v1/analytics", "/api/v1/scheduler", "/api/v1/contacts"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.json()["error"]["code"] == "unauthorized"
    assert client.get("/api/v1/jobs", headers={"Authorization": "Bearer garbage"}).status_code == 401
    assert client.get("/health").status_code == 200


def test_login():
    assert client.post("/api/v1/auth/login", json={"password": "wrong"}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"password": "test-password"})
    assert r.status_code == 200 and r.json()["token"]
    assert client.get("/api/v1/dashboard", headers={"Authorization": f"Bearer {r.json()['token']}"}).status_code == 200


def test_expired_token_rejected():
    from app.security import verify_token
    assert not verify_token(issue_token(now=1_000_000.0))


def test_dashboard_empty_is_real_zero_not_fake_data():
    d = client.get("/api/v1/dashboard", headers=H).json()
    assert d["kpis"]["relevant_opportunities"] == 0 and d["kpis"]["email_applications_sent"] == 0
    assert d["recent_sent"] == [] and d["needs_attention"] == []
    a = client.get("/api/v1/analytics", headers=H).json()
    assert a["total_posts_discovered"] == 0 and a["reply_rate"] is None and a["invalid_email_rate"] is None


def test_resume_upload_validation_and_flow():
    r = client.post("/api/v1/resumes/upload", headers=H, files={"file": ("cv.txt", AI_RESUME.encode(), "text/plain")})
    assert r.status_code == 201 and r.json()["index_status"] == "INDEXED"
    rid = r.json()["id"]
    bad = client.post("/api/v1/resumes/upload", headers=H, files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "invalid_upload"
    assert client.patch(f"/api/v1/resumes/{rid}", headers=H, json={"manual_tags": ["My Tag"]}).json()["tags"] == ["My Tag"]
    assert client.patch(f"/api/v1/resumes/{rid}", headers=H, json={"enabled_for_automation": False}).json()["enabled_for_automation"] is False
    d = client.get(f"/api/v1/resumes/{rid}", headers=H).json()
    assert d["raw_text"].startswith("Alex Tester")


def test_settings_validation_and_auto_send_guard():
    r = client.put("/api/v1/settings", headers=H, json={"values": {"daily_send_limit": -1, "auto_send_enabled": True}})
    assert r.status_code == 422 and set(r.json()["error"]["fields"]) == {"daily_send_limit", "auto_send_enabled"}
    ok = client.put("/api/v1/settings", headers=H, json={"values": {"daily_send_limit": 3, "weekday_schedule": ["09:00"]}})
    assert ok.status_code == 200 and ok.json()["settings"]["daily_send_limit"] == 3
    assert client.put("/api/v1/settings", headers=H, json={"values": {"weekday_schedule": ["25:99"]}}).status_code == 422
    # enabling auto-send without Gmail / resume / confirmation is refused
    r = client.post("/api/v1/settings/auto-send", headers=H, json={"enable": True, "confirm": ""})
    assert r.status_code == 409
    assert client.get("/api/v1/settings", headers=H).json()["settings"]["auto_send_enabled"] is False


def test_providers_report_unconfigured_without_crashing():
    s = client.get("/api/v1/settings", headers=H).json()
    prov = {p["name"]: p for p in s["providers"]}
    assert prov["serper"]["configured"] is False and prov["serper"]["missing"] == ["SERPER_API_KEY"]
    assert prov["gmail_oauth"]["configured"] is False


def test_import_and_application_endpoints(db, two_resumes):
    r = client.post("/api/v1/jobs/import", headers=H, json={"url": EMAIL_POST.url, "text": EMAIL_POST.text,
                                                            "title": EMAIL_POST.title})
    assert r.status_code == 200 and r.json()["status"] in ("saved_relevant", "saved_review")
    r2 = client.post("/api/v1/jobs/import", headers=H, json={"url": LINK_POST.url, "text": LINK_POST.text})
    assert r2.status_code == 200
    emails = client.get("/api/v1/applications?method=EMAIL", headers=H).json()
    links = client.get("/api/v1/applications?method=LINK", headers=H).json()
    assert emails["total"] == 1 and links["total"] == 1  # never mixed
    assert links["items"][0]["job"]["application_url"].startswith("https://jobs.lever.co")
    aid = links["items"][0]["id"]
    # link application lifecycle
    p = client.patch(f"/api/v1/applications/{aid}", headers=H, json={"status": "APPLIED", "notes": "applied via site"})
    assert p.json()["status"] == "APPLIED" and p.json()["applied_at"] and p.json()["notes"] == "applied via site"
    # an email application cannot be marked applied manually
    eid = emails["items"][0]["id"]
    assert client.patch(f"/api/v1/applications/{eid}", headers=H, json={"status": "APPLIED"}).status_code == 409
    # sending without Gmail is refused by policy; nothing is marked SENT
    s = client.post(f"/api/v1/applications/{eid}/send", headers=H)
    assert s.status_code in (200, 409)
    assert client.get(f"/api/v1/applications/{eid}", headers=H).json()["status"] != "SENT"
    # duplicate import is detected
    assert client.post("/api/v1/jobs/import", headers=H, json={"url": EMAIL_POST.url, "text": EMAIL_POST.text}).json()["status"] == "duplicate"
    assert client.get("/api/v1/applications/9999", headers=H).status_code == 404
    jobs = client.get("/api/v1/jobs?city=Pune&q=Acme", headers=H).json()
    assert jobs["total"] == 1 and jobs["pages"] == 1


def test_scheduler_endpoints():
    assert client.post("/api/v1/scheduler/pause", headers=H).json()["paused"] is True
    assert client.get("/api/v1/scheduler", headers=H).json()["paused"] is True
    assert client.post("/api/v1/scheduler/resume", headers=H).json()["paused"] is False


def test_suppression_crud():
    assert client.post("/api/v1/suppression", headers=H, json={"kind": "domain", "value": "Bad.COM"}).status_code == 201
    assert client.post("/api/v1/suppression", headers=H, json={"kind": "domain", "value": "bad.com"}).status_code == 409
    items = client.get("/api/v1/suppression", headers=H).json()["items"]
    assert items[0]["value"] == "bad.com"
    assert client.delete(f"/api/v1/suppression/{items[0]['id']}", headers=H).status_code == 204


def test_gmail_callback_rejects_bad_state():
    r = client.get("/api/v1/gmail/callback?code=x&state=forged")
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_state"
    assert client.get("/api/v1/gmail/connect", headers=H).status_code == 503  # not configured: clear message, no crash
