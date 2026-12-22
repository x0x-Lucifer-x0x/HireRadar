"""Canonical URLs, content fingerprints and duplicate / repost detection."""
from __future__ import annotations

import hashlib
import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import JobPost

TRACKING_PARAMS = {"utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "rcm", "trk",
                   "trkinfo", "ref", "refid", "fbclid", "gclid", "si", "s", "t", "mc_cid", "mc_eid", "source"}


def canonical_url(url: str) -> str:
    p = urlparse(url.strip())
    host = (p.hostname or "").lower().removeprefix("www.").removeprefix("m.")
    if host in ("twitter.com", "mobile.twitter.com"):
        host = "x.com"
    path = re.sub(r"/+$", "", p.path) or "/"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query) if k.lower() not in TRACKING_PARAMS))
    if host.endswith("linkedin.com"):
        query = ""  # activity id lives in the path
    return urlunparse(("https", host, path, "", query, ""))


def source_post_id(url: str) -> str | None:
    m = re.search(r"activity[-:](\d{10,})", url) or re.search(r"ugcPost[-:](\d{10,})", url) \
        or re.search(r"/status/(\d+)", url) or re.search(r"/comments/([a-z0-9]+)/", url)
    return m.group(1) if m else None


def normalize_title(title: str | None) -> str:
    t = (title or "").lower()
    t = re.sub(r"\b(sr|senior|jr|junior)\.?\b", "", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def normalize_company(name: str | None) -> str:
    n = (name or "").lower()
    n = re.sub(r"\b(pvt|private|ltd|limited|llp|inc|technologies|technology|solutions|labs|software|systems)\b\.?", "", n)
    return re.sub(r"[^a-z0-9]+", "", n)


def content_fingerprint(text: str) -> str:
    toks = re.findall(r"[a-z0-9]+", text.lower())
    return hashlib.sha256(" ".join(toks[:120]).encode()).hexdigest()


def dedup_key(company: str | None, title: str | None, city: str | None) -> str:
    return hashlib.sha256(f"{normalize_company(company)}|{normalize_title(title)}|{(city or '').lower()}".encode()).hexdigest()


def find_duplicate(db: Session, *, canonical: str, src_id: str | None, source_name: str,
                   fingerprint: str, key: str, has_company_and_title: bool) -> tuple[JobPost | None, str | None]:
    """Returns (existing, reason). Reasons: 'url', 'source_id', 'fingerprint', 'repost'."""
    row = db.scalar(select(JobPost).where(JobPost.canonical_url == canonical))
    if row:
        return row, "url"
    if src_id:
        row = db.scalar(select(JobPost).where(JobPost.source_name == source_name, JobPost.source_post_id == src_id))
        if row:
            return row, "source_id"
    row = db.scalar(select(JobPost).where(JobPost.content_fingerprint == fingerprint).order_by(JobPost.id))
    if row:
        return row, "fingerprint"
    if has_company_and_title:
        row = db.scalar(select(JobPost).where(JobPost.dedup_key == key, JobPost.repost_of_id.is_(None)).order_by(JobPost.id))
        if row:
            return row, "repost"
    return None, None
