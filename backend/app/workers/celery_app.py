from celery import Celery
from celery.schedules import crontab

from ..config import get_settings

s = get_settings()
celery_app = Celery("jobhunter", broker=s.redis_url, backend=s.redis_url,
                    include=["app.workers.tasks"])
celery_app.conf.update(
    timezone=s.timezone, enable_utc=True,
    task_acks_late=True, worker_prefetch_multiplier=1,   # conservative concurrency
    task_reject_on_worker_lost=True,
    broker_connection_retry_on_startup=True,
    task_time_limit=60 * 30,
    beat_schedule={
        # The tick runs every 5 minutes and consults the DB-backed schedule (adaptive, pausable). Slots that were
        # missed while the system was down are caught up; the unique run_key prevents duplicate execution.
        "scheduler-tick": {"task": "app.workers.tasks.scheduler_tick", "schedule": 300.0},
        "resume-scan": {"task": "app.workers.tasks.scan_resumes", "schedule": 120.0},
        "send-pass": {"task": "app.workers.tasks.send_pass", "schedule": 600.0},
        "reply-poll": {"task": "app.workers.tasks.poll_replies", "schedule": 900.0},
        "recalibrate": {"task": "app.workers.tasks.recalibrate_schedule", "schedule": crontab(hour=3, minute=0)},
        "retention": {"task": "app.workers.tasks.apply_retention", "schedule": crontab(hour=3, minute=30)},
    },
)
