"""Evidence-based contact discovery. Never guesses addresses; never touches LinkedIn profiles.

Sources: (1) the hiring post itself, (2) the company's own public pages (robots.txt respected),
(3) Hunter domain search results that carry public source URLs.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from urllib.parse import urljoin

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import (
    Company, Contact, ContactSource, ContactVerification, EmailVerificationStatus, JobPost, SuppressionEntry,
)
from .discovery.adapters import html_to_text, robots_allows
from .discovery.extract import EMAIL_RE, FREE_EMAIL_DOMAINS, deobfuscate
from .discovery.http import request_with_backoff
from .email_validation import ROLE_PRIORITY, EmailCheck, domain_matches_company, verify_email

log = logging.getLogger(__name__)
CAREER_PATHS = ["/careers", "/contact", "/contact-us", "/about", "/jobs", "/join-us"]
RELEVANT_DESIGNATIONS = re.compile(r"hr|human resources|talent|recruit|hiring|people|engineering manager|head of eng|"
                                   r"cto|tech(?:nical)? lead|team lead", re.I)


@dataclass
class Candidate:
    email: str
    name: str | None
    designation: str | None
    source_url: str
    snippet: str | None
    discovery_source: str  # post / company_site / hunter
    evidence: dict


def role_rank(designation: str | None, email: str) -> int:
    local = email.split("@", 1)[0]
    for rx, rank in ROLE_PRIORITY:
        if rx.search(designation or "") or rx.search(local):
            return rank
    return 99


def verify_company_domain(db: Session, company: Company | None, domain: str | None) -> bool:
    """Independent check: the domain's own website names the company. DNS alone proves nothing about identity."""
    if not company or not domain or domain in FREE_EMAIL_DOMAINS:
        return False
    if company.domain_verified and company.domain == domain:
        return True
    try:
        url = f"https://{domain}/"
        if not robots_allows(url):
            return False
        r = request_with_backoff("GET", url, max_attempts=2)
        if r.status_code != 200:
            return False
        title, text = html_to_text(r.text)
        token = re.sub(r"[^a-z0-9]", "", re.sub(r"\b(pvt|private|ltd|limited|llp|inc)\b", "", company.name.lower()))
        hay = re.sub(r"[^a-z0-9]", "", (title + " " + text[:4000]).lower())
        ok = len(token) >= 3 and token in hay
        if ok:
            company.domain, company.domain_verified = domain, True
            company.website = url
        return ok
    except Exception:
        return False


def _company_page_candidates(domain: str) -> list[Candidate]:
    out: list[Candidate] = []
    base = f"https://{domain}"
    for path in CAREER_PATHS:
        url = urljoin(base, path)
        try:
            if not robots_allows(url):
                continue
            r = request_with_backoff("GET", url, max_attempts=2)
            if r.status_code != 200:
                continue
            _, text = html_to_text(r.text)
            for e in EMAIL_RE.findall(deobfuscate(text)):
                e = e.lower().strip(".,;:")
                if e.endswith("@" + domain) and not any(c.email == e for c in out):
                    out.append(Candidate(e, None, None, url, None, "company_site",
                                         {"published_on_company_site": True, "source_url": url}))
        except Exception:
            continue
    return out


def _hunter_candidates(domain: str) -> list[Candidate]:
    key = get_settings().hunter_api_key
    if not key:
        return []
    try:
        r = request_with_backoff("GET", "https://api.hunter.io/v2/domain-search",
                                 params={"domain": domain, "api_key": key, "limit": 10,
                                         "department": "hr,executive,it"})
        if r.status_code != 200:
            return []
        out = []
        for e in r.json().get("data", {}).get("emails", []):
            srcs = [s.get("uri") for s in e.get("sources", []) if s.get("uri")]
            if not srcs or not e.get("value"):
                continue  # no public evidence -> not usable
            name = " ".join(x for x in (e.get("first_name"), e.get("last_name")) if x) or None
            out.append(Candidate(e["value"].lower(), name, e.get("position"), srcs[0], None, "hunter",
                                 {"provider_source": True, "source_url": srcs[0]}))
        return out
    except Exception:
        return []


