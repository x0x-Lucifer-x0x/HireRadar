"""Run discovery slots and follow-up work without Celery/Redis. Used by the Celery tasks AND by the one-shot CLI
(`python -m app.cli run`) that GitHub Actions calls."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select

from ..models import Application, ApplicationStatus
from . import scheduling
from .application_flow import prepare_email_application, send_ready_applications
from .common import get_all_settings
from .discovery.pipeline import run_discovery

log = logging.getLogger(__name__)


def execute_discovery(db, run_key: str, trigger: str, adapters: list[str] | None = None) -> dict | None:
    """Claim -> run -> prepare emails -> record. Returns stats, or None if the run was already claimed."""
    run = scheduling.claim_run(db, run_key, "discovery", trigger)
    if run is None:
        return None
    try:
        stats = run_discovery(db, run, adapters=adapters, query_offset=scheduling.query_offset_for(db, run_key))
        prepared = 0
        apps = db.scalars(select(Application).where(Application.method == "EMAIL",
                                                    Application.status == ApplicationStatus.MATCHED.value)).all()
        for app in apps:
            try:
                prepare_email_application(db, app)
                prepared += 1
            except Exception:
                log.exception("prepare failed for application %s", app.id)
                db.rollback()
        stats["emails_prepared"] = prepared
        scheduling.finish_run(db, run, "SUCCESS" if not stats["errors"] else "PARTIAL", stats)
        return stats
    except Exception as exc:
        db.rollback()
        scheduling.finish_run(db, run, "FAILED", error=f"{type(exc).__name__}: {exc}")
        raise


def run_due_slots(db) -> dict:
    """Run every scheduled slot that is due (collapsing several missed ones into the latest)."""
    scheduling.recover_stale_runs(db)
    ran = []
    now = datetime.now(timezone.utc)
    slots = scheduling.due_slots(db, now)
    for i, slot in enumerate(slots):
        trigger = "scheduled" if (now - slot.astimezone(timezone.utc)).total_seconds() < 600 else "catchup"
        if i < len(slots) - 1:
            run = scheduling.claim_run(db, scheduling.slot_key(slot), "discovery", "catchup")
            if run:
                scheduling.finish_run(db, run, "SKIPPED", {"reason": "superseded by a later catch-up slot"})
            continue
        stats = execute_discovery(db, scheduling.slot_key(slot), trigger)
        if stats is not None:
            ran.append(scheduling.slot_key(slot))
    return {"ran": ran}


def run_cycle(db, *, force: bool = False) -> dict:
    """One full stateless pass: restore files -> due discovery slots -> send pass -> reply poll -> daily upkeep.
    Safe to call as often as you like: run keys prevent duplicate slots and the send policy enforces all caps."""
    from .restore import restore_files
    from .retention import apply_retention
    out: dict = {"restore": restore_files(db)}
    if force:
        key = f"manual:{datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')}"
        out["discovery"] = {"manual": execute_discovery(db, key, "manual") or {}}
    else:
        out["discovery"] = run_due_slots(db)
    out["send"] = send_ready_applications(db)
    if get_all_settings(db)["reply_tracking_enabled"]:
        from .replies import poll_gmail_replies
        try:
            out["replies"] = poll_gmail_replies(db)
        except Exception as exc:  # reply polling must never fail the whole run
            log.exception("reply polling failed")
            out["replies"] = {"error": type(exc).__name__}
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    maint = scheduling.claim_run(db, f"maintenance:{day}", "maintenance", "scheduled")
    if maint is not None:
        scheduling.recalibrate(db)
        apply_retention(db)
        scheduling.finish_run(db, maint, "SUCCESS", {})
        out["maintenance"] = "done"
    return out
