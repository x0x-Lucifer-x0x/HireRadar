"""Restore user files from the database on a fresh machine (e.g. a GitHub Actions runner).

Only fills in what is missing; never overwrites an existing local file and never touches original resumes.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import Application, ApplicationEmail, ResumeFile, StoredFile
from .resume_engine import ensure_local

TERMINAL = ("SENT", "SENDING")


def restore_files(db: Session) -> dict:
    out = {"resumes_restored": 0, "profile_restored": False, "attachments_repointed": 0}
    p = get_settings().profile_path
    blob = db.get(StoredFile, "profile")
    if blob is not None and not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(blob.content)
        out["profile_restored"] = True

    for r in db.scalars(select(ResumeFile).where(ResumeFile.enabled_for_automation.is_(True))).all():
        if not Path(r.path).is_file() and ensure_local(r) is not None:
            out["resumes_restored"] += 1

    # Drafts prepared on another machine point at that machine's path. Re-point them to the restored copy, but only
    # when the bytes are identical to what was verified (hash match).
    for em in db.scalars(select(ApplicationEmail).where(ApplicationEmail.status.notin_(TERMINAL))).all():
        if not em.attachment_path or Path(em.attachment_path).is_file():
            continue
        app = db.get(Application, em.application_id)
        resume = db.get(ResumeFile, app.resume_id) if app and app.resume_id else None
        local = ensure_local(resume) if resume else None
        if local and hashlib.sha256(local.read_bytes()).hexdigest() == em.attachment_hash:
            em.attachment_path = str(local)
            out["attachments_repointed"] += 1
    db.commit()
    return out
