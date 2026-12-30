from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import quote_plus

from sqlalchemy.orm import Session

from ..services.verification_messages import classify_legacy, explain_send_reason, summarize
from ..models import Application, ApplicationEmail, JobPost, JobResumeMatch, ResumeFile
from ..services.resume_engine import effective_tags


def iso(d: datetime | None) -> str | None:
    if d is None:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).isoformat()


def freshness(published_at: datetime | None, now: datetime | None = None) -> str:
    if published_at is None:
        return "unknown"
    now = now or datetime.now(timezone.utc)
    age = now - (published_at if published_at.tzinfo else published_at.replace(tzinfo=timezone.utc))
    if age <= timedelta(hours=24): return "24h"
    if age <= timedelta(hours=48): return "48h"
    if age <= timedelta(days=7): return "7d"
    return "older"


def job_dict(j: JobPost, detail: bool = False) -> dict:
    d = {
        "id": j.id, "company_name": j.company_name, "job_title": j.job_title, "job_category": j.job_category,
        "city": j.city, "location_raw": j.location_raw, "work_mode": j.work_mode,
        "experience_requirement": j.experience_requirement, "fresher_eligible": j.fresher_eligible,
        "education_requirement": j.education_requirement, "graduation_year": j.graduation_year, "salary": j.salary,
        "employment_type": j.employment_type, "application_method": j.application_method,
        "application_email": j.application_email, "application_url": j.application_url,
        "supplementary_email": j.supplementary_email, "supplementary_url": j.supplementary_url,
        "original_post_url": j.original_post_url, "source_name": j.source_name, "post_author": j.post_author,
        "official_company_domain": j.official_company_domain, "published_at": iso(j.published_at),
        "published_at_source": j.published_at_source, "discovered_at": iso(j.discovered_at),
        "freshness": freshness(j.published_at), "credibility_score": j.credibility_score,
        "extraction_confidence": j.extraction_confidence, "is_relevant": j.is_relevant, "post_kind": j.post_kind,
        "needs_manual_content": j.needs_manual_content, "review_reasons": j.review_reasons or [],
        "required_skills": j.required_skills or [], "repost_of_id": j.repost_of_id,
        "company_website": f"https://{j.official_company_domain}" if j.official_company_domain else None,
    }
    if detail:
        d.update(job_description=j.job_description, evidence=j.evidence or {}, history=j.pipeline_history or [],
                 raw_text=j.raw_text)
    return d


def resume_dict(r: ResumeFile, detail: bool = False) -> dict:
    p = r.profile
    d = {
        "id": r.id, "filename": r.filename, "file_type": r.file_type, "size_bytes": r.size_bytes,
        "enabled_for_automation": r.enabled_for_automation, "tags": effective_tags(r), "auto_tags": r.tags or [],
        "manual_tags": r.manual_tags, "index_status": r.index_status, "last_error": r.last_error,
        "processed_at": iso(r.processed_at),
        "name": p.name if p else None, "email": p.email if p else None,
        "education": (p.education if p else None) or [], "graduation_year": p.graduation_year if p else None,
        "core_skills": [s.skill for s in r.skills][:20],
        "projects": [x["name"] for x in ((p.projects if p else None) or [])],
        "embedding_sections": sorted(e.section for e in r.embeddings),
        "suitability": (p.suitability if p else None) or {},
    }
    if detail and p:
        d.update(internships=p.internships or [], experience=p.experience or [], certifications=p.certifications or [],
                 achievements=p.achievements or [], languages=p.languages or [], frameworks=p.frameworks or [],
                 project_details=p.projects or [], raw_text=r.raw_text)
    return d


def report_findings(rep) -> tuple[list[dict], bool]:
    """(findings, legacy). Reports saved before findings existed are shown from their old text; they can't be
    approved until re-verified, and anything we can't classify is treated as hard."""
    if rep.findings is not None:
        return rep.findings, False
    out = []
    for text, is_err in [(t, True) for t in rep.errors or []] + [(t, False) for t in rep.warnings or []]:
        code, level = classify_legacy(text)
        if not is_err:
            level = "WARN"
        elif level in ("UNKNOWN", "WARN"):
            level = "HARD"
        out.append({"code": code, "level": level, "title": text.removeprefix("CRITICAL: "), "what": "",
                    "fix": "Press Re-verify for a clearer explanation."})
    return out, True


