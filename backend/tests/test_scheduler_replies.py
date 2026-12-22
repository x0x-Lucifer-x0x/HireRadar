from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.models import ApplicationEmail, EmailReply, JobPost, SchedulerRun
from app.services import scheduling
from app.services.common import get_all_settings, set_setting
from app.services.replies import classify_reply, record_reply
from app.workers.tasks import execute_discovery

IST = ZoneInfo("Asia/Kolkata")


def ist(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=IST)


def test_weekday_vs_weekend_slots(db):
    s = get_all_settings(db)
    wed = scheduling.slots_for_day(ist(2026, 12, 16, 9, 0), s)
    sun = scheduling.slots_for_day(ist(2026, 12, 20, 9, 0), s)
    assert [x.strftime("%H:%M") for x in wed] == ["08:30", "10:45", "13:30", "16:30", "19:30"]
    assert len(sun) < len(wed)


def test_due_slots_catches_up_missed_and_never_duplicates(db):
    now = ist(2026, 12, 16, 11, 0).astimezone(timezone.utc)  # Wed 11:00 IST
    due = scheduling.due_slots(db, now)
    assert [d.strftime("%H:%M") for d in due] == ["08:30", "10:45"]
    key = scheduling.slot_key(due[-1])
    assert scheduling.claim_run(db, key, "discovery", "scheduled") is not None
    assert scheduling.claim_run(db, key, "discovery", "scheduled") is None  # duplicate refused
    assert all(scheduling.slot_key(d) != key for d in scheduling.due_slots(db, now))


def test_future_slots_not_due_and_old_missed_slots_dropped(db):
    early = ist(2026, 12, 16, 8, 0).astimezone(timezone.utc)
    assert scheduling.due_slots(db, early) == []  # 08:30 is still in the future; yesterday's slots are too old
    late = ist(2026, 12, 16, 23, 30).astimezone(timezone.utc)
    assert scheduling.due_slots(db, late) == []  # 19:30 is 4h old: beyond the 3h catch-up window


def test_pause_resume(db):
    now = ist(2026, 12, 16, 11, 0).astimezone(timezone.utc)
    set_setting(db, "scheduler_paused", True); db.commit()
    assert scheduling.due_slots(db, now) == []
    set_setting(db, "scheduler_paused", False); db.commit()
    assert scheduling.due_slots(db, now)


def test_restart_recovery_marks_stale_runs(db):
    run = scheduling.claim_run(db, "discovery:2026-12-16T08:30", "discovery", "scheduled")
    run.started_at = datetime.now(timezone.utc) - timedelta(hours=2)
    db.commit()
    assert scheduling.recover_stale_runs(db) == 1
    db.refresh(run)
    assert run.status == "ABANDONED"


def test_execute_discovery_records_run_and_is_idempotent(db, monkeypatch):
    # With no providers configured, discovery must complete cleanly and report why nothing was searched.
    stats = execute_discovery(db, "discovery:2026-12-16T10:45", "scheduled")
    assert stats is not None and stats["posts_seen"] == 0
    assert stats["adapters"]["linkedin"]["skipped"].startswith("No search provider configured")
    run = db.query(SchedulerRun).one()
    assert run.status in ("SUCCESS", "PARTIAL") and run.finished_at
    assert execute_discovery(db, "discovery:2026-12-16T10:45", "scheduled") is None
    assert db.query(SchedulerRun).count() == 1


def test_adaptive_needs_two_weeks_of_real_data(db):
    assert scheduling.recalibrate(db)["adapted"] is False
    base = datetime(2026, 11, 1, tzinfo=timezone.utc)
    for i in range(60):  # 20 days, posts cluster at 11:00 and 16:00 IST
        hour_utc = 5 if i % 2 == 0 else 10  # 10:30/15:30 IST => hours 10 / 15
        t = base + timedelta(days=i // 3, hours=hour_utc, minutes=30)
        db.add(JobPost(job_title="AI Engineer", original_post_url=f"https://x.com/a/status/{i}",
                       canonical_url=f"https://x.com/a/status/{i}", source_name="x", content_fingerprint=str(i),
                       dedup_key=str(i), is_relevant=True, published_at=t, published_at_source="post"))
    # posts whose publish time is only approximate or unknown must be ignored
    db.add(JobPost(job_title="AI Engineer", original_post_url="https://x.com/a/status/999", canonical_url="u999",
                   source_name="x", content_fingerprint="999", dedup_key="999", is_relevant=True,
                   published_at=base, published_at_source="snippet_relative"))
    db.commit()
    a = scheduling.analyze_posting_patterns(db)
    assert a["sample_size"] == 60 and a["days_of_data"] >= 14
    out = scheduling.recalibrate(db)
    # Only two distinct peak hours exist -> not enough diversity to rewrite the schedule
    assert out["adapted"] is False


def test_reply_classification():
    assert classify_reply("Re: Application", "We would like to schedule an interview next week") == "INTERVIEW_INVITATION"
    assert classify_reply("Re: x", "Please complete the online coding test") == "ASSESSMENT_TEST"
    assert classify_reply("Re: x", "Thank you for applying. Unfortunately we are not moving forward") == "REJECTION"
    assert classify_reply("Re: x", "Could you share your updated resume and CGPA?") == "REQUEST_FOR_INFORMATION"
    assert classify_reply("Re: x", "ok") == "UNCLEAR"


def test_reply_matching_by_thread_and_headers(db, two_resumes):
    from tests.test_email_pipeline import make_app, connected  # noqa: F401
    app, _ = make_app(db)
    em = db.query(ApplicationEmail).one()
    em.status, em.gmail_thread_id, em.rfc_message_id, em.gmail_message_id = "SENT", "T1", "<abc@x>", "M0"
    app.status = "SENT"
    db.commit()
    r = record_reply(db, message_id="M1", thread_id="T1", in_reply_to=None, references=None,
                     from_addr="HR <careers@acmeai.com>", subject="Re: hello",
                     snippet="Let's schedule an interview", received_at=None)
    db.commit()
    assert r and r.classification == "INTERVIEW_INVITATION" and app.status == "REPLIED"
    assert record_reply(db, message_id="M1", thread_id="T1", in_reply_to=None, references=None,
                        from_addr="x", subject="s", snippet="dup", received_at=None) is None  # idempotent
    r2 = record_reply(db, message_id="M2", thread_id=None, in_reply_to="<abc@x>", references=None,
                      from_addr="careers@acmeai.com", subject="Re: hi", snippet="Thanks, received your CV.", received_at=None)
    assert r2 is not None
    assert record_reply(db, message_id="M3", thread_id="T1", in_reply_to=None, references=None,
                        from_addr="Mail Delivery Subsystem <mailer-daemon@google.com>", subject="Delivery Status Notification",
                        snippet="failed", received_at=None) is None
    assert record_reply(db, message_id="M4", thread_id="UNKNOWN", in_reply_to=None, references=None,
                        from_addr="spam@random.com", subject="Buy now", snippet="spam", received_at=None) is None
