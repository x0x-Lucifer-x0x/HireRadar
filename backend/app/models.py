"""SQLAlchemy models. Portable across PostgreSQL (prod) and SQLite (tests)."""
from __future__ import annotations

import enum
from datetime import date, datetime, timezone

from sqlalchemy import (
    JSON, Boolean, Date, DateTime, false, Float, ForeignKey, Index, Integer, LargeBinary, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base, EmbeddingVector


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TZDateTime(DateTime):
    def __init__(self):
        super().__init__(timezone=True)


# ---------------- Enums (stored as strings) ----------------
class ApplicationMethod(str, enum.Enum):
    EMAIL = "EMAIL"
    LINK = "LINK"
    UNKNOWN = "UNKNOWN"


class PostKind(str, enum.Enum):
    ANNOUNCEMENT = "ANNOUNCEMENT"
    LISTING = "LISTING"
    DISCUSSION = "DISCUSSION"
    IRRELEVANT = "IRRELEVANT"


class ApplicationStatus(str, enum.Enum):
    NEW = "NEW"
    PROCESSING = "PROCESSING"
    MATCHED = "MATCHED"
    CONTACT_DISCOVERED = "CONTACT_DISCOVERED"
    VERIFICATION_FAILED = "VERIFICATION_FAILED"
    READY_TO_SEND = "READY_TO_SEND"
    SENT = "SENT"
    SEND_FAILED = "SEND_FAILED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    REPLIED = "REPLIED"
    CLOSED = "CLOSED"
    # link-application states
    SAVED = "SAVED"
    APPLIED = "APPLIED"
    NOT_INTERESTED = "NOT_INTERESTED"


class EmailVerificationStatus(str, enum.Enum):
    VERIFIED = "VERIFIED"
    PROBABLY_VALID = "PROBABLY_VALID"
    ACCEPT_ALL = "ACCEPT_ALL"
    UNKNOWN = "UNKNOWN"
    INVALID = "INVALID"
    UNSUPPORTED_DOMAIN = "UNSUPPORTED_DOMAIN"


class ReplyClass(str, enum.Enum):
    INTERVIEW = "INTERVIEW_INVITATION"
    ASSESSMENT = "ASSESSMENT_TEST"
    INFO_REQUEST = "REQUEST_FOR_INFORMATION"
    REJECTION = "REJECTION"
    GENERAL = "GENERAL_RESPONSE"
    UNCLEAR = "UNCLEAR"


# ---------------- Users / profile ----------------
class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(String(320), unique=True)
    display_name: Mapped[str | None] = mapped_column(String(200))
    gmail_address: Mapped[str | None] = mapped_column(String(320))
    gmail_token_encrypted: Mapped[str | None] = mapped_column(Text)
    gmail_connected_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    gmail_auth_ok: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class CandidateProfile(Base):
    __tablename__ = "candidate_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    full_name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(50))
    github_url: Mapped[str | None] = mapped_column(String(500))
    linkedin_url: Mapped[str | None] = mapped_column(String(500))
    portfolio_url: Mapped[str | None] = mapped_column(String(500))
    graduation_year: Mapped[int | None] = mapped_column(Integer)
    preferred_cities: Mapped[list | None] = mapped_column(JSON)
    max_experience_years: Mapped[float] = mapped_column(Float, default=3.0)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)


# ---------------- Resumes ----------------
class ResumeFile(Base):
    __tablename__ = "resume_files"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str] = mapped_column(String(500))
    path: Mapped[str] = mapped_column(String(1000), unique=True)
    file_hash: Mapped[str] = mapped_column(String(64), index=True)
    file_type: Mapped[str] = mapped_column(String(20))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    raw_text: Mapped[str | None] = mapped_column(Text)
    enabled_for_automation: Mapped[bool] = mapped_column(Boolean, default=True)
    tags: Mapped[list | None] = mapped_column(JSON)  # auto + manual tags
    manual_tags: Mapped[list | None] = mapped_column(JSON)  # user-edited override, if set
    index_status: Mapped[str] = mapped_column(String(30), default="PENDING")  # PENDING/INDEXED/FAILED/MISSING
    last_error: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)

    profile: Mapped["ResumeExtractedProfile | None"] = relationship(
        back_populates="resume", uselist=False, cascade="all, delete-orphan"
    )
    skills: Mapped[list["ResumeSkill"]] = relationship(cascade="all, delete-orphan")
    embeddings: Mapped[list["ResumeEmbedding"]] = relationship(cascade="all, delete-orphan")


