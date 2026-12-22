"""Post-first classification, scope/fresher/city checks and credibility scoring (deterministic)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .. import taxonomy
from ...models import PostKind
from .extract import FREE_EMAIL_DOMAINS, URL_SHORTENERS, Extracted, host_of, is_ats_or_form

LISTING_HOSTS = ("naukri.com", "indeed.com", "glassdoor.", "foundit.in", "monster.", "timesjobs.com",
                 "shine.com", "linkedin.com/jobs", "instahyre.com", "hirist", "cutshort", "internshala.com",
                 "wellfound.com", "simplyhired", "ziprecruiter", "apna.co", "freshersworld.com")
ANNOUNCEMENT_HOSTS = ("linkedin.com/posts", "linkedin.com/feed/update", "x.com/", "twitter.com/", "reddit.com/r/")
DISCUSSION_RE = re.compile(r"\b(how\s+to\s+(?:get|crack|land)|tips\s+(?:for|to)|interview\s+(?:questions|prep)|"
                           r"resume\s+(?:review|advice|tips)|is\s+it\s+worth|should\s+i\b|career\s+advice|"
                           r"roadmap|layoffs?|job\s+market|why\s+(?:is|are)\s+\w+\s+hiring|hiring\s+(?:freeze|slowdown|trends?))\b", re.I)
SCAM_RE = re.compile(r"(registration\s+fee|security\s+deposit|pay\s+(?:₹|rs\.?|inr)?\s*\d+|processing\s+fee|"
                     r"training\s+fee|refundable\s+deposit|earn\s+(?:₹|rs\.?)?\s*\d+[,\d]*\s*(?:per|/)\s*(?:day|week)|"
                     r"work\s+from\s+home\s+earn|whatsapp\s+(?:only|us|me)|telegram|guaranteed\s+(?:job|placement)|"
                     r"no\s+interview|limited\s+seats)", re.I)
NONTECH = taxonomy.NONTECHNICAL_TERMS


@dataclass
class Classification:
    kind: str
    role_in_scope: bool
    fresher_suitable: bool | None
    in_target_city: bool | None
    active: bool | None
    suspicious: bool
    credibility: float
    reasons: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    reject: bool = False  # hard reject: do not create an opportunity


def classify_kind(url: str, text: str, ex: Extracted, source_name: str) -> str:
    low_url = url.lower()
    if source_name in ("company_site", "rss") and ex.hiring_language:
        return PostKind.ANNOUNCEMENT.value
    if any(h in low_url for h in LISTING_HOSTS):
        return PostKind.LISTING.value
    if not ex.hiring_language:
        return PostKind.IRRELEVANT.value
    if DISCUSSION_RE.search(text) and not (ex.application_email or ex.application_url) and not ex.job_title:
        return PostKind.DISCUSSION.value
    if any(h in low_url for h in ANNOUNCEMENT_HOSTS) or source_name in ("manual", "x", "reddit"):
        return PostKind.ANNOUNCEMENT.value
    # unknown host with hiring language and a concrete role
    return PostKind.ANNOUNCEMENT.value if ex.job_title else PostKind.DISCUSSION.value


def credibility(ex: Extracted, text: str, url: str, repetitive: bool = False) -> tuple[float, list[str], list[str]]:
    """Returns (score 0..1, positive/negative notes, review reasons)."""
    score, notes, review = 0.5, [], []
    if ex.company_name:
        score += 0.1
    else:
        score -= 0.1
        review.append("Company name could not be determined")
    if ex.application_email:
        dom = ex.application_email.split("@", 1)[1]
        if dom in FREE_EMAIL_DOMAINS:
            score -= 0.15
            review.append(f"Application email uses a free provider ({dom}), not a company domain")
        else:
            score += 0.15
            notes.append(f"Email on company-style domain {dom}")
            if ex.company_name:
                token = re.sub(r"[^a-z0-9]", "", ex.company_name.lower())
                dtoken = re.sub(r"[^a-z0-9]", "", dom.split(".")[0])
                if token and (dtoken in token or token in dtoken):
                    score += 0.1
                    notes.append("Email domain matches company name")
                else:
                    review.append(f"Email domain '{dom}' does not obviously match company '{ex.company_name}'")
    if ex.application_url:
        h = host_of(ex.application_url)
        if h in URL_SHORTENERS:
            score -= 0.2
            review.append("Application link is a URL shortener (destination hidden)")
        elif is_ats_or_form(ex.application_url):
            score += 0.05
            notes.append(f"Application link on known ATS/form host {h}")
        else:
            score += 0.05
    if SCAM_RE.search(text):
        score -= 0.5
        review.append("Post contains payment / scam-like language")
    if ex.injection_suspected:
        score -= 0.3
        review.append("Post contains text that looks like instructions to an AI system")
    if repetitive:
        score -= 0.2
        review.append("Suspiciously repetitive announcement")
    if "linkedin.com/posts" in url or "x.com/" in url:
        score += 0.05
    return max(0.0, min(1.0, round(score, 2))), notes, review


def classify(ex: Extracted, *, text: str, url: str, source_name: str, settings: dict, now: datetime | None = None,
             repetitive: bool = False) -> Classification:
    now = now or datetime.now(timezone.utc)
    kind = classify_kind(url, text, ex, source_name)
    reasons: list[str] = [f"kind={kind}"]
    review: list[str] = []

    # scope
    in_scope = ex.job_title is not None
    if in_scope and not settings.get("enable_nontechnical_roles"):
        low = f"{ex.job_title} {text[:300]}".lower()
        if any(re.search(rf"\b{re.escape(t)}\b", low) for t in NONTECH) and not ex.job_category:
            in_scope = False
            reasons.append("non-technical role excluded")
    if not in_scope:
        reasons.append("no in-scope role found")

    # fresher
    max_exp = float(settings.get("max_experience_years", 3.0))
    fresher = ex.fresher_eligible
    if ex.experience_min_years is not None and ex.experience_min_years > max_exp:
        fresher = False
        reasons.append(f"requires {ex.experience_min_years:g}+ yrs (> {max_exp:g})")
    elif fresher is False:
        reasons.append("experience requirement beyond fresher range")
    elif fresher is None:
        reasons.append("experience requirement unknown (kept, lower confidence)")
        review.append("Experience requirement not stated")

    # city
    enabled = settings.get("enabled_cities")
    in_city = None
    if ex.city:
        in_city = taxonomy.in_target_city(ex.city, enabled)
    elif ex.work_mode == "Remote":
        in_city = True
    if in_city is False:
        reasons.append(f"city {ex.city} outside target hubs")
    elif in_city is None:
        review.append("Location not stated")

    # active / freshness
    active = True
    if ex.published_at:
        age = now - ex.published_at
        if age > timedelta(days=30):
            active = False
            reasons.append("older than 30 days")
        elif age > timedelta(days=7):
            review.append("Older than 7 days")
    if re.search(r"\b(closed|no longer (?:accepting|hiring)|position (?:has been )?filled|applications? closed)\b", text, re.I):
        active = False
        reasons.append("post says position is closed")

    cred, notes, cred_review = credibility(ex, text, url, repetitive)
    reasons.extend(notes)
    review.extend(cred_review)
    suspicious = bool(SCAM_RE.search(text)) or cred < 0.3

    reject = (
        kind != PostKind.ANNOUNCEMENT.value
        or not in_scope
        or fresher is False
        or in_city is False
        or active is False
        or (suspicious and bool(SCAM_RE.search(text)))
    )
    return Classification(kind, in_scope, fresher, in_city, active, suspicious, cred, reasons, review, reject)