def _upsert_contact(db: Session, cand: Candidate, company: Company | None, company_name: str | None,
                    job: JobPost) -> Contact:
    c = db.scalar(select(Contact).where(Contact.email == cand.email))
    if c is None:
        local = cand.email.split("@", 1)[0]
        etype = "generic" if re.match(r"^(hr|careers?|jobs?|hiring|recruit\w*|talent|apply|info|contact)$", local, re.I) else "personal"
        c = Contact(email=cand.email, name=cand.name, designation=cand.designation, company_id=company.id if company else None,
                    company_name=company_name, email_type=etype, discovery_source=cand.discovery_source)
        db.add(c)
        db.flush()
    else:  # dedupe across opportunities: enrich, never duplicate
        c.name = c.name or cand.name
        c.designation = c.designation or cand.designation
    if not any(s.source_url == cand.source_url and s.job_id == job.id for s in c.sources):
        c.sources.append(ContactSource(job_id=job.id, source_url=cand.source_url, snippet=cand.snippet,
                                       discovery_source=cand.discovery_source))
    return c


def is_suppressed(db: Session, email: str) -> bool:
    dom = email.split("@", 1)[1]
    return db.scalar(select(SuppressionEntry.id).where(
        ((SuppressionEntry.kind == "email") & (SuppressionEntry.value == email.lower()))
        | ((SuppressionEntry.kind == "domain") & (SuppressionEntry.value == dom.lower())))) is not None


def discover_contacts(db: Session, job: JobPost, *, max_contacts: int, resolver=None, provider=None,
                      fetch_secondary: bool = True, require_provider: bool = False) -> list[tuple[Contact, EmailCheck]]:
    """Returns up to max_contacts (primary first) with their verification results, best-first."""
    kwargs = {}
    if resolver:
        kwargs["resolver"] = resolver
    if provider:
        kwargs["provider"] = provider
    company = job.company
    cands: list[Candidate] = []
    if job.application_email:
        cands.append(Candidate(job.application_email.lower(), None, None, job.original_post_url, None, "post",
                               {"in_post": True, "source_url": job.original_post_url}))
    domain = job.official_company_domain or (company.domain if company else None)
    domain_verified = False
    if domain and fetch_secondary:
        domain_verified = verify_company_domain(db, company, domain)
    if domain and domain_verified and fetch_secondary:
        for c in _company_page_candidates(domain) + _hunter_candidates(domain):
            if c.email not in {x.email for x in cands}:
                cands.append(c)

    results: list[tuple[Contact, EmailCheck]] = []
    seen: set[str] = set()
    for cand in cands:
        if cand.email in seen:
            continue
        seen.add(cand.email)
        # secondary contacts must have a relevant role/inbox, otherwise they are noise
        if cand.discovery_source != "post" and role_rank(cand.designation, cand.email) == 99:
            continue
        independent_domain = company.domain if (company and company.domain_verified) else None
        check = verify_email(cand.email, company_name=job.company_name, company_domain=independent_domain,
                             evidence=cand.evidence, designation=cand.designation,
                             require_provider=require_provider, **kwargs)
        contact = _upsert_contact(db, cand, company, job.company_name, job)
        contact.verification_status = check.status
        contact.confidence_score = check.confidence
        db.add(ContactVerification(contact_id=contact.id, status=check.status, layers=check.layers,
                                   company_associated=check.company_associated, provider=check.provider))
        if is_suppressed(db, cand.email):
            check.status = EmailVerificationStatus.UNSUPPORTED_DOMAIN.value
            check.notes.append("On the suppression / do-not-contact list")
            contact.verification_status = check.status
        results.append((contact, check))

    # primary (explicit application address) always first, then by role relevance and confidence
    def sort_key(item):
        contact, chk = item
        is_primary = contact.email == (job.application_email or "").lower()
        return (0 if is_primary else 1, role_rank(contact.designation, contact.email), -(chk.confidence or 0))

    results.sort(key=sort_key)
    primary_email = (job.application_email or "").lower()
    # secondary recipients are only used when independently VERIFIED; weaker ones stay stored but unused
    usable = [r for r in results if r[0].email == primary_email or r[1].status == EmailVerificationStatus.VERIFIED.value]
    return usable[:max_contacts]