class ResumeExtractedProfile(Base):
    __tablename__ = "resume_extracted_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resume_files.id", ondelete="CASCADE"), unique=True)
    name: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    education: Mapped[list | None] = mapped_column(JSON)
    graduation_year: Mapped[int | None] = mapped_column(Integer)
    languages: Mapped[list | None] = mapped_column(JSON)
    frameworks: Mapped[list | None] = mapped_column(JSON)
    projects: Mapped[list | None] = mapped_column(JSON)  # [{name, text}]
    internships: Mapped[list | None] = mapped_column(JSON)
    experience: Mapped[list | None] = mapped_column(JSON)
    certifications: Mapped[list | None] = mapped_column(JSON)
    achievements: Mapped[list | None] = mapped_column(JSON)
    keywords: Mapped[list | None] = mapped_column(JSON)
    suitability: Mapped[dict | None] = mapped_column(JSON)  # {tag: score}
    extractor: Mapped[str] = mapped_column(String(50), default="heuristic")
    resume: Mapped[ResumeFile] = relationship(back_populates="profile")


class ResumeSkill(Base):
    __tablename__ = "resume_skills"
    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resume_files.id", ondelete="CASCADE"), index=True)
    skill: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(40), default="technical")
    __table_args__ = (UniqueConstraint("resume_id", "skill", name="uq_resume_skill"),)


class ResumeEmbedding(Base):
    __tablename__ = "resume_embeddings"
    id: Mapped[int] = mapped_column(primary_key=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resume_files.id", ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(30))  # skills/projects/experience/education/overall
    model_name: Mapped[str] = mapped_column(String(200))
    vector: Mapped[list] = mapped_column(EmbeddingVector())
    __table_args__ = (UniqueConstraint("resume_id", "section", name="uq_resume_embedding_section"),)


# ---------------- Companies / jobs ----------------
class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(300))
    normalized_name: Mapped[str] = mapped_column(String(300), unique=True)
    domain: Mapped[str | None] = mapped_column(String(255), index=True)
    website: Mapped[str | None] = mapped_column(String(500))
    domain_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    credibility_notes: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class SourceProvider(Base):
    __tablename__ = "source_providers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(30))  # search / social / rss / community
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    monthly_quota: Mapped[int | None] = mapped_column(Integer)
    requests_used: Mapped[int] = mapped_column(Integer, default=0)
    cost_estimate_usd: Mapped[float] = mapped_column(Float, default=0.0)
    last_used_at: Mapped[datetime | None] = mapped_column(TZDateTime())


class JobSource(Base):
    """A concrete monitored source (an RSS feed URL, a company careers page, a subreddit...)."""
    __tablename__ = "job_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    adapter: Mapped[str] = mapped_column(String(60))
    label: Mapped[str] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(String(1000))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("adapter", "url", name="uq_job_source"),)


