"""Discovery pipeline: raw post -> extract -> classify -> credibility -> dedup -> persist -> route."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...models import (
    Application, ApplicationEvent, ApplicationMethod, ApplicationStatus, Company, DiscoveryQuery, JobClassification,
    JobPost, JobRequirement, PostKind, SchedulerRun, SourceProvider,
)
from .. import llm, taxonomy
from ..common import audit, get_all_settings
from ..matching import match_job
from . import classify as clf
from . import dedup
from .adapters import ADAPTERS, DiscoveryContext, RawPost
from .extract import Extracted, extract, host_of, URL_SHORTENERS
from .providers import COST_PER_REQUEST, PROVIDERS, QueryCache
from .queries import all_titles

log = logging.getLogger(__name__)


@dataclass
class PostOutcome:
    status: str  # saved_relevant / saved_review / rejected / duplicate / repost
    job_id: int | None = None
    reason: str | None = None


def _history(entries: list, step: str, **detail) -> list:
    entries.append({"step": step, "at": datetime.now(timezone.utc).isoformat(), **detail})
    return entries


def get_or_create_company(db: Session, name: str | None, domain: str | None) -> Company | None:
    if not name:
        return None
    norm = dedup.normalize_company(name)
    if not norm:
        return None
    c = db.scalar(select(Company).where(Company.normalized_name == norm))
    if c is None:
        c = Company(name=name.strip(), normalized_name=norm, domain=domain)
        db.add(c)
        db.flush()
    elif domain and not c.domain:
        c.domain = domain
    return c


def validate_link_destination(url: str | None) -> tuple[bool, str]:
    if not url:
        return False, "No application URL"
    if not url.lower().startswith("https://"):
        return False, "Application URL is not HTTPS"
    h = host_of(url)
    if not h or "." not in h:
        return False, "Malformed host"
    if h in URL_SHORTENERS:
        return False, "URL shortener hides the real destination"
    return True, "ok"


def _repetitive(db: Session, ex: Extracted, text: str) -> bool:
    """Same author posting the same role many times in a short window looks like spam."""
    if not ex.post_author or not ex.job_title:
        return False
    n = db.scalar(select(func.count(JobPost.id)).where(JobPost.post_author == ex.post_author,
                                                       JobPost.normalized_title == dedup.normalize_title(ex.job_title)))
    return (n or 0) >= 3


def process_raw_post(db: Session, raw: RawPost, settings: dict, *, now: datetime | None = None,
                     use_llm: bool = True) -> PostOutcome:
    now = now or datetime.now(timezone.utc)
    if not raw.url:
        return PostOutcome("rejected", reason="no url")
    canonical = dedup.canonical_url(raw.url)
    text = (raw.text or "").strip()
    blob = f"{raw.title}\n{text}"
    fp = dedup.content_fingerprint(blob)
    src_id = dedup.source_post_id(raw.url)

    # cheap exact-duplicate gate before any extraction work
    existing, reason = dedup.find_duplicate(db, canonical=canonical, src_id=src_id, source_name=raw.source_name,
                                            fingerprint=fp, key="", has_company_and_title=False)
    if existing:
        return PostOutcome("duplicate", existing.id, reason)

    ex = extract(text, title=raw.title, url=raw.url, provider_published_at=raw.published_at,
                 now=now, author=raw.author)
    if use_llm and llm.llm_configured() and ex.hiring_language and not raw.needs_manual_content:
        try:
            refined = llm.refine_extraction(blob)
            for k in ("company_name", "job_title", "city", "work_mode", "salary", "graduation_year", "experience_requirement"):
                if refined.get(k) and not getattr(ex, k):
                    setattr(ex, k, str(refined[k]))
                    ex.evidence[k] = {"url": raw.url, "snippet": str(refined[k]), "by": "llm"}
            if ex.fresher_eligible is None and isinstance(refined.get("fresher_eligible"), bool):
                ex.fresher_eligible = refined["fresher_eligible"]
            if ex.city:
                ex.city = taxonomy.normalize_city(ex.city) or ex.city
        except (llm.LLMError, llm.LLMUnavailable) as exc:
            log.warning("LLM extraction skipped: %s", exc)

    key = dedup.dedup_key(ex.company_name, ex.job_title, ex.city)
    dup, reason = dedup.find_duplicate(db, canonical=canonical, src_id=src_id, source_name=raw.source_name,
                                       fingerprint=fp, key=key,
                                       has_company_and_title=bool(ex.company_name and ex.job_title))
    is_repost_of = dup.id if (dup and reason == "repost") else None
    if dup and reason != "repost":
        return PostOutcome("duplicate", dup.id, reason)

    c = clf.classify(ex, text=blob, url=raw.url, source_name=raw.source_name, settings=settings, now=now,
                     repetitive=_repetitive(db, ex, text))
    review = list(c.review_reasons)
    if raw.needs_manual_content:
        review.append("Only a search snippet was available; import the full post text manually for reliable extraction")
    if is_repost_of:
        review.append(f"Repost of job #{is_repost_of}")

    company = get_or_create_company(db, ex.company_name, ex.official_company_domain)
    relevant = not c.reject and not is_repost_of

    job = JobPost(
        company_id=company.id if company else None, company_name=ex.company_name, job_title=ex.job_title,
        normalized_title=dedup.normalize_title(ex.job_title), job_category=ex.job_category,
        job_description=(ex.job_description or "")[:8000], required_skills=ex.required_skills,
        experience_requirement=ex.experience_requirement, experience_min_years=ex.experience_min_years,
        experience_max_years=ex.experience_max_years, fresher_eligible=c.fresher_suitable,
        education_requirement=ex.education_requirement, graduation_year=ex.graduation_year, city=ex.city,
        location_raw=ex.location_raw, work_mode=ex.work_mode, salary=ex.salary, employment_type=ex.employment_type,
        application_method=ex.application_method, application_email=ex.application_email,
        application_url=ex.application_url, supplementary_email=ex.supplementary_email,
        supplementary_url=ex.supplementary_url, original_post_url=raw.url, canonical_url=canonical,
        source_post_id=src_id, source_name=raw.source_name, post_author=raw.author,
        official_company_domain=ex.official_company_domain, published_at=ex.published_at,
        published_at_source=ex.published_at_source, discovered_at=now, post_kind=c.kind,
        credibility_score=c.credibility, extraction_confidence=ex.confidence, content_fingerprint=fp,
        dedup_key=key, repost_of_id=is_repost_of, raw_text=blob[:8000],
        needs_manual_content=raw.needs_manual_content, evidence=ex.evidence, review_reasons=review or None,
        is_relevant=relevant, is_active=bool(c.active), processed_at=now,
        pipeline_history=_history([], "discovered", source=raw.source_name, provider=raw.provider),
    )
    db.add(job)
    db.flush()
    _history(job.pipeline_history, "classified", kind=c.kind, reasons=c.reasons, reject=c.reject)
    for s in ex.required_skills:
        db.add(JobRequirement(job_id=job.id, kind="skill", value=s))
    db.add(JobClassification(job_id=job.id, post_kind=c.kind, role_in_scope=c.role_in_scope,
                             fresher_suitable=c.fresher_suitable, in_target_city=c.in_target_city, active=c.active,
                             suspicious=c.suspicious, reasons=c.reasons, classifier="heuristic"))
    if raw.provider:
        sp = db.scalar(select(SourceProvider).where(SourceProvider.name == raw.provider))
        if sp is None:
            sp = SourceProvider(name=raw.provider, kind="search")
            db.add(sp)

    if not relevant:
        reason_txt = "; ".join(c.reasons)
        return PostOutcome("repost" if is_repost_of else "rejected", job.id, reason_txt)

    app = route_application(db, job, review)
    return PostOutcome("saved_review" if app.status == ApplicationStatus.REVIEW_REQUIRED.value else "saved_relevant", job.id)


def route_application(db: Session, job: JobPost, review: list[str]) -> Application:
    """Create the application record and put it in exactly one category: EMAIL or LINK (never mixed)."""
    method = job.application_method
    reasons = list(review)
    status = ApplicationStatus.NEW.value
    selected, _ = match_job(db, job)
    resume_id = selected.resume_id if selected else None
    if selected is None:
        reasons.append("No resume genuinely supports this job (no indexed resume, ineligible, or score too low)")
    elif selected.eligibility_status == "UNCERTAIN":
        reasons.extend(selected.eligibility_reasons)
        reasons.append("Eligibility uncertain; held for review")

    if method == ApplicationMethod.LINK.value:
        ok, why = validate_link_destination(job.application_url)
        if not ok:
            reasons.append(f"Application link needs review: {why}")
    elif method == ApplicationMethod.EMAIL.value:
        pass  # contact discovery / verification happen in the application flow
    else:
        reasons.append("No application email or link found in the post")

    low_conf = (job.extraction_confidence or 0) < 0.4
    if low_conf:
        reasons.append("Low extraction confidence")
    if (job.credibility_score or 0) < 0.45:
        reasons.append("Low credibility score")
    if method == ApplicationMethod.UNKNOWN.value or job.needs_manual_content or low_conf \
            or (job.credibility_score or 0) < 0.45:
        status = ApplicationStatus.REVIEW_REQUIRED.value
    elif selected is None or selected.eligibility_status == "UNCERTAIN":
        status = ApplicationStatus.REVIEW_REQUIRED.value
    elif method == ApplicationMethod.LINK.value and any(r.startswith("Application link needs review") for r in reasons):
        status = ApplicationStatus.REVIEW_REQUIRED.value
    elif selected is not None:
        status = ApplicationStatus.MATCHED.value

    app = Application(job_id=job.id, resume_id=resume_id, method=method, status=status,
                      review_reasons=reasons or None)
    db.add(app)
    db.flush()
    match_row = None
    if selected:
        from ...models import JobResumeMatch
        match_row = db.scalar(select(JobResumeMatch).where(JobResumeMatch.job_id == job.id, JobResumeMatch.is_selected.is_(True)))
        app.match_id = match_row.id if match_row else None
    db.add(ApplicationEvent(application_id=app.id, event_type="created", detail={"status": status, "method": method}))
    audit(db, "application.created", "application", app.id, {"job_id": job.id, "method": method, "status": status})
    return app


# ---------------------------------------------------------------- run orchestration
def run_discovery(db: Session, run: SchedulerRun, *, adapters: list[str] | None = None,
                  query_offset: int = 0, queries_per_provider: int = 6, use_llm: bool = True) -> dict:
    settings = get_all_settings(db)
    from ...models import JobSource

    sources = db.scalars(select(JobSource).where(JobSource.enabled.is_(True))).all()
    ctx = DiscoveryContext(
        titles=all_titles(settings.get("extra_keywords"), settings.get("extra_categories")),
        cities=[c for c in settings.get("enabled_cities", taxonomy.TARGET_CITIES) if c != "Delhi NCR"],
        query_offset=query_offset, queries_per_provider=queries_per_provider, cache=QueryCache(),
        rss_sources=[{"url": s.url, "label": s.label} for s in sources if s.adapter == "rss" and s.url],
        company_pages=[{"url": s.url, "label": s.label} for s in sources if s.adapter == "company_site" and s.url],
    )
    # honour persisted provider quotas
    for sp in db.scalars(select(SourceProvider)).all():
        if sp.monthly_quota is not None and sp.requests_used >= sp.monthly_quota:
            ctx.provider_quota_ok[sp.name] = False
        if not sp.enabled:
            ctx.provider_quota_ok[sp.name] = False
    
    from .. import usage as api_usage
    for blocked in api_usage.blocked_providers(db):
        ctx.provider_quota_ok[blocked] = False

    stats = {"adapters": {}, "posts_seen": 0, "new_relevant": 0, "needs_review": 0, "rejected": 0,
             "duplicates": 0, "reposts": 0, "errors": []}
    for name in (adapters or list(ADAPTERS)):
        adapter = ADAPTERS[name]
        try:
            report = adapter.collect(ctx)
        except Exception as exc:  # one adapter failing never stops the others
            log.exception("adapter %s failed", name)
            stats["adapters"][name] = {"error": f"{type(exc).__name__}: {exc}"}
            stats["errors"].append(f"{name}: {exc}")
            continue
        new_here = 0
        for raw in report.posts:
            stats["posts_seen"] += 1
            try:
                with db.begin_nested():
                    out = process_raw_post(db, raw, settings, use_llm=use_llm)
            except Exception as exc:
                log.exception("post failed")
                stats["errors"].append(f"{raw.url}: {type(exc).__name__}")
                continue
            if out.status == "saved_relevant":
                stats["new_relevant"] += 1; new_here += 1
            elif out.status == "saved_review":
                stats["needs_review"] += 1; new_here += 1
            elif out.status == "rejected":
                stats["rejected"] += 1
            elif out.status == "duplicate":
                stats["duplicates"] += 1
            elif out.status == "repost":
                stats["reposts"] += 1
        for q in report.queries:
            db.add(DiscoveryQuery(run_id=run.id, provider=q["provider"], query_text=q["query"],
                                  result_count=q["count"], cached=q["cached"], error=q["error"]))
        stats["adapters"][name] = {"posts": len(report.posts), "new": new_here,
                                   "skipped": report.skipped_reason,
                                   "query_errors": [q["error"] for q in report.queries if q["error"]]}
        db.commit()
    # persist provider usage + cost tracking
    for pname, n in ctx.provider_used.items():
        sp = db.scalar(select(SourceProvider).where(SourceProvider.name == pname))
        if sp is None:
            sp = SourceProvider(name=pname, kind="search")
            db.add(sp)
            db.flush()
        sp.requests_used = (sp.requests_used or 0) + n
        sp.cost_estimate_usd = (sp.cost_estimate_usd or 0.0) + n * COST_PER_REQUEST.get(pname, 0.0)
        sp.last_used_at = datetime.now(timezone.utc)
    db.commit()
    return stats


def import_manual(db: Session, url: str, text: str | None, title: str = "") -> PostOutcome:
    """User-supplied post link and/or pasted content (the lawful route for posts we cannot fetch)."""
    settings = get_all_settings(db)
    raw = RawPost(url=url, title=title, text=text or "", source_name="manual",
                  needs_manual_content=not bool(text and len(text) >= 80))
    # an existing thin row for this URL is upgraded with the pasted content rather than duplicated
    existing = db.scalar(select(JobPost).where(JobPost.canonical_url == dedup.canonical_url(url)))
    if existing and text and existing.needs_manual_content:
        db.delete(existing)
        db.flush()
    return process_raw_post(db, raw, settings)
