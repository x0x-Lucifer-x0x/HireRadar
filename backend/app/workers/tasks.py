"""Celery tasks. Thin wrappers: all logic lives in services so it is testable without a broker."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ..db import SessionLocal
from ..models import Application, ApplicationStatus
from ..services import scheduling
from ..services.application_flow import prepare_email_application, send_ready_applications
from ..services.common import get_all_settings
from ..services.discovery.pipeline import run_discovery
from ..services.resume_engine import scan_resume_directory
from .celery_app import celery_app

log = logging.getLogger(__name__)


from ..services.runner import execute_discovery, run_due_slots  # noqa: E402,F401


@celery_app.task(name="app.workers.tasks.scheduler_tick")
def scheduler_tick() -> dict:
    db = SessionLocal()
    try:
        return run_due_slots(db)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.run_manual_discovery")
def run_manual_discovery(adapters: list[str] | None = None) -> dict:
    db = SessionLocal()
    try:
        key = f"manual:{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')}"
        return execute_discovery(db, key, "manual", adapters) or {}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.scan_resumes")
def scan_resumes() -> dict:
    db = SessionLocal()
    try:
        return scan_resume_directory(db)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.prepare_application")
def prepare_application(application_id: int) -> dict:
    db = SessionLocal()
    try:
        app = db.get(Application, application_id)
        return prepare_email_application(db, app) if app else {"error": "not found"}
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.send_pass")
def send_pass() -> dict:
    db = SessionLocal()
    try:
        return send_ready_applications(db)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.poll_replies")
def poll_replies() -> dict:
    from ..services.replies import poll_gmail_replies
    db = SessionLocal()
    try:
        if not get_all_settings(db)["reply_tracking_enabled"]:
            return {"skipped": "reply tracking disabled"}
        return poll_gmail_replies(db)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.recalibrate_schedule")
def recalibrate_schedule() -> dict:
    db = SessionLocal()
    try:
        return scheduling.recalibrate(db)
    finally:
        db.close()


@celery_app.task(name="app.workers.tasks.apply_retention")
def apply_retention() -> dict:
    from ..services.retention import apply_retention as run
    db = SessionLocal()
    try:
        return run(db)
    finally:
        db.close()