def email_dict(e: ApplicationEmail, with_body: bool = True) -> dict:
    rep = e.verification_reports[-1] if e.verification_reports else None
    findings, legacy = report_findings(rep) if rep is not None else ([], False)
    sm = summarize(findings)
    d = {"id": e.id, "recipient_email": e.recipient_email, "recipient_name": e.recipient_name, "subject": e.subject,
         "status": e.status, "generator": e.generator, "sent_at": iso(e.sent_at), "gmail_message_id": e.gmail_message_id,
         "attachment": e.attachment_path.rsplit("/", 1)[-1] if e.attachment_path else None,
         "verification": None if rep is None else {
             "verification_status": rep.verification_status, "job_details_valid": rep.job_details_valid,
             "candidate_details_valid": rep.candidate_details_valid, "email_content_valid": rep.email_content_valid,
             "recipient_valid": rep.recipient_valid, "attachment_valid": rep.attachment_valid, "errors": rep.errors or [],
             "warnings": rep.warnings or [], "confidence_score": rep.confidence_score,
             "approval_recommendation": rep.approval_recommendation, "llm_review": rep.llm_review,
             "findings": findings, "hard": sm["hard"], "soft": sm["soft"], "notes": sm["notes"],
             "can_approve_anyway": sm["can_approve_anyway"] and not legacy and rep.verification_status != "PASSED",
             "created_at": iso(rep.created_at)},
         "manually_approved": bool(e.manually_approved), "approved_at": iso(e.approved_at),
         "attempts": [{"outcome": a.outcome, "error": a.error, "at": iso(a.created_at),
                       "explained": explain_send_reason(a.error) if a.error else None} for a in e.attempts]}
    if with_body:
        d["body"] = e.body
    return d


def application_dict(db: Session, a: Application, detail: bool = False) -> dict:
    j = a.job
    match = db.get(JobResumeMatch, a.match_id) if a.match_id else None
    from ..models import Contact
    emails = a.emails
    contacts = {c.id: c for c in (db.get(Contact, e.contact_id) for e in emails if e.contact_id) if c}
    d = {
        "id": a.id, "method": a.method, "status": a.status,
        "review_reasons": [r.removeprefix("CRITICAL: ") for r in (a.review_reasons or [])],
        "notes": a.notes, "applied_at": iso(a.applied_at), "sent_at": iso(a.sent_at), "created_at": iso(a.created_at),
        "updated_at": iso(a.updated_at), "found_at": iso(j.discovered_at), "job": job_dict(j),
        "resume": None if a.resume is None else {"id": a.resume.id, "filename": a.resume.filename},
        "match_score": match.score if match else None,
        "eligibility_status": match.eligibility_status if match else None,
        "recipients": [{"email": e.recipient_email, "name": e.recipient_name,
                        "designation": contacts[e.contact_id].designation if e.contact_id in contacts else None,
                        "verification_status": contacts[e.contact_id].verification_status if e.contact_id in contacts else None,
                        "email_status": e.status} for e in emails],
        "email_status": emails[0].status if emails else None,
        "verification": next((email_dict(e, with_body=False)["verification"] for e in emails if e.verification_reports), None),
    }
    if detail:
        d["match"] = None if match is None else {
            "score": match.score, "breakdown": match.breakdown, "matching_skills": match.matching_skills,
            "missing_skills": match.missing_skills, "relevant_projects": match.relevant_projects,
            "relevant_experience": match.relevant_experience, "eligibility_status": match.eligibility_status,
            "explanation": match.explanation}
        d["emails"] = [email_dict(e) for e in emails]
        # where to look when something could not be confirmed automatically
        d["check_links"] = {
            "post": j.original_post_url,
            "company": f"https://{j.official_company_domain}" if j.official_company_domain else None,
            "search": (f"https://www.google.com/search?q={quote_plus(j.company_name + ' careers')}" if j.company_name else None),
        }
        d["events"] = [{"type": ev.event_type, "detail": ev.detail, "at": iso(ev.created_at)} for ev in a.events]
        d["job"] = job_dict(j, detail=True)
    return d
