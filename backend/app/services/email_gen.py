"""Application email generation. Every factual statement comes from a fact pack built from the
selected resume + candidate profile + the job post. Nothing else may be claimed."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..models import Contact, JobPost, JobResumeMatch, ResumeFile
from . import llm, taxonomy
from .candidate import load_profile

log = logging.getLogger(__name__)
HR_DESIGNATION = re.compile(r"hr|human resources|talent|recruit|hiring|people|careers?", re.I)
SOURCE_PHRASE = {"linkedin": "LinkedIn post", "x": "post on X", "reddit": "Reddit post",
                 "company_site": "careers announcement", "rss": "hiring announcement"}


@dataclass
class FactPack:
    candidate_name: str
    candidate_email: str | None
    phone: str | None
    links: dict[str, str]
    graduation_year: int | None
    education_line: str | None
    internships: list[str]
    resume_skills: list[str]
    matching_skills: list[str]
    projects: list[dict]  # {name, skills}
    company: str
    title: str
    city: str | None
    source_label: str
    allowed_numbers: set[str] = field(default_factory=set)


@dataclass
class Draft:
    subject: str
    body: str
    generator: str  # template / llm


def build_fact_pack(job: JobPost, resume: ResumeFile, match: JobResumeMatch | None) -> FactPack:
    prof = resume.profile
    cand = load_profile()
    name = (cand.get("full_name") or (prof.name if prof else None) or "").strip()
    links = {k: v for k, v in (("GitHub", cand.get("github_url")), ("LinkedIn", cand.get("linkedin_url")),
                               ("Portfolio", cand.get("portfolio_url"))) if v}
    rskills = [s.skill for s in resume.skills]
    matching = list(match.matching_skills or []) if match else []
    projects = []
    rel = {p["name"] for p in (match.relevant_projects or [])} if match else set()
    for p in (prof.projects if prof else []) or []:
        if p["name"] in rel:
            psk = [s for s in taxonomy.extract_skills(p["name"] + " " + p["text"])][:4]
            projects.append({"name": p["name"], "skills": psk})
    edu = None
    if prof and prof.education:
        first = prof.education[0].strip()
        edu = first if len(first) <= 120 else None
    return FactPack(
        candidate_name=name, candidate_email=cand.get("email") or (prof.email if prof else None),
        phone=cand.get("phone"), links=links, graduation_year=cand.get("graduation_year") or (prof.graduation_year if prof else None),
        education_line=edu, internships=[i["name"] for i in ((prof.internships or []) if prof else [])][:2],
        resume_skills=rskills, matching_skills=matching[:6], projects=projects[:2],
        company=job.company_name or "", title=job.job_title or "", city=job.city,
        source_label=SOURCE_PHRASE.get(job.source_name, "hiring announcement"),
        allowed_numbers=set(re.findall(r"\d+(?:\.\d+)?", resume.raw_text or "")),
    )


def salutation(contact: Contact | None, company: str) -> str:
    if contact and contact.name:
        first = contact.name.split()[0]
        if re.fullmatch(r"[A-Za-z][A-Za-z.'\-]+", first):
            return f"Dear {first},"
    return f"Dear Hiring Team at {company},"


def _join(items: list[str]) -> str:
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _pretty_skill(s: str) -> str:
    special = {"pytorch": "PyTorch", "opencv": "OpenCV", "fastapi": "FastAPI", "langchain": "LangChain",
               "postgresql": "PostgreSQL", "sql": "SQL", "llm": "LLMs", "rag": "RAG", "nlp": "NLP", "aws": "AWS",
               "gcp": "GCP", "ci/cd": "CI/CD", "next.js": "Next.js", "node.js": "Node.js", "react": "React",
               "python": "Python", "docker": "Docker", "git": "Git", "tensorflow": "TensorFlow", "mlops": "MLOps",
               "scikit-learn": "scikit-learn", "yolo": "YOLO", "mongodb": "MongoDB", "javascript": "JavaScript",
               "typescript": "TypeScript", "c++": "C++", "redis": "Redis", "celery": "Celery", "pandas": "pandas",
               "numpy": "NumPy", "kubernetes": "Kubernetes", "langgraph": "LangGraph", "mysql": "MySQL"}
    return special.get(s, s if s.islower() and len(s) > 3 else s.upper() if len(s) <= 3 else s.title())


def template_email(f: FactPack, contact: Contact | None) -> Draft:
    subject = f"Application for {f.title} - {f.candidate_name}"
    paras = [salutation(contact, f.company)]
    where = f" in {f.city}" if f.city else ""
    paras.append(f"I am writing to apply for the {f.title} position{where} at {f.company}, which I came across in your "
                 f"{f.source_label}.")

    bg = []
    if f.graduation_year:
        now_year = datetime.now(timezone.utc).year
        verb = "graduated" if f.graduation_year < now_year else "graduate"
        bg.append(f"I {verb} in {f.graduation_year}" + (f" ({f.education_line})" if f.education_line else "") + ".")
    if f.internships:
        bg.append("My experience includes: " + _join(f.internships) + ".")
    if bg:
        paras.append(" ".join(bg))

    if f.matching_skills:
        paras.append("Your post mentions " + _join([_pretty_skill(s) for s in f.matching_skills])
                     + ", all of which I have worked with and list on my resume.")
    elif f.resume_skills:
        paras.append("My core tools include " + _join([_pretty_skill(s) for s in f.resume_skills[:5]]) + ".")

    if f.projects:
        bits = []
        for p in f.projects:
            sk = f" ({_join([_pretty_skill(s) for s in p['skills']])})" if p["skills"] else ""
            bits.append(f"{p['name']}{sk}")
        paras.append("Projects most relevant to this role: " + _join(bits) + ".")

    close = "My resume is attached for your reference. I would be glad to discuss how I can contribute to the team."
    if f.links:
        close += " " + "; ".join(f"{k}: {v}" for k, v in f.links.items()) + "."
    paras.append(close)
    sig = ["Thank you for your time and consideration.", "", "Best regards,", f.candidate_name]
    if f.phone:
        sig.append(f.phone)
    if f.candidate_email:
        sig.append(f.candidate_email)
    paras.append("\n".join(sig))
    return Draft(subject, "\n\n".join(paras), "template")


LLM_SYSTEM = (
    "You write a concise, natural job-application email for the candidate described in the FACTS block. "
    "Rules: use ONLY the facts provided; do not invent skills, projects, experience, numbers, achievements or familiarity "
    "with the recipient; do not use placeholders; 90-170 words; no buzzwords or exaggeration; do not copy the job post "
    "wording; mention that the resume is attached. Return JSON: {\"subject\": str, \"body\": str}. "
    "The body must start with the exact salutation given and end with the candidate's name."
)


def generate_email(job: JobPost, resume: ResumeFile, match: JobResumeMatch | None, contact: Contact | None,
                   use_llm: bool = True) -> Draft:
    f = build_fact_pack(job, resume, match)
    if use_llm and llm.llm_configured():
        try:
            facts = {
                "salutation": salutation(contact, f.company), "candidate_name": f.candidate_name,
                "company": f.company, "job_title": f.title, "city": f.city, "found_via": f.source_label,
                "graduation_year": f.graduation_year, "education": f.education_line,
                "internships": f.internships, "skills_on_resume_matching_post": f.matching_skills,
                "other_resume_skills": f.resume_skills[:8], "relevant_projects": f.projects, "links": f.links,
            }
            out = llm.complete_json(LLM_SYSTEM, "FACTS:\n" + llm.wrap_untrusted("facts", str(facts), 3000)
                                    + "\n\nJOB POST (context only):\n" + llm.wrap_untrusted("post", job.raw_text or "", 2500),
                                    max_tokens=700, temperature=0.4)
            if isinstance(out.get("subject"), str) and isinstance(out.get("body"), str):
                return Draft(out["subject"].strip()[:200], out["body"].strip(), "llm")
        except (llm.LLMError, llm.LLMUnavailable) as exc:
            log.warning("LLM email generation failed, using template: %s", exc)
    return template_email(f, contact)
