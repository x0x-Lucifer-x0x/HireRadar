"""Heuristic structured extraction. Never invents data: anything not found stays None.

Text is treated purely as data; nothing in it is ever interpreted as an instruction.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from .. import taxonomy

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
URL_RE = re.compile(r"https?://[^\s<>\")\]]+", re.I)
OBFUSCATED_AT = re.compile(r"\s*[\[\(\{]\s*at\s*[\]\)\}]\s*", re.I)
OBFUSCATED_DOT = re.compile(r"\s*[\[\(\{]\s*dot\s*[\]\)\}]\s*", re.I)

ATS_DOMAINS = (
    "lever.co", "greenhouse.io", "workable.com", "ashbyhq.com", "smartrecruiters.com", "myworkdayjobs.com",
    "bamboohr.com", "zohorecruit.com", "zoho.com", "recruitee.com", "freshteam.com", "keka.com",
    "darwinbox.in", "darwinbox.com", "icims.com", "jobvite.com", "breezy.hr", "teamtailor.com",
    "forms.gle", "docs.google.com/forms", "typeform.com", "tally.so", "airtable.com", "notion.site",
    "wellfound.com", "instahyre.com", "internshala.com", "naukri.com", "hirist.tech", "cutshort.io",
)
FREE_EMAIL_DOMAINS = {"gmail.com", "yahoo.com", "yahoo.in", "outlook.com", "hotmail.com", "rediffmail.com",
                      "proton.me", "protonmail.com", "icloud.com", "live.com"}
URL_SHORTENERS = {"bit.ly", "tinyurl.com", "t.co", "goo.gl", "rb.gy", "cutt.ly", "lnkd.in", "shorturl.at", "is.gd"}
SOCIAL_DOMAINS = ("linkedin.com", "x.com", "twitter.com", "facebook.com", "instagram.com", "reddit.com", "youtube.com")

HIRING_RE = re.compile(
    r"\b(we(?:'re| are)\s+hiring|now\s+hiring|is\s+hiring|are\s+hiring|hiring\s+for|hiring\s*[:!]|"
    r"looking\s+for|immediate\s+(?:opening|joiner|requirement)|openings?\s+(?:for|at)|job\s+opening|"
    r"vacanc(?:y|ies)|join\s+our\s+(?:team|startup)|we\s+are\s+expanding|are\s+recruiting|"
    r"requirement\s+for|apply\s+now|send\s+(?:your\s+)?(?:resume|cv)|interns?\s+(?:required|wanted)|"
    r"internship\s+(?:opportunity|opening)|hiring\s+interns?)\b", re.I)

EMAIL_CUES = re.compile(r"(send|share|mail|email|e-mail|forward|drop)\b[^.\n]{0,60}(resume|cv|profile|application)|"
                        r"(resume|cv)\b[^.\n]{0,40}\b(to|at)\b|apply\s+(?:via|through|by)\s+(?:e-?mail|mail)", re.I)
LINK_CUES = re.compile(r"apply\s+(?:here|now|at|via|through|using|on|using the link)|application\s+(?:link|form)|"
                       r"link\s+(?:to\s+apply|in\s+(?:comments|bio))|apply\s*:|register\s+(?:here|at)", re.I)

EXPERIENCE_PATTERNS = [
    (re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?)", re.I), "range"),
    (re.compile(r"(\d+(?:\.\d+)?)\s*\+\s*(?:years?|yrs?)", re.I), "plus"),
    (re.compile(r"(?:minimum|min\.?|at least)\s*(\d+(?:\.\d+)?)\s*(?:years?|yrs?)", re.I), "plus"),
    (re.compile(r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\s+of\s+(?:experience|exp)", re.I), "plus"),
]
FRESHER_RE = re.compile(r"\b(freshers?|fresh\s+graduates?|entry[\s-]?level|graduate\s+(?:hiring|engineer\s+trainee)|"
                        r"campus\s+hiring|0\s*(?:-|to)\s*\d|no\s+experience|trainee|junior|associate|interns?|internships?|"
                        r"20(?:2[4-9]|30)\s+(?:graduates?|batch|pass[\s-]?outs?|grads?)|batch\s+of\s+20\d\d)\b", re.I)
GRAD_YEAR_RE = re.compile(r"\b(20(?:2[4-9]|30))\s*(?:graduates?|batch|pass[\s-]?outs?|grads?|passing\s+out)|"
                          r"batch\s+of\s+(20\d\d)|(?:graduating|passing\s+out)\s+in\s+(20\d\d)", re.I)
SALARY_RE = re.compile(r"((?:₹|rs\.?|inr)\s*[\d,.]+(?:\s*(?:-|–|to)\s*[\d,.]+)?\s*(?:lpa|lakhs?|k|per\s+(?:month|annum)|/month|/-)?"
                       r"|[\d.]+\s*(?:-|–|to)\s*[\d.]+\s*lpa|[\d.]+\s*lpa|stipend[^.\n]{0,40})", re.I)
EDU_RE = re.compile(r"\b(b\.?\s?tech|b\.?e\.?|m\.?\s?tech|bca|mca|b\.?sc|m\.?sc|bachelor'?s?|master'?s?|"
                    r"engineering\s+degree|computer\s+science|cse|ece|any\s+graduate)\b", re.I)
EMPLOYMENT_RE = [(re.compile(r"\bintern(ship)?s?\b", re.I), "Internship"),
                 (re.compile(r"\btrainee\b", re.I), "Trainee"),
                 (re.compile(r"\bfull[\s-]?time\b", re.I), "Full-time"),
                 (re.compile(r"\bcontract\b", re.I), "Contract"),
                 (re.compile(r"\bpart[\s-]?time\b", re.I), "Part-time")]
DURATION_RE = re.compile(r"\b(\d+)\s*(?:-|to)?\s*(\d+)?\s*months?\b", re.I)
REL_TIME_RE = re.compile(r"\b(\d+)\s*(mo|w|d|h|m)\b(?:\s*•)?", re.I)

DEMO_BLOCK = re.compile(r"ignore (?:all |any )?(?:previous|prior) instructions|system prompt|you are now", re.I)


@dataclass
class Extracted:
    company_name: str | None = None
    job_title: str | None = None
    job_category: str | None = None
    job_description: str | None = None
    required_skills: list[str] = field(default_factory=list)
    experience_requirement: str | None = None
    experience_min_years: float | None = None
    experience_max_years: float | None = None
    fresher_eligible: bool | None = None
    education_requirement: str | None = None
    graduation_year: str | None = None
    city: str | None = None
    location_raw: str | None = None
    work_mode: str | None = None
    salary: str | None = None
    employment_type: str | None = None
    application_method: str = "UNKNOWN"
    application_email: str | None = None
    application_url: str | None = None
    supplementary_email: str | None = None
    supplementary_url: str | None = None
    post_author: str | None = None
    official_company_domain: str | None = None
    published_at: datetime | None = None
    published_at_source: str | None = None
    all_emails: list[str] = field(default_factory=list)
    all_urls: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    confidence: float = 0.0
    hiring_language: bool = False
    injection_suspected: bool = False


def deobfuscate(text: str) -> str:
    return OBFUSCATED_DOT.sub(".", OBFUSCATED_AT.sub("@", text))


def find_emails(text: str) -> list[str]:
    out: list[str] = []
    for e in EMAIL_RE.findall(deobfuscate(text)):
        e = e.strip(".,;:)").lower()
        if e not in out and not e.endswith((".png", ".jpg", ".gif")):
            out.append(e)
    return out


def find_urls(text: str) -> list[str]:
    out = []
    for u in URL_RE.findall(text):
        u = u.rstrip(".,;:!?)")
        if u not in out:
            out.append(u)
    return out


def host_of(url: str) -> str:
    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def is_ats_or_form(url: str) -> bool:
    low = url.lower()
    return any(d in low for d in ATS_DOMAINS)


def parse_experience(text: str) -> tuple[str | None, float | None, float | None]:
    for rx, kind in EXPERIENCE_PATTERNS:
        m = rx.search(text)
        if not m:
            continue
        if kind == "range":
            lo, hi = float(m.group(1)), float(m.group(2))
            if hi >= lo and hi <= 40:
                return m.group(0).strip(), lo, hi
        else:
            lo = float(m.group(1))
            if lo <= 40:
                return m.group(0).strip(), lo, None
    return None, None, None


def parse_relative_time(text: str, now: datetime) -> datetime | None:
    """LinkedIn/X snippets sometimes carry '3d' / '2w'. Approximate; caller labels it as such."""
    m = re.search(r"(?:^|\s|•)(\d{1,2})\s*(h|d|w|mo)\b\s*(?:•|ago|$|\s)", text[:200], re.I)
    if not m:
        return None
    n, unit = int(m.group(1)), m.group(2).lower()
    delta = {"h": timedelta(hours=n), "d": timedelta(days=n), "w": timedelta(weeks=n), "mo": timedelta(days=30 * n)}[unit]
    return now - delta


def match_title(text: str, extra_categories: dict | None = None) -> tuple[str | None, str | None]:
    titles = taxonomy.all_role_titles(extra_categories)
    low = text.lower()
    best: tuple[int, str] | None = None
    for t in titles:
        if re.search(rf"(?<![a-z]){re.escape(t)}s?(?![a-z])", low):
            if best is None or len(t) > best[0]:
                best = (len(t), t)
    if best:
        t = best[1]
        pretty = " ".join(w if w.isupper() else w.capitalize() for w in t.replace("ai", "AI").split())
        pretty = (pretty.replace("Ml", "ML").replace("Llm", "LLM").replace("Cv", "CV").replace("Nlp", "NLP")
                  .replace("Rag", "RAG").replace("Mlops", "MLOps"))
        return pretty, titles[t]
    # generic fallbacks
    m = re.search(r"\b(AI|ML|machine learning|data|software|python|backend|full[\s-]?stack|computer vision)\s+"
                  r"(intern|engineer|developer|scientist|trainee)\b", text, re.I)
    if m:
        return m.group(0).title().replace("Ai ", "AI ").replace("Ml ", "ML "), None
    return None, None


_COMPANY_PATTERNS = [
    re.compile(r"^(?P<c>[^|:\-–—]{2,60}?)\s+on\s+LinkedIn", re.I),
    re.compile(r"\bat\s+(?P<c>[A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,3})"),
    re.compile(r"(?P<c>[A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,3})\s+is\s+(?:hiring|looking|recruiting)"),
    re.compile(r"(?:join|about)\s+(?P<c>[A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,3})"),
]
_COMPANY_STOP = {"We", "Our", "The", "This", "India", "LinkedIn", "Immediate", "Hiring", "Looking", "Join", "Apply"}


def guess_company(title: str, text: str) -> str | None:
    for src in (title, text[:600]):
        for rx in _COMPANY_PATTERNS:
            m = rx.search(src)
            if m:
                c = m.group("c").strip(" -–—|,.")
                words = []
                for w in c.split():
                    words.append(w.rstrip(".,!?;:"))
                    if w[-1] in ".,!?;:":
                        break  # a company name does not run past sentence punctuation
                while len(words) > 1 and taxonomy.normalize_city(words[-1]):
                    words.pop()  # "Acme AI Pune" -> "Acme AI"
                c = " ".join(words).strip(" -–—|,.")
                if c and c.split()[0] not in _COMPANY_STOP and len(c) > 1:
                    return c
    return None


def extract(text: str, *, title: str = "", url: str = "", provider_published_at: datetime | None = None,
            source_hint: str | None = None, now: datetime | None = None,
            extra_categories: dict | None = None, author: str | None = None) -> Extracted:
    now = now or datetime.now(timezone.utc)
    blob = f"{title}\n{text}".strip()
    ex = Extracted(post_author=author)
    ex.injection_suspected = bool(DEMO_BLOCK.search(blob))
    ex.hiring_language = bool(HIRING_RE.search(blob))
    ex.job_description = text.strip() or title

    # role
    ex.job_title, ex.job_category = match_title(blob, extra_categories)
    if ex.job_title:
        ex.evidence["job_title"] = {"url": url, "snippet": ex.job_title}

    # company
    ex.company_name = guess_company(title, text)
    if ex.company_name:
        ex.evidence["company_name"] = {"url": url, "snippet": ex.company_name}

    # skills
    ex.required_skills = taxonomy.extract_skills(blob)

    # experience / fresher
    exp_text, lo, hi = parse_experience(blob)
    ex.experience_requirement, ex.experience_min_years, ex.experience_max_years = exp_text, lo, hi
    fresher_hit = FRESHER_RE.search(blob)
    if lo is not None and lo >= 1 and not fresher_hit:
        ex.fresher_eligible = False
    elif fresher_hit or (lo is not None and lo == 0):
        ex.fresher_eligible = True
        if ex.experience_min_years is None:
            ex.experience_min_years = 0.0
    else:
        ex.fresher_eligible = None  # unknown (never auto-reject)
    if exp_text:
        ex.evidence["experience_requirement"] = {"url": url, "snippet": exp_text}

    m = EDU_RE.search(blob)
    ex.education_requirement = m.group(0) if m else None
    g = GRAD_YEAR_RE.search(blob)
    if g:
        ex.graduation_year = next(x for x in g.groups() if x)
    cities = taxonomy.find_cities(blob)
    if cities:
        ex.city = cities[0]
        ex.location_raw = ", ".join(cities)
        ex.evidence["city"] = {"url": url, "snippet": ", ".join(cities)}
    ex.work_mode = taxonomy.detect_work_mode(blob)
    s = SALARY_RE.search(blob)
    ex.salary = s.group(0).strip() if s else None
    for rx, label in EMPLOYMENT_RE:
        if rx.search(blob):
            ex.employment_type = label
            break

    # application routing
    ex.all_emails = find_emails(blob)
    ex.all_urls = [u for u in find_urls(blob) if u.rstrip("/") != url.rstrip("/")]
    ext_urls = [u for u in ex.all_urls if host_of(u) not in URL_SHORTENERS or True]
    apply_urls = [u for u in ext_urls if is_ats_or_form(u) or (host_of(u) and not any(host_of(u).endswith(s) for s in SOCIAL_DOMAINS))]
    emails = [e for e in ex.all_emails if not re.match(r"(?:no-?reply|donotreply)@", e)]
    email_cue = bool(EMAIL_CUES.search(blob))
    link_cue = bool(LINK_CUES.search(blob))
    if emails and apply_urls:
        if email_cue and not link_cue:
            method = "EMAIL"
        elif link_cue and not email_cue:
            method = "LINK"
        else:
            method = "LINK"  # ambiguous: choose the method that never triggers an automatic send
        ex.application_method = method
    elif emails:
        ex.application_method = "EMAIL"
    elif apply_urls:
        ex.application_method = "LINK"
    if emails:
        prefer = sorted(emails, key=lambda e: 0 if re.match(r"(hr|career|careers|jobs|recruit|talent|hiring|apply)", e) else 1)
        if ex.application_method == "EMAIL":
            ex.application_email = prefer[0]
            ex.evidence["application_email"] = {"url": url, "snippet": prefer[0]}
            if apply_urls:
                ex.supplementary_url = apply_urls[0]
        else:
            ex.supplementary_email = prefer[0]
    if apply_urls:
        pick = next((u for u in apply_urls if is_ats_or_form(u)), apply_urls[0])
        if ex.application_method == "LINK":
            ex.application_url = pick
            ex.evidence["application_url"] = {"url": url, "snippet": pick}
        elif ex.supplementary_url is None:
            ex.supplementary_url = pick

    # official company domain: only from a *company-owned* URL in the post or a non-free recruiter email
    if ex.application_email:
        d = ex.application_email.split("@", 1)[1]
        if d not in FREE_EMAIL_DOMAINS:
            ex.official_company_domain = d
    elif ex.application_url and not is_ats_or_form(ex.application_url):
        ex.official_company_domain = host_of(ex.application_url)

    # publication date: real provider date > approximate relative snippet text > unknown
    if provider_published_at:
        ex.published_at, ex.published_at_source = provider_published_at, "post"
    else:
        rel = parse_relative_time(text or title, now)
        if rel:
            ex.published_at, ex.published_at_source = rel, "snippet_relative"
        else:
            ex.published_at, ex.published_at_source = None, "unknown"

    # confidence = share of core fields actually found
    core = [ex.job_title, ex.company_name, ex.experience_requirement or ex.fresher_eligible,
            ex.city or ex.work_mode, ex.application_email or ex.application_url, ex.published_at]
    ex.confidence = round(sum(1 for c in core if c not in (None, False, "")) / len(core), 2)
    return ex
