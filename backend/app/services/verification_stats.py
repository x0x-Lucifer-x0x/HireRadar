"""Which verification problems happen most? Reads the latest report of every email and ranks the reasons."""
from __future__ import annotations

import re
from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import EmailVerificationReport
from .verification_messages import classify_legacy


def _normalise(text: str) -> str:
    t = text.removeprefix("CRITICAL: ")
    t = re.sub(r"[\w.+-]+@[\w-]+(\.[\w-]+)+", "<email>", t)
    t = re.sub(r"'[^']{1,60}'", "'…'", t)
    t = re.sub(r"\d+(\.\d+)?", "N", t)
    return t.strip()


def failure_reasons(db: Session) -> dict:
    latest = select(func.max(EmailVerificationReport.id)).group_by(EmailVerificationReport.application_email_id)
    # only the columns that exist before migration 0005, so this works on an un-migrated database too
    reps = db.execute(select(EmailVerificationReport.verification_status, EmailVerificationReport.errors)
                      .where(EmailVerificationReport.id.in_(latest))).all()
    errors: Counter = Counter()
    level: dict[str, str] = {}
    failed = 0
    for status, errs in reps:
        if status == "PASSED":
            continue
        failed += 1
        seen = set()
        for text in errs or []:
            key = _normalise(text)
            if key in seen:
                continue
            seen.add(key)
            errors[key] += 1
            level.setdefault(key, classify_legacy(text)[1])
    return {"emails_checked": len(reps), "emails_failed": failed,
            "reasons": [{"reason": k, "emails": n, "level": level[k]} for k, n in errors.most_common(30)]}