class DiscoveryQuery(Base):
    __tablename__ = "discovery_queries"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("scheduler_runs.id"), index=True)
    provider: Mapped[str] = mapped_column(String(60))
    query_text: Mapped[str] = mapped_column(Text)
    result_count: Mapped[int] = mapped_column(Integer, default=0)
    new_posts: Mapped[int] = mapped_column(Integer, default=0)
    cached: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class JobPost(Base):
    __tablename__ = "job_posts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    company_name: Mapped[str | None] = mapped_column(String(300), index=True)
    job_title: Mapped[str | None] = mapped_column(String(300), index=True)
    normalized_title: Mapped[str | None] = mapped_column(String(300))
    job_category: Mapped[str | None] = mapped_column(String(100), index=True)
    job_description: Mapped[str | None] = mapped_column(Text)
    required_skills: Mapped[list | None] = mapped_column(JSON)
    experience_requirement: Mapped[str | None] = mapped_column(String(200))
    experience_min_years: Mapped[float | None] = mapped_column(Float)
    experience_max_years: Mapped[float | None] = mapped_column(Float)
    fresher_eligible: Mapped[bool | None] = mapped_column(Boolean)
    education_requirement: Mapped[str | None] = mapped_column(String(300))
    graduation_year: Mapped[str | None] = mapped_column(String(50))
    city: Mapped[str | None] = mapped_column(String(100), index=True)  # normalized hub
    location_raw: Mapped[str | None] = mapped_column(String(300))
    work_mode: Mapped[str | None] = mapped_column(String(30))
    salary: Mapped[str | None] = mapped_column(String(200))
    employment_type: Mapped[str | None] = mapped_column(String(50))
    application_method: Mapped[str] = mapped_column(String(20), default=ApplicationMethod.UNKNOWN.value, index=True)
    application_email: Mapped[str | None] = mapped_column(String(320))
    application_url: Mapped[str | None] = mapped_column(String(2000))
    supplementary_email: Mapped[str | None] = mapped_column(String(320))
    supplementary_url: Mapped[str | None] = mapped_column(String(2000))
    original_post_url: Mapped[str] = mapped_column(String(2000))
    canonical_url: Mapped[str] = mapped_column(String(2000))
    source_post_id: Mapped[str | None] = mapped_column(String(200))
    source_name: Mapped[str] = mapped_column(String(60), index=True)
    post_author: Mapped[str | None] = mapped_column(String(300))
    official_company_domain: Mapped[str | None] = mapped_column(String(255))
    published_at: Mapped[datetime | None] = mapped_column(TZDateTime(), index=True)
    published_at_source: Mapped[str | None] = mapped_column(String(40))  # 'post' / 'unknown'
    discovered_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)
    post_kind: Mapped[str] = mapped_column(String(20), default=PostKind.IRRELEVANT.value)
    credibility_score: Mapped[float | None] = mapped_column(Float)
    extraction_confidence: Mapped[float | None] = mapped_column(Float)
    content_fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    dedup_key: Mapped[str] = mapped_column(String(64), index=True)
    repost_of_id: Mapped[int | None] = mapped_column(ForeignKey("job_posts.id"))
    raw_text: Mapped[str | None] = mapped_column(Text)
    needs_manual_content: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence: Mapped[dict | None] = mapped_column(JSON)  # field -> source url/snippet
    review_reasons: Mapped[list | None] = mapped_column(JSON)
    is_relevant: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    pipeline_history: Mapped[list | None] = mapped_column(JSON)
    processed_at: Mapped[datetime | None] = mapped_column(TZDateTime())

    company: Mapped[Company | None] = relationship()
    requirements: Mapped[list["JobRequirement"]] = relationship(cascade="all, delete-orphan")
    classifications: Mapped[list["JobClassification"]] = relationship(cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("canonical_url", name="uq_job_canonical_url"),
        Index("ix_job_source_post", "source_name", "source_post_id"),
        Index("ix_job_company_title_city", "company_name", "normalized_title", "city"),
    )


class JobRequirement(Base):
    __tablename__ = "job_requirements"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_posts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # skill / education / experience / preferred
    value: Mapped[str] = mapped_column(String(300))


class JobClassification(Base):
    __tablename__ = "job_classifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_posts.id", ondelete="CASCADE"), index=True)
    post_kind: Mapped[str] = mapped_column(String(20))
    role_in_scope: Mapped[bool] = mapped_column(Boolean)
    fresher_suitable: Mapped[bool | None] = mapped_column(Boolean)
    in_target_city: Mapped[bool | None] = mapped_column(Boolean)
    active: Mapped[bool | None] = mapped_column(Boolean)
    suspicious: Mapped[bool] = mapped_column(Boolean, default=False)
    reasons: Mapped[list | None] = mapped_column(JSON)
    classifier: Mapped[str] = mapped_column(String(40), default="heuristic")
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class JobResumeMatch(Base):
    __tablename__ = "job_resume_matches"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_posts.id", ondelete="CASCADE"), index=True)
    resume_id: Mapped[int] = mapped_column(ForeignKey("resume_files.id", ondelete="CASCADE"), index=True)
    score: Mapped[float] = mapped_column(Float, index=True)
    breakdown: Mapped[dict | None] = mapped_column(JSON)
    matching_skills: Mapped[list | None] = mapped_column(JSON)
    missing_skills: Mapped[list | None] = mapped_column(JSON)
    relevant_projects: Mapped[list | None] = mapped_column(JSON)
    relevant_experience: Mapped[list | None] = mapped_column(JSON)
    eligibility_status: Mapped[str] = mapped_column(String(30))
    explanation: Mapped[str | None] = mapped_column(Text)
    is_selected: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    __table_args__ = (UniqueConstraint("job_id", "resume_id", name="uq_job_resume"),)


# ---------------- Contacts ----------------
class Contact(Base):
    __tablename__ = "contacts"
    id: Mapped[int] = mapped_column(primary_key=True)
    company_id: Mapped[int | None] = mapped_column(ForeignKey("companies.id"), index=True)
    name: Mapped[str | None] = mapped_column(String(200))
    designation: Mapped[str | None] = mapped_column(String(200))
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    company_name: Mapped[str | None] = mapped_column(String(300))
    email_type: Mapped[str | None] = mapped_column(String(30))  # personal / generic / careers
    verification_status: Mapped[str] = mapped_column(String(30), default=EmailVerificationStatus.UNKNOWN.value)
    confidence_score: Mapped[float | None] = mapped_column(Float)
    discovery_source: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    sources: Mapped[list["ContactSource"]] = relationship(cascade="all, delete-orphan")
    verifications: Mapped[list["ContactVerification"]] = relationship(cascade="all, delete-orphan")


