from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.models import Application, JobPost
from app.security import issue_token

client = TestClient(app)
H = {"Authorization": f"Bearer {issue_token()}"}
NOW = datetime.now(timezone.utc)


def _add(db, n, *, method="EMAIL", status="MATCHED", found_min_ago=0, published_days_ago=None, **app_kw):
    job = JobPost(company_name=f"Co{n}", job_title=f"Role{n}", source_name="web_search",
                  original_post_url=f"https://example.com/{n}", canonical_url=f"https://example.com/{n}",
                  content_fingerprint=f"fp{n}", dedup_key=f"dk{n}", raw_text="x", is_relevant=True,
                  discovered_at=NOW - timedelta(minutes=found_min_ago),
                  published_at=None if published_days_ago is None else NOW - timedelta(days=published_days_ago))
    db.add(job); db.flush()
    db.add(Application(job_id=job.id, method=method, status=status, **app_kw))
    db.commit()
    return job


def test_newest_found_first_not_newest_posted(db):
    _add(db, 1, found_min_ago=60, published_days_ago=0)      # posted today, found an hour ago
    _add(db, 2, found_min_ago=1, published_days_ago=30)      # posted a month ago, found a minute ago
    _add(db, 3, found_min_ago=10, published_days_ago=None)   # posting date unknown
    items = client.get("/api/v1/applications", headers=H).json()["items"]
    assert [i["job"]["company_name"] for i in items] == ["Co2", "Co3", "Co1"]
    assert all(i["found_at"] for i in items)


def test_applied_jobs_never_sit_in_active_tab(db):
    _add(db, 1, status="SENT", found_min_ago=1)
    _add(db, 2, status="NOT_INTERESTED", method="LINK", found_min_ago=2)
    _add(db, 3, status="REVIEW_REQUIRED", found_min_ago=50)
    _add(db, 4, status="SEND_FAILED", found_min_ago=60)  # needs a person: stays active
    active = client.get("/api/v1/applications", headers=H).json()
    assert {i["job"]["company_name"] for i in active["items"]} == {"Co3", "Co4"}
    applied = client.get("/api/v1/applications?tab=applied", headers=H).json()
    assert {i["job"]["company_name"] for i in applied["items"]} == {"Co1", "Co2"}
    assert client.get("/api/v1/applications?tab=bogus", headers=H).status_code == 422


def test_counts_match_lists_and_dashboard(db):
    for i, (m, s) in enumerate([("EMAIL", "MATCHED"), ("EMAIL", "REVIEW_REQUIRED"), ("EMAIL", "SENT"),
                                ("LINK", "NEW"), ("LINK", "APPLIED"), ("LINK", "SAVED")]):
        _add(db, i, method=m, status=s, found_min_ago=i)
    c = client.get("/api/v1/applications/counts", headers=H).json()
    assert c["email"] == {"active": 2, "applied": 1, "needs_review": 1, "found_today": c["email"]["found_today"]}
    assert (c["link"]["active"], c["link"]["applied"]) == (2, 1)
    for method, key in (("EMAIL", "email"), ("LINK", "link")):
        for tab in ("active", "applied"):
            r = client.get(f"/api/v1/applications?method={method}&tab={tab}", headers=H).json()
            assert r["total"] == c[key][tab], (method, tab)
    k = client.get("/api/v1/dashboard", headers=H).json()["kpis"]
    assert k["needs_review"] == c["needs_review"] and k["external_pending"] == c["link"]["active"]


def test_one_row_per_job_and_paging_is_stable(db):
    for i in range(45):
        _add(db, i, found_min_ago=i)
    seen = []
    for p in (1, 2, 3):
        r = client.get(f"/api/v1/applications?page={p}&page_size=20", headers=H).json()
        seen += [i["id"] for i in r["items"]]
    assert len(seen) == 45 and len(set(seen)) == 45
    assert r["total"] == 45 and r["pages"] == 3


# ---- task 5: dashboard = today, analytics = totals + period switch
def test_dashboard_today_vs_analytics_periods(db):
    from app.models import ApplicationEmail
    today = _add(db, 1, found_min_ago=5)
    _add(db, 2, found_min_ago=60 * 24 * 3)      # 3 days ago
    _add(db, 3, found_min_ago=60 * 24 * 20)     # 20 days ago
    _add(db, 4, found_min_ago=60 * 24 * 200)    # 200 days ago
    old = db.query(Application).filter(Application.job_id == today.id).one()
    db.add(ApplicationEmail(application_id=old.id, recipient_email="a@b.co", subject="s", body="b", status="SENT",
                            sent_at=NOW - timedelta(minutes=1)))
    db.commit()

    k = client.get("/api/v1/dashboard", headers=H).json()["kpis"]
    assert (k["today_posts_found"], k["today_relevant"], k["today_new_jobs"]) == (1, 1, 1)
    assert k["today_drafts_prepared"] == 1 and k["today_emails_sent"] == 1

    got = {p: client.get(f"/api/v1/analytics?period={p}", headers=H).json()["total_posts_discovered"]
           for p in ("day", "week", "month", "year", "all")}
    assert got == {"day": 1, "week": 2, "month": 3, "year": 4, "all": 4}
    d = client.get("/api/v1/analytics?period=day", headers=H).json()
    assert d["applications_sent"] == 1 and d["activity"]["emails_sent"] == 1
    assert client.get("/api/v1/analytics?period=week", headers=H).json()["applications_sent"] == 1
    assert client.get("/api/v1/analytics?period=nope", headers=H).status_code == 422
