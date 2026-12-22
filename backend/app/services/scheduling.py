"""Schedule logic independent of Celery so it is unit-testable: slot computation, missed-run catch-up,
duplicate prevention (unique run_key), pause/resume, adaptive window recalibration."""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import JobPost, SchedulerRun
from .common import audit, get_all_settings, set_setting

log = logging.getLogger(__name__)
CATCHUP_WINDOW = timedelta(hours=3)      # a missed slot is still run if we are within this of it
MIN_ADAPT_DAYS = 14
STALE_RUN_AFTER = timedelta(minutes=45)  # RUNNING rows older than this belong to a crashed worker


def tz() -> ZoneInfo:
    return ZoneInfo(get_settings().timezone)


def _parse(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


def slots_for_day(day: datetime, settings: dict) -> list[datetime]:
    local = day.astimezone(tz())
    key = "weekend_schedule" if local.weekday() >= 5 else "weekday_schedule"
    return [datetime.combine(local.date(), _parse(t), tzinfo=tz()) for t in sorted(settings[key])]


def slot_key(slot: datetime, kind: str = "discovery") -> str:
    return f"{kind}:{slot.astimezone(tz()).strftime('%Y-%m-%dT%H:%M')}"


def due_slots(db: Session, now: datetime | None = None) -> list[datetime]:
    """Slots at or before now (within the catch-up window) that have no run recorded yet."""
    now = (now or datetime.now(timezone.utc)).astimezone(tz())
    s = get_all_settings(db)
    if s["scheduler_paused"]:
        return []
    out = []
    for day in (now - timedelta(days=1), now):
        for slot in slots_for_day(day, s):
            if slot <= now and now - slot <= CATCHUP_WINDOW:
                if db.scalar(select(SchedulerRun.id).where(SchedulerRun.run_key == slot_key(slot))) is None:
                    out.append(slot)
    return sorted(out)


def claim_run(db: Session, run_key: str, kind: str, trigger: str) -> SchedulerRun | None:
    """Atomically claim a run. Returns None if another worker/process already has it (no duplicates)."""
    run = SchedulerRun(run_key=run_key, kind=kind, trigger=trigger, status="RUNNING")
    db.add(run)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return None
    return run


def recover_stale_runs(db: Session, now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    n = 0
    for r in db.scalars(select(SchedulerRun).where(SchedulerRun.status == "RUNNING")).all():
        started = r.started_at if r.started_at.tzinfo else r.started_at.replace(tzinfo=timezone.utc)
        if now - started > STALE_RUN_AFTER:
            r.status, r.finished_at, r.error = "ABANDONED", now, "worker stopped before finishing (restart recovery)"
            n += 1
    db.commit()
    return n


def finish_run(db: Session, run: SchedulerRun, status: str, stats: dict | None = None, error: str | None = None) -> None:
    run.status, run.stats, run.error = status, stats, error
    run.finished_at = datetime.now(timezone.utc)
    audit(db, f"scheduler.{status.lower()}", "scheduler_run", run.id, {"key": run.run_key})
    db.commit()


def query_offset_for(db: Session, run_key: str) -> int:
    return db.query(SchedulerRun).filter(SchedulerRun.kind == "discovery").count()


# ---------------------------------------------------------------- adaptive scheduling
def analyze_posting_patterns(db: Session) -> dict:
    """Uses ONLY real publication timestamps (published_at_source == 'post'). Never the index/discovery time."""
    rows = db.execute(select(JobPost.published_at, JobPost.job_category).where(
        JobPost.is_relevant.is_(True), JobPost.published_at.is_not(None), JobPost.published_at_source == "post")).all()
    if not rows:
        return {"days_of_data": 0, "sample_size": 0, "by_weekday": {}, "by_hour": {}, "by_category_hour": {}}
    local = [(p.replace(tzinfo=p.tzinfo or timezone.utc).astimezone(tz()), c) for p, c in rows]
    span = (max(l[0] for l in local) - min(l[0] for l in local)).days + 1
    by_wd = Counter(l[0].weekday() for l in local)
    by_hr = Counter(l[0].hour for l in local)
    cat_hr: dict[str, Counter] = {}
    for dt, cat in local:
        cat_hr.setdefault(cat or "Unknown", Counter())[dt.hour] += 1
    return {"days_of_data": span, "sample_size": len(local),
            "by_weekday": {int(k): v for k, v in by_wd.items()},
            "by_hour": {int(k): v for k, v in sorted(by_hr.items())},
            "by_category_hour": {c: {int(h): n for h, n in cnt.items()} for c, cnt in cat_hr.items()}}


def propose_schedule(analysis: dict, current: list[str], max_slots: int = 5) -> list[str] | None:
    """Pick the busiest hours, scheduling the run ~45 minutes after the hour (posts then get indexed).
    Returns None when there is not enough data, so the initial schedule stays in force."""
    if analysis["days_of_data"] < MIN_ADAPT_DAYS or analysis["sample_size"] < 30:
        return None
    hours = sorted(analysis["by_hour"].items(), key=lambda kv: -kv[1])
    chosen: list[int] = []
    for h, _ in hours:
        run_h = (h + 1) % 24  # index lag: search the hour after peak posting
        if 7 <= run_h <= 21 and all(abs(run_h - c) >= 2 for c in chosen):
            chosen.append(run_h)
        if len(chosen) == max_slots:
            break
    if len(chosen) < 3:
        return None
    new = sorted(f"{h:02d}:{15:02d}" for h in chosen)
    # keep one exploration slot from the current schedule so the system keeps testing other windows
    explore = next((t for t in current if int(t.split(":")[0]) not in {int(n.split(":")[0]) for n in new}), None)
    if explore and len(new) >= max_slots:
        new[-1] = explore
    return sorted(set(new))


def recalibrate(db: Session) -> dict:
    s = get_all_settings(db)
    analysis = analyze_posting_patterns(db)
    out = {"adapted": False, "analysis_days": analysis["days_of_data"], "sample_size": analysis["sample_size"]}
    if not s.get("adaptive_scheduling_enabled"):
        out["reason"] = "adaptive scheduling disabled"
        return out
    new = propose_schedule(analysis, s["weekday_schedule"])
    if new is None:
        out["reason"] = f"need >= {MIN_ADAPT_DAYS} days and 30 posts with real publish times"
        return out
    if new != sorted(s["weekday_schedule"]):
        set_setting(db, "weekday_schedule", new, actor="system")
        out.update(adapted=True, new_schedule=new)
        db.commit()
    return out