class ContactSource(Base):
    __tablename__ = "contact_sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("job_posts.id"))
    source_url: Mapped[str] = mapped_column(String(2000))
    snippet: Mapped[str | None] = mapped_column(Text)
    discovery_source: Mapped[str] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class ContactVerification(Base):
    __tablename__ = "contact_verifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(30))
    layers: Mapped[dict | None] = mapped_column(JSON)
    company_associated: Mapped[bool] = mapped_column(Boolean, default=False)
    provider: Mapped[str | None] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


# ---------------- Applications ----------------
class Application(Base):
    __tablename__ = "applications"
    id: Mapped[int] = mapped_column(primary_key=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("job_posts.id"), index=True)
    resume_id: Mapped[int | None] = mapped_column(ForeignKey("resume_files.id"))
    match_id: Mapped[int | None] = mapped_column(ForeignKey("job_resume_matches.id"))
    method: Mapped[str] = mapped_column(String(20), index=True)
    status: Mapped[str] = mapped_column(String(30), default=ApplicationStatus.NEW.value, index=True)
    review_reasons: Mapped[list | None] = mapped_column(JSON)
    notes: Mapped[str | None] = mapped_column(Text)
    applied_at: Mapped[datetime | None] = mapped_column(TZDateTime())  # link applications
    sent_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)

    job: Mapped[JobPost] = relationship()
    resume: Mapped[ResumeFile | None] = relationship()
    emails: Mapped[list["ApplicationEmail"]] = relationship(cascade="all, delete-orphan")
    events: Mapped[list["ApplicationEvent"]] = relationship(cascade="all, delete-orphan")

    __table_args__ = (UniqueConstraint("job_id", name="uq_application_job"),
                  Index("ix_application_method_status", "method", "status"))


class ApplicationEmail(Base):
    """One email per recipient (never shared CC)."""
    __tablename__ = "application_emails"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("contacts.id"))
    recipient_email: Mapped[str] = mapped_column(String(320), index=True)
    recipient_name: Mapped[str | None] = mapped_column(String(200))
    subject: Mapped[str] = mapped_column(String(500))
    body: Mapped[str] = mapped_column(Text)
    attachment_path: Mapped[str | None] = mapped_column(String(1000))
    attachment_hash: Mapped[str | None] = mapped_column(String(64))
    generator: Mapped[str] = mapped_column(String(40), default="template")
    status: Mapped[str] = mapped_column(String(30), default="DRAFT")  # DRAFT/VERIFIED/BLOCKED/SENT/SEND_FAILED
    gmail_message_id: Mapped[str | None] = mapped_column(String(100))
    gmail_thread_id: Mapped[str | None] = mapped_column(String(100), index=True)
    rfc_message_id: Mapped[str | None] = mapped_column(String(300), index=True)
    sent_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    manually_approved: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    approved_codes: Mapped[list | None] = mapped_column(JSON)
    approved_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)

    verification_reports: Mapped[list["EmailVerificationReport"]] = relationship(cascade="all, delete-orphan")
    attempts: Mapped[list["EmailSendAttempt"]] = relationship(cascade="all, delete-orphan")

    # Hard duplicate protection: one initial email per application per recipient.
    __table_args__ = (UniqueConstraint("application_id", "recipient_email", name="uq_app_recipient"),)


