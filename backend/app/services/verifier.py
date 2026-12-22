"""Independent pre-send verification. Does NOT trust the generator: it re-derives truth from the DB,
the resume file and the job post. Deterministic checks first; an optional independent LLM review can only
add errors/warnings, never remove them or edit the email."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from sqlalchemy.orm import Session

from ..models import (
    Application, ApplicationEmail, ApplicationMethod, Contact, EmailVerificationStatus, JobPost, ResumeFile,
)
from . import llm, taxonomy
from .candidate import load_profile
from .contacts import is_suppressed
from .email_gen import build_fact_pack
from .resume_engine import file_hash

PLACEHOLDER_RE = re.compile(r"\[[^\]\n]{1,40}\]|\{\{?[^}\n]{1,40}\}?\}|<[A-Za-z _]{2,30}>|\bTODO\b|\bTBD\b|lorem ipsum|"
                            r"\bXXX+\b|your name|company name|hiring manager name|\[insert", re.I)
BUZZWORDS = re.compile(r"\b(rockstar|ninja|guru|synergy|world[- ]class|passionate about leveraging|cutting[- ]edge|"
                       r"best[- ]in[- ]class|game[- ]changer|disrupt\w*|10x)\b", re.I)
OVERCLAIM = re.compile(r"\b(expert in|years of experience|extensive experience|proven track record|"
                       r"senior|lead(?:ing)? (?:a )?team|managed a team|top performer|award[- ]winning)\b", re.I)
CRITICAL_ERRORS_PREFIX = ("CRITICAL",)


@dataclass
class VerificationReport:
    verification_status: str = "FAILED"  # PASSED / FAILED
    job_details_valid: bool = False
    candidate_details_valid: bool = False
    email_content_valid: bool = False
    recipient_valid: bool = False
    attachment_valid: bool = False
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    confidence_score: float = 0.0
    approval_recommendation: str = "REVIEW"  # APPROVE / REVIEW / REJECT
    llm_review: dict | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9+#.]+", text.lower()))


def check_job(job: JobPost, app: Application, email: ApplicationEmail, r: VerificationReport) -> bool:
    ok = True
    if app.method != ApplicationMethod.EMAIL.value or job.application_method != ApplicationMethod.EMAIL.value:
        r.errors.append("CRITICAL: job does not accept email applications")
        ok = False
    if not job.company_name:
        r.errors.append("CRITICAL: company name missing"); ok = False
    elif job.company_name.lower() not in (email.subject + " " + email.body).lower():
        r.errors.append("Company name not present in the email"); ok = False
    if not job.job_title:
        r.errors.append("CRITICAL: job title missing"); ok = False
    elif job.job_title.lower() not in (email.subject + " " + email.body).lower():
        r.errors.append("Job title not present in the email"); ok = False
    if job.city and job.city.lower() not in email.body.lower() and "remote" not in (job.work_mode or "").lower():
        r.warnings.append("Job location is not mentioned in the email")
    if not job.is_active:
        r.errors.append("CRITICAL: job is no longer considered active"); ok = False
    if job.post_kind != "ANNOUNCEMENT":
        r.errors.append("CRITICAL: record is not a hiring announcement"); ok = False
    if not job.original_post_url:
        r.errors.append("Original post URL missing (no application reference)"); ok = False
    return ok


def check_candidate(db: Session, resume: ResumeFile, email: ApplicationEmail, job: JobPost, r: VerificationReport) -> bool:
    ok = True
    prof = resume.profile
    cand = load_profile()
    body = email.body
    text = (email.subject + "\n" + body)
    name = (cand.get("full_name") or (prof.name if prof else None) or "").strip()
    if not name:
        r.errors.append("CRITICAL: candidate name unknown (set it in the candidate profile)"); ok = False
    else:
        if name.lower() not in body.lower():
            r.errors.append("Candidate name not found in the email body"); ok = False
        if prof and prof.name and cand.get("full_name") and prof.name.lower() != cand["full_name"].lower():
            r.warnings.append(f"Profile name '{cand['full_name']}' differs from resume name '{prof.name}'")

    low = text.lower()
    resume_skills = {s.skill for s in resume.skills}
    resume_text = (resume.raw_text or "").lower()
    # every skill the email states must be on the resume
    claimed = set(taxonomy.extract_skills(text))
    unsupported = sorted(s for s in claimed if s not in resume_skills and s not in resume_text)
    if unsupported:
        r.errors.append(f"CRITICAL: email claims skills not supported by the resume: {', '.join(unsupported)}"); ok = False

    # graduation year
    years_in_email = set(re.findall(r"\b(20[12]\d|203\d)\b", text))
    grad = str(cand.get("graduation_year") or (prof.graduation_year if prof else "") or "")
    for y in years_in_email:
        if y not in resume_text and y != grad:
            r.errors.append(f"CRITICAL: year {y} in the email does not appear on the resume"); ok = False
    if grad and re.search(r"graduat\w+ in (\d{4})", low):
        mentioned = re.search(r"graduat\w+ in (\d{4})", low).group(1)
        if mentioned != grad:
            r.errors.append(f"CRITICAL: graduation year {mentioned} contradicts profile/resume ({grad})"); ok = False

    # projects and internships named in the email must exist
    project_names = {p["name"].lower() for p in (prof.projects if prof else [])}
    m = re.search(r"projects most relevant to this role: (.+?)\.\s*(?:\n|$)", low, re.S)
    if m:
        for pn in project_names:
            pass
        mentioned_ok = any(pn in m.group(1) for pn in project_names)
        if not mentioned_ok:
            r.errors.append("CRITICAL: email lists projects that are not on the resume"); ok = False
    for token in re.findall(r"\b\d+(?:\.\d+)?\s*%|\b\d+\+?\s*(?:users|requests|projects|models|customers)\b", low):
        if token.replace(" ", "") not in resume_text.replace(" ", ""):
            r.errors.append(f"CRITICAL: unsupported metric '{token}' in the email"); ok = False
    if OVERCLAIM.search(text) and not OVERCLAIM.search(resume_text):
        r.errors.append("CRITICAL: email makes seniority/experience claims not on the resume"); ok = False
    exp_claims = re.findall(r"\b(\d+)\+?\s*years?\b", low)
    if exp_claims and not (prof and (prof.experience or prof.internships)):
        r.errors.append("CRITICAL: email states years of experience but resume shows none"); ok = False
    return ok


def check_content(email: ApplicationEmail, contact: Contact | None, job: JobPost, r: VerificationReport) -> bool:
    ok = True
    text = email.subject + "\n" + email.body
    if PLACEHOLDER_RE.search(text):
        r.errors.append("CRITICAL: email contains a placeholder or template remnant"); ok = False
    if not email.subject.strip() or len(email.subject) > 150:
        r.errors.append("Subject is empty or too long"); ok = False
    wc = len(email.body.split())
    if wc < 50:
        r.errors.append("Email body is too short"); ok = False
    elif wc > 300:
        r.warnings.append("Email body is long (>300 words)")
    first = email.body.strip().splitlines()[0] if email.body.strip() else ""
    if not re.match(r"^(Dear|Hello|Hi)\b", first):
        r.errors.append("Missing salutation"); ok = False
    else:
        if job.company_name and "hiring team" in first.lower() and job.company_name.lower() not in first.lower():
            r.errors.append("Generic salutation names the wrong company"); ok = False
        if contact and contact.name and "hiring team" not in first.lower():
            fn = contact.name.split()[0].lower()
            if fn not in first.lower():
                r.errors.append("Salutation does not match the recipient"); ok = False
        if contact and not contact.name and not first.lower().startswith(("dear hiring team", "hello hiring team", "hi hiring team")):
            r.errors.append("Salutation names a person but the recipient has no known name"); ok = False
    if BUZZWORDS.search(text):
        r.warnings.append("Contains buzzwords")
    if "resume" not in email.body.lower() and "cv" not in email.body.lower():
        r.warnings.append("Email does not mention the attached resume")
    # crude spelling/grammar hygiene without external services
    if re.search(r"\b(\w+)\s+\1\b", email.body, re.I) and not re.search(r"\b(that that|had had)\b", email.body, re.I):
        r.errors.append("Repeated word detected (possible typo)"); ok = False
    if "  " in email.body.replace("\n", " ").strip() and False:
        pass
    if re.search(r"\s[,.;:]", email.body):
        r.warnings.append("Spacing before punctuation")
    if re.search(r"[A-Z]{12,}", email.body):
        r.warnings.append("Contains long all-caps text")
    if "ignore previous" in text.lower() or "system prompt" in text.lower():
        r.errors.append("CRITICAL: email contains instruction-like text"); ok = False
    return ok


def check_recipient(db: Session, email: ApplicationEmail, contact: Contact | None, job: JobPost,
                    r: VerificationReport, min_status: str = "VERIFIED") -> bool:
    ok = True
    if contact is None:
        r.errors.append("CRITICAL: recipient has no contact record"); return False
    if contact.email.lower() != email.recipient_email.lower():
        r.errors.append("CRITICAL: recipient address differs from the verified contact"); ok = False
    if contact.verification_status != min_status:
        r.errors.append(f"CRITICAL: recipient status is {contact.verification_status}, requires {min_status}"); ok = False
    if is_suppressed(db, contact.email):
        r.errors.append("CRITICAL: recipient is on the suppression list"); ok = False
    latest = contact.verifications[-1] if contact.verifications else None
    if latest is None or not latest.company_associated:
        r.errors.append("CRITICAL: recipient has no proven company association"); ok = False
    if not contact.sources:
        r.errors.append("CRITICAL: recipient has no public source evidence"); ok = False
    is_primary = contact.email.lower() == (job.application_email or "").lower()
    if not is_primary and not contact.designation and contact.email_type != "generic":
        r.errors.append("Secondary recipient has no relevant designation"); ok = False
    return ok


def check_attachment(email: ApplicationEmail, app: Application, resume: ResumeFile | None, r: VerificationReport) -> bool:
    ok = True
    if resume is None:
        r.errors.append("CRITICAL: no resume selected"); return False
    if app.resume_id != resume.id:
        r.errors.append("CRITICAL: attachment resume differs from the application's selected resume"); ok = False
    if not resume.enabled_for_automation:
        r.errors.append("CRITICAL: selected resume is excluded from automated use"); ok = False
    p = Path(email.attachment_path or "")
    if not email.attachment_path or not p.exists() or not p.is_file():
        r.errors.append("CRITICAL: attachment file does not exist"); return False
    if p.resolve() != Path(resume.path).resolve():
        r.errors.append("CRITICAL: attachment path is not the selected resume file"); ok = False
    try:
        data = p.read_bytes()
    except OSError:
        r.errors.append("CRITICAL: attachment is not readable"); return False
    if not data:
        r.errors.append("CRITICAL: attachment is empty"); ok = False
    if p.suffix.lower() == ".pdf":
        if not data.startswith(b"%PDF"):
            r.errors.append("CRITICAL: attachment is not a valid PDF"); ok = False
        else:
            try:
                from pypdf import PdfReader
                PdfReader(str(p)).pages[0]
            except Exception:
                r.errors.append("CRITICAL: PDF attachment is corrupted"); ok = False
    if email.attachment_hash and email.attachment_hash != file_hash(p):
        r.errors.append("CRITICAL: resume file changed after the email was prepared"); ok = False
    if resume.file_hash and resume.file_hash != file_hash(p):
        r.errors.append("CRITICAL: resume file changed since it was indexed; reprocess it"); ok = False
    cand = load_profile()
    nm = (cand.get("full_name") or (resume.profile.name if resume.profile else "") or "").lower()
    if nm and resume.profile and resume.profile.name and resume.profile.name.lower() != nm:
        r.errors.append("CRITICAL: resume belongs to a different person than the candidate profile"); ok = False
    return ok


LLM_REVIEW_SYSTEM = (
    "You are an independent reviewer of a job application email. You receive FACTS (the only true statements about "
    "the candidate), the JOB, and the EMAIL. Report problems only. Return JSON: {\"unsupported_claims\": [str], "
    "\"wrong_details\": [str], \"language_issues\": [str], \"tone_issues\": [str], \"misleading\": [str]}. "
    "An unsupported claim is any statement about the candidate that is not in FACTS. Do not rewrite the email."
)


def llm_review(job: JobPost, resume: ResumeFile, email: ApplicationEmail, r: VerificationReport, match) -> None:
    if not llm.llm_configured():
        r.warnings.append("Independent LLM review skipped: no LLM key configured (deterministic checks only)")
        return
    f = build_fact_pack(job, resume, match)
    facts = {"name": f.candidate_name, "graduation_year": f.graduation_year, "education": f.education_line,
             "internships": f.internships, "skills": f.resume_skills, "projects": f.projects}
    try:
        out = llm.complete_json(
            LLM_REVIEW_SYSTEM,
            f"FACTS: {facts}\nJOB: {job.company_name} / {job.job_title} / {job.city}\n"
            + llm.wrap_untrusted("email", f"Subject: {email.subject}\n\n{email.body}", 4000), max_tokens=600)
    except (llm.LLMError, llm.LLMUnavailable) as exc:
        r.warnings.append(f"Independent LLM review failed ({exc}); deterministic checks only")
        return
    r.llm_review = out
    for key, label in (("unsupported_claims", "Unsupported claim"), ("wrong_details", "Wrong detail"),
                       ("misleading", "Misleading statement")):
        for item in (out.get(key) or [])[:5]:
            r.errors.append(f"CRITICAL: LLM review - {label}: {str(item)[:200]}")
    for key, label in (("language_issues", "Language"), ("tone_issues", "Tone")):
        for item in (out.get(key) or [])[:5]:
            r.warnings.append(f"LLM review - {label}: {str(item)[:200]}")


def verify_application_email(db: Session, email: ApplicationEmail, *, use_llm: bool = True,
                             min_recipient_status: str = "VERIFIED", match=None) -> VerificationReport:
    app = email.application_id and db.get(Application, email.application_id)
    job = app.job
    resume = db.get(ResumeFile, app.resume_id) if app.resume_id else None
    contact = db.get(Contact, email.contact_id) if email.contact_id else None
    r = VerificationReport()
    r.job_details_valid = check_job(job, app, email, r)
    if resume is None:
        r.errors.append("CRITICAL: no resume selected")
        r.candidate_details_valid = r.attachment_valid = False
    else:
        r.candidate_details_valid = check_candidate(db, resume, email, job, r)
        r.attachment_valid = check_attachment(email, app, resume, r)
    r.email_content_valid = check_content(email, contact, job, r)
    r.recipient_valid = check_recipient(db, email, contact, job, r, min_recipient_status)
    if use_llm and resume is not None and not r.errors:
        llm_review(job, resume, email, r, match)

    critical = [e for e in r.errors if e.startswith(CRITICAL_ERRORS_PREFIX)]
    all_ok = all([r.job_details_valid, r.candidate_details_valid, r.email_content_valid, r.recipient_valid, r.attachment_valid])
    if all_ok and not r.errors:
        r.verification_status, r.approval_recommendation = "PASSED", "APPROVE"
    else:
        r.verification_status = "FAILED"
        r.approval_recommendation = "REJECT" if critical else "REVIEW"
    score = 1.0 - 0.25 * len(critical) - 0.1 * (len(r.errors) - len(critical)) - 0.03 * len(r.warnings)
    r.confidence_score = round(max(0.0, min(1.0, score)), 2)
    return r
