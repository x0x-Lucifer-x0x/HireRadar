"""Job <-> resume matching. Hard eligibility rules are separate from similarity scoring.

Weights (sum 100): title 25, skills 25, projects 20, experience/eligibility 15,
education 5, location/work preference 5, preferred qualifications 5.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import JobPost, JobResumeMatch, ResumeFile
from . import taxonomy
from .common import get_setting
from .embeddings import cosine, get_embedder
from .resume_engine import effective_tags

WEIGHTS = {"title": 25, "skills": 25, "projects": 20, "experience": 15,
           "education": 5, "location": 5, "preferred": 5}
MIN_SELECTABLE_SCORE = 40.0  # below this a resume does not "genuinely support" the application


@dataclass
class MatchResult:
    resume_id: int
    score: float
    breakdown: dict
    matching_skills: list[str]
    missing_skills: list[str]
    relevant_projects: list[dict]
    relevant_experience: list[dict]
    eligibility_status: str  # ELIGIBLE / UNKNOWN / UNCERTAIN / INELIGIBLE
    eligibility_reasons: list[str] = field(default_factory=list)
    explanation: str = ""


def _tokens(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#.]{2,}", s.lower())) - {"and", "the", "for", "with", "engineer", "developer"}


def hard_eligibility(job: JobPost, resume: ResumeFile, max_experience: float) -> tuple[str, list[str]]:
    reasons: list[str] = []
    status = "ELIGIBLE"
    if job.experience_min_years is not None and job.experience_min_years > max_experience:
        return "INELIGIBLE", [f"Job requires at least {job.experience_min_years:g} years (limit {max_experience:g})"]
    if job.fresher_eligible is False:
        return "INELIGIBLE", ["Job is not open to freshers"]
    if job.fresher_eligible is None and job.experience_min_years is None:
        status = "UNKNOWN"
        reasons.append("Experience requirement not stated")
    grad = resume.profile.graduation_year if resume.profile else None
    if job.graduation_year and grad:
        years = [int(y) for y in re.findall(r"20\d{2}", job.graduation_year)]
        if years and grad not in years:
            # A batch mismatch is not always disqualifying (posts often say "2026 graduates welcome"),
            # so it is held for human review instead of being silently applied to or discarded.
            reasons.append(f"Job mentions {job.graduation_year} graduates; resume shows {grad}")
            status = "UNCERTAIN"
    return status, reasons


def score_job_resume(db: Session, job: JobPost, resume: ResumeFile, max_experience: float = 3.0,
                     job_embedding: dict[str, list[float]] | None = None) -> MatchResult:
    prof = resume.profile
    eligibility, reasons = hard_eligibility(job, resume, max_experience)
    resume_skills = {s.skill for s in resume.skills}
    required = [s.lower() for s in (job.required_skills or [])]

    # --- skills ---
    matching = [s for s in required if s in resume_skills]
    missing = [s for s in required if s not in resume_skills]
    if required:
        skill_ratio = len(matching) / len(required)
    else:
        skill_ratio = 0.5  # unknown -> neutral, not a free win
    # --- title / role: tag overlap + token overlap + embedding (never embedding only) ---
    title = (job.job_title or "")
    tags = {t.lower() for t in effective_tags(resume)}
    title_tokens = _tokens(title + " " + (job.job_category or ""))
    tag_tokens = set().union(*[_tokens(t) for t in tags]) if tags else set()
    tag_overlap = len(title_tokens & tag_tokens) / max(1, len(title_tokens))
    suit = (prof.suitability or {}) if prof else {}
    best_suit = max((v for k, v in suit.items() if _tokens(k) & title_tokens), default=0.0)
    title_ratio = min(1.0, 0.6 * best_suit + 0.4 * tag_overlap) if title_tokens else 0.3

    # --- embeddings ---
    emb = {e.section: e.vector for e in resume.embeddings}
    if job_embedding is None:
        text = f"{title}. {job.job_description or ''}"
        job_embedding = {"overall": get_embedder().embed([text[:4000]])[0]}
    sem_overall = max(0.0, cosine(emb.get("overall", []), job_embedding["overall"])) if emb else 0.0
    sem_projects = max(0.0, cosine(emb.get("projects", []), job_embedding["overall"])) if "projects" in emb else 0.0
    title_ratio = min(1.0, 0.8 * title_ratio + 0.2 * min(1.0, sem_overall * 2))

    # --- projects ---
    job_tok = _tokens((job.job_description or "") + " " + " ".join(required) + " " + title)
    relevant_projects = []
    for p in (prof.projects if prof else []) or []:
        ptoks = _tokens(p["name"] + " " + p["text"])
        overlap = len(job_tok & ptoks) / max(1, min(len(job_tok), 25))
        pskills = [s for s in taxonomy.extract_skills(p["name"] + " " + p["text"]) if s in required]
        if overlap > 0.08 or pskills:
            relevant_projects.append({"name": p["name"], "overlap": round(overlap, 2), "skills": pskills})
    relevant_projects.sort(key=lambda p: (-len(p["skills"]), -p["overlap"]))
    proj_ratio = min(1.0, 0.5 * min(1.0, len(relevant_projects) / 2) + 0.3 * min(1.0, sem_projects * 2.5)
                     + 0.2 * (1.0 if any(p["skills"] for p in relevant_projects) else 0.0))

    # --- experience ---
    exp_items = ((prof.internships or []) + (prof.experience or [])) if prof else []
    relevant_exp = []
    for e in exp_items:
        etoks = _tokens(e["name"] + " " + e["text"])
        if job_tok & etoks:
            relevant_exp.append({"name": e["name"]})
    exp_ratio = {"ELIGIBLE": 1.0, "UNKNOWN": 0.6, "UNCERTAIN": 0.4, "INELIGIBLE": 0.0}[eligibility]

    # --- education ---
    edu_ratio = 0.7
    if job.education_requirement and prof and prof.education:
        need = job.education_requirement.lower()
        have = " ".join(prof.education).lower()
        keys = [k for k in ("b.tech", "btech", "b.e", "m.tech", "mtech", "bachelor", "master", "computer", "engineering", "bca", "mca") if k in need]
        edu_ratio = 1.0 if not keys or any(k in have for k in keys) else 0.3
    elif not job.education_requirement:
        edu_ratio = 0.8

    # --- location / work mode ---
    loc_ratio = 1.0 if job.work_mode in ("Remote", "Hybrid") or taxonomy.in_target_city(job.city) else (0.5 if not job.city else 0.2)

    # --- preferred quals: bonus skills the job mentions that the resume has ---
    jd_skills = set(taxonomy.extract_skills(job.job_description or ""))
    extra = jd_skills - set(required)
    pref_ratio = (len(extra & resume_skills) / len(extra)) if extra else 0.5

    parts = {"title": title_ratio, "skills": skill_ratio, "projects": proj_ratio, "experience": exp_ratio,
             "education": edu_ratio, "location": loc_ratio, "preferred": pref_ratio}
    breakdown = {k: round(parts[k] * WEIGHTS[k], 1) for k in WEIGHTS}
    score = round(sum(breakdown.values()), 1)
    if eligibility == "INELIGIBLE":
        score = min(score, 25.0)

    explanation = (
        f"Score {score}/100. Skills matched {len(matching)}/{len(required) or '?'}; "
        f"{len(relevant_projects)} relevant project(s); eligibility {eligibility}"
        + (f" ({'; '.join(reasons)})" if reasons else "") + "."
    )
    return MatchResult(resume.id, score, breakdown, matching, missing, relevant_projects[:3],
                       relevant_exp[:3], eligibility, reasons, explanation)


def match_job(db: Session, job: JobPost, persist: bool = True) -> tuple[MatchResult | None, list[MatchResult]]:
    """Score every automation-enabled, indexed resume. Returns (selected or None, all results)."""
    max_exp = float(get_setting(db, "max_experience_years"))
    resumes = db.scalars(select(ResumeFile).where(
        ResumeFile.enabled_for_automation.is_(True), ResumeFile.index_status == "INDEXED")).all()
    if not resumes:
        return None, []
    jemb = {"overall": get_embedder().embed([f"{job.job_title or ''}. {(job.job_description or '')[:4000]}"])[0]}
    results = [score_job_resume(db, job, r, max_exp, jemb) for r in resumes]
    results.sort(key=lambda m: -m.score)
    best = results[0]
    selected = best if best.score >= MIN_SELECTABLE_SCORE and best.eligibility_status != "INELIGIBLE" else None
    if persist:
        db.query(JobResumeMatch).filter(JobResumeMatch.job_id == job.id).delete()
        db.flush()
        for m in results:
            db.add(JobResumeMatch(
                job_id=job.id, resume_id=m.resume_id, score=m.score, breakdown=m.breakdown,
                matching_skills=m.matching_skills, missing_skills=m.missing_skills,
                relevant_projects=m.relevant_projects, relevant_experience=m.relevant_experience,
                eligibility_status=m.eligibility_status, explanation=m.explanation,
                is_selected=bool(selected and m.resume_id == selected.resume_id),
            ))
        db.flush()
    return selected, results