class EmailVerificationReport(Base):
    __tablename__ = "email_verification_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_email_id: Mapped[int] = mapped_column(ForeignKey("application_emails.id", ondelete="CASCADE"), index=True)
    verification_status: Mapped[str] = mapped_column(String(20))
    job_details_valid: Mapped[bool] = mapped_column(Boolean)
    candidate_details_valid: Mapped[bool] = mapped_column(Boolean)
    email_content_valid: Mapped[bool] = mapped_column(Boolean)
    recipient_valid: Mapped[bool] = mapped_column(Boolean)
    attachment_valid: Mapped[bool] = mapped_column(Boolean)
    errors: Mapped[list | None] = mapped_column(JSON)
    warnings: Mapped[list | None] = mapped_column(JSON)
    confidence_score: Mapped[float] = mapped_column(Float)
    approval_recommendation: Mapped[str] = mapped_column(String(20))
    llm_review: Mapped[dict | None] = mapped_column(JSON)
    findings: Mapped[list | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class EmailSendAttempt(Base):
    __tablename__ = "email_send_attempts"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_email_id: Mapped[int] = mapped_column(ForeignKey("application_emails.id", ondelete="CASCADE"), index=True)
    outcome: Mapped[str] = mapped_column(String(30))  # SENT / FAILED / BLOCKED / RETRY
    error: Mapped[str | None] = mapped_column(Text)
    gmail_message_id: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class EmailReply(Base):
    __tablename__ = "email_replies"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_email_id: Mapped[int | None] = mapped_column(ForeignKey("application_emails.id"), index=True)
    gmail_message_id: Mapped[str] = mapped_column(String(100), unique=True)
    gmail_thread_id: Mapped[str | None] = mapped_column(String(100), index=True)
    from_address: Mapped[str | None] = mapped_column(String(320))
    subject: Mapped[str | None] = mapped_column(String(500))
    snippet: Mapped[str | None] = mapped_column(Text)
    classification: Mapped[str] = mapped_column(String(40), default=ReplyClass.UNCLEAR.value)
    received_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


class ApplicationEvent(Base):
    __tablename__ = "application_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[int] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    event_type: Mapped[str] = mapped_column(String(50))
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)


# ---------------- Operations ----------------
class SchedulerRun(Base):
    __tablename__ = "scheduler_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_key: Mapped[str] = mapped_column(String(100), unique=True)  # e.g. "discovery:2026-12-16T08:30" => no duplicates
    kind: Mapped[str] = mapped_column(String(30))
    trigger: Mapped[str] = mapped_column(String(20))  # scheduled / manual / catchup
    status: Mapped[str] = mapped_column(String(20), default="RUNNING")
    started_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(TZDateTime())
    stats: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class SuppressionEntry(Base):
    __tablename__ = "suppression_list"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(10))  # email / domain
    value: Mapped[str] = mapped_column(String(320))
    reason: Mapped[str | None] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow)
    __table_args__ = (UniqueConstraint("kind", "value", name="uq_suppression"),)


class SystemSetting(Base):
    __tablename__ = "system_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict | list | str | int | float | bool | None] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    actor: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(100), index=True)
    entity: Mapped[str | None] = mapped_column(String(60))
    entity_id: Mapped[str | None] = mapped_column(String(60))
    detail: Mapped[dict | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, index=True)


class StoredFile(Base):
    """Small user files (resumes, candidate profile) kept in the database so stateless runners (e.g. GitHub Actions)
    can restore them. Never overwritten silently: restoring writes only files that are missing on disk."""
    __tablename__ = "stored_files"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)   # "resume:<id>" or "profile"
    filename: Mapped[str] = mapped_column(String(500))
    content: Mapped[bytes] = mapped_column(LargeBinary)
    sha256: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(TZDateTime(), default=utcnow, onupdate=utcnow)


class QueryCacheEntry(Base):
    """Search-result cache that survives between stateless runs (replaces Redis in free cloud mode)."""
    __tablename__ = "query_cache"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    payload: Mapped[str] = mapped_column(Text)
    expires_at: Mapped[datetime] = mapped_column(TZDateTime(), index=True)

class ApiUsageDay(Base):
    __tablename__ = "api_usage_days"
    __table_args__ = (UniqueConstraint("provider", "day", name="uq_api_usage_provider_day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(60), index=True)
    day: Mapped[date] = mapped_column(Date, index=True)
    requests: Mapped[int] = mapped_column(Integer, default=0)
    tokens_in: Mapped[int] = mapped_column(Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(Integer, default=0)
    credits: Mapped[int] = mapped_column(Integer, default=0)
    errors: Mapped[int] = mapped_column(Integer, default=0)
    rate_limited: Mapped[int] = mapped_column(Integer, default=0)


class ApiControl(Base):
    __tablename__ = "api_controls"
    provider: Mapped[str] = mapped_column(String(60), primary_key=True)
    limit_unit: Mapped[str] = mapped_column(String(20), default="requests")
    limit_value: Mapped[int | None] = mapped_column(Integer)
    period: Mapped[str] = mapped_column(String(10), default="month")
    warn_pct: Mapped[int] = mapped_column(Integer, default=90)
    auto_stop: Mapped[bool] = mapped_column(Boolean, default=True)
    limit_is_estimate: Mapped[bool] = mapped_column(Boolean, default=True)
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)
    disabled_reason: Mapped[str | None] = mapped_column(String(300))
    disabled_at: Mapped[datetime | None] = mapped_column(TZDateTime())