"""Candidate profile (assets/profile/candidate_profile.json). Values come only from the user / their resume."""
from __future__ import annotations

import json
from typing import Any

from ..config import get_settings

TEMPLATE: dict[str, Any] = {
    "full_name": None, "email": None, "phone": None, "github_url": None, "linkedin_url": None,
    "portfolio_url": None, "graduation_year": None, "degree": None, "institution": None,
    "preferred_cities": [], "notes": "Fill in any fields you want used in applications. Null fields are never invented.",
}


def load_profile() -> dict[str, Any]:
    p = get_settings().profile_path
    if p.exists():
        try:
            return {**TEMPLATE, **json.loads(p.read_text(encoding="utf-8"))}
        except (OSError, json.JSONDecodeError):
            pass
    return dict(TEMPLATE)


def save_profile(data: dict[str, Any], db=None) -> dict[str, Any]:
    allowed = {k: data.get(k, TEMPLATE[k]) for k in TEMPLATE}
    p = get_settings().profile_path
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(allowed, indent=2)
    p.write_text(text, encoding="utf-8")
    if db is not None:  # keep a copy in the database so stateless runners can restore it
        from ..models import StoredFile
        import hashlib
        data = text.encode("utf-8")
        row = db.get(StoredFile, "profile")
        if row is None:
            db.add(StoredFile(key="profile", filename=p.name, content=data, sha256=hashlib.sha256(data).hexdigest()))
        else:
            row.content, row.sha256 = data, hashlib.sha256(data).hexdigest()
        db.commit()
    return allowed
