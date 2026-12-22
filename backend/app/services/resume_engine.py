"""Resume intelligence: scan -> parse -> structure -> tag -> embed. Originals are never modified."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from ..config import get_settings
from ..models import (
    ResumeEmbedding, ResumeExtractedProfile, ResumeFile, ResumeSkill,
)
from ..security import safe_filename, unique_path, validate_upload
from . import taxonomy
from .common import audit
from .embeddings import get_embedder
from .resume_parser import SUPPORTED, ResumeParseError, extract_text

log = logging.getLogger(__name__)

SECTION_HEADS = {
    "education": r"education|academic(?:s| background)?|qualifications?",
    "skills": r"(?:technical |core )?skills?(?: & tools| and tools)?|technologies|tech stack|tools",
    "projects": r"(?:academic |personal |key |selected )?projects?",
    "experience": r"(?:work |professional )?experience|employment|work history",
    "internships": r"internships?",
    "certifications": r"certifications?|certificates?|courses?",
    "achievements": r"achievements?|awards?|honou?rs|accomplishments|extra-?curriculars?|positions? of responsibility",
}
_HEAD_RE = {k: re.compile(rf"^\s*(?:#+\s*)?(?:{v})\s*:?\s*$", re.I) for k, v in SECTION_HEADS.items()}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
YEAR_RE = re.compile(r"\b(20[12]\d|203\d)\b")
BULLET_RE = re.compile(r"^\s*(?:[-*•▪●◦‣]|\d+[.)])\s+")


# ---------------------------------------------------------------- structure extraction
def split_sections(text: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for line in text.splitlines():
        stripped = line.strip().strip("*_")
        matched = None
        if 0 < len(stripped) <= 40:
            for name, rx in _HEAD_RE.items():
                if rx.match(stripped):
                    matched = name
                    break
        if matched:
            current = matched
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _items(block: str) -> list[dict]:
    """Group a section into items: a non-bullet line starts an item, bullets attach to it."""
    items: list[dict] = []
    cur: dict | None = None
    for raw in block.splitlines():
        line = raw.strip()
        if not line:
            continue
        if BULLET_RE.match(line):
            body = BULLET_RE.sub("", line)
            if cur is None:
                cur = {"name": body[:80], "text": body}
                items.append(cur)
            else:
                cur["text"] += " " + body
        else:
            cur = {"name": line[:120], "text": line}
            items.append(cur)
    return items


def _guess_name(header: str, full: str) -> str | None:
    for line in (header or full).splitlines()[:8]:
        s = line.strip().strip("#*_ ")
        if not s or EMAIL_RE.search(s) or re.search(r"\d{5,}", s) or "http" in s.lower():
            continue
        words = s.split()
        if 2 <= len(words) <= 4 and all(re.fullmatch(r"[A-Za-z.'\-]+", w) for w in words):
            return " ".join(w.capitalize() if w.isupper() else w for w in words)
    return None


def _graduation_year(education: str) -> int | None:
    years = [int(y) for y in YEAR_RE.findall(education)]
    if not years:
        return None
    # ranges like "2022 - 2027" or "Expected 2027": graduation is the latest year in the section
    return max(years)


def extract_profile_heuristic(text: str) -> dict:
    sec = split_sections(text)
    skills = taxonomy.extract_skills(text)
    skills_block = sec.get("skills", "")
    block_skills = taxonomy.extract_skills(skills_block) if skills_block else []
    ordered = block_skills + [s for s in skills if s not in block_skills]

    emails = EMAIL_RE.findall(sec.get("header", "") or text)
    projects = _items(sec.get("projects", ""))
    interns = _items(sec.get("internships", ""))
    exp = _items(sec.get("experience", ""))
    certs = [i["name"] for i in _items(sec.get("certifications", ""))]
    ach = [i["text"][:300] for i in _items(sec.get("achievements", ""))]
    edu_items = _items(sec.get("education", ""))
    grad = _graduation_year(sec.get("education", ""))

    categories: dict[str, list[str]] = {}
    for s in ordered:
        categories.setdefault(taxonomy.skill_category(s), []).append(s)

    return {
        "name": _guess_name(sec.get("header", ""), text),
        "email": emails[0] if emails else None,
        "education": [i["text"][:300] for i in edu_items],
        "graduation_year": grad,
        "skills": ordered,
        "languages": categories.get("language", []),
        "frameworks": categories.get("framework", []) + categories.get("ai", []),
        "projects": [{"name": p["name"], "text": p["text"][:800]} for p in projects],
        "internships": [{"name": i["name"], "text": i["text"][:800]} for i in interns],
        "experience": [{"name": i["name"], "text": i["text"][:800]} for i in exp],
        "certifications": certs,
        "achievements": ach,
        "keywords": ordered[:40],
        "sections": sec,
    }


def compute_suitability(skills: list[str], text: str) -> dict[str, float]:
    have = set(skills)
    low = text.lower()
    out: dict[str, float] = {}
    for tag, evidence in taxonomy.TAG_RULES.items():
        hits = sum(1 for e in evidence if e in have or e in low)
        out[tag] = round(hits / max(1, min(len(evidence), 5)), 2)
    return {k: min(v, 1.0) for k, v in out.items()}


def derive_tags(suitability: dict[str, float], threshold: float = 0.4) -> list[str]:
    return [t for t, v in sorted(suitability.items(), key=lambda kv: -kv[1]) if v >= threshold]


# ---------------------------------------------------------------- persistence
def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def effective_tags(resume: ResumeFile) -> list[str]:
    return list(resume.manual_tags if resume.manual_tags is not None else (resume.tags or []))


def section_texts(profile: ResumeExtractedProfile, raw_text: str) -> dict[str, str]:
    skills = ", ".join((profile.keywords or []))
    projects = "\n".join(f"{p['name']}: {p['text']}" for p in (profile.projects or []))
    exp = "\n".join(f"{p['name']}: {p['text']}" for p in ((profile.internships or []) + (profile.experience or [])))
    edu = "\n".join(profile.education or [])
    return {"skills": skills, "projects": projects, "experience": exp, "education": edu, "overall": raw_text[:6000]}


def process_resume(db: Session, resume: ResumeFile) -> ResumeFile:
    """Parse and index one resume file. Failures are recorded on the row, never raised to callers."""
    path = Path(resume.path)
    try:
        text = extract_text(path)
        data = extract_profile_heuristic(text)
        resume.raw_text = text
        resume.file_hash = file_hash(path)

        prof = resume.profile or ResumeExtractedProfile(resume_id=resume.id)
        prof.name = data["name"]
        prof.email = data["email"]
        prof.education = data["education"]
        prof.graduation_year = data["graduation_year"]
        prof.languages = data["languages"]
        prof.frameworks = data["frameworks"]
        prof.projects = data["projects"]
        prof.internships = data["internships"]
        prof.experience = data["experience"]
        prof.certifications = data["certifications"]
        prof.achievements = data["achievements"]
        prof.keywords = data["keywords"]
        prof.suitability = compute_suitability(data["skills"], text)
        prof.extractor = "heuristic"
        if resume.profile is None:
            resume.profile = prof

        resume.skills.clear()
        db.flush()
        for s in data["skills"]:
            resume.skills.append(ResumeSkill(skill=s, category=taxonomy.skill_category(s)))
        resume.tags = derive_tags(prof.suitability)

        embedder = get_embedder()
        sections = section_texts(prof, text)
        names = [k for k, v in sections.items() if v.strip()]
        vectors = embedder.embed([sections[k] for k in names]) if names else []
        resume.embeddings.clear()
        db.flush()
        for k, v in zip(names, vectors):
            resume.embeddings.append(ResumeEmbedding(section=k, model_name=embedder.name, vector=v))
        resume.index_status = "INDEXED"
        resume.last_error = None
    except ResumeParseError as exc:
        resume.index_status = "FAILED"
        resume.last_error = str(exc)
    except Exception as exc:  # defensive: one bad file must not stop the scan
        log.exception("resume processing failed")
        resume.index_status = "FAILED"
        resume.last_error = f"{type(exc).__name__}: {exc}"
    resume.processed_at = datetime.now(timezone.utc)
    audit(db, "resume.processed", "resume", resume.id, {"status": resume.index_status})
    return resume


def store_blob(db: Session, resume: ResumeFile, path: Path) -> None:
    """Keep a copy of the file in the database so stateless runners can restore it. Updates only on changed content."""
    from ..models import StoredFile
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    key = f"resume:{resume.id}"
    row = db.get(StoredFile, key)
    if row is None:
        db.add(StoredFile(key=key, filename=resume.filename, content=data, sha256=digest))
    elif row.sha256 != digest:
        row.content, row.sha256, row.filename = data, digest, resume.filename


def ensure_local(resume: ResumeFile) -> Path | None:
    """Path of a readable copy of the resume. Uses the original path when it exists; otherwise restores the stored
    copy into assets/resumes/.restored/ (never overwrites an existing file). None if neither is available."""
    from ..models import StoredFile
    p = Path(resume.path)
    if p.is_file():
        return p
    db = object_session(resume)
    blob = db.get(StoredFile, f"resume:{resume.id}") if db else None
    if blob is None:
        return None
    target = get_settings().resumes_original.parent / ".restored" / f"{resume.id}_{safe_filename(resume.filename)}"
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob.content)
    return target


def register_file(db: Session, path: Path) -> ResumeFile:
    existing = db.scalar(select(ResumeFile).where(ResumeFile.path == str(path)))
    if existing:
        return existing
    r = ResumeFile(
        filename=path.name, path=str(path), file_hash=file_hash(path),
        file_type=path.suffix.lower().lstrip("."), size_bytes=path.stat().st_size,
    )
    db.add(r)
    db.flush()
    store_blob(db, r, path)
    return r


def scan_resume_directory(db: Session) -> dict:
    """Detect new/changed/missing files under assets/resumes/ (original/ plus any loose files in resumes/)."""
    s = get_settings()
    s.resumes_original.mkdir(parents=True, exist_ok=True)
    s.resumes_processed.mkdir(parents=True, exist_ok=True)
    s.resumes_generated.mkdir(parents=True, exist_ok=True)

    root = s.assets_path / "resumes"
    skip = {s.resumes_processed.resolve(), s.resumes_generated.resolve()}
    found: list[Path] = []
    for p in root.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in SUPPORTED or p.name.startswith("."):
            continue
        if any(part.startswith(".") for part in p.relative_to(root).parts):
            continue  # .restored/ holds database copies, not new resumes
        if any(parent.resolve() in skip for parent in p.parents):
            continue
        found.append(p)

    stats = {"new": 0, "changed": 0, "missing": 0, "failed": 0, "unchanged": 0}
    seen = set()
    for p in found:
        seen.add(str(p))
        row = db.scalar(select(ResumeFile).where(ResumeFile.path == str(p)))
        if row is None:
            row = register_file(db, p)
            process_resume(db, row)
            stats["new"] += 1
        else:
            h = file_hash(p)
            if h != row.file_hash or row.index_status in ("PENDING", "MISSING"):
                store_blob(db, row, p)
                process_resume(db, row)
                stats["changed"] += 1
            else:
                stats["unchanged"] += 1
        if row.index_status == "FAILED":
            stats["failed"] += 1
    for row in db.scalars(select(ResumeFile)).all():
        if row.path not in seen and not Path(row.path).exists():
            if row.index_status != "MISSING":
                row.index_status = "MISSING"
                row.enabled_for_automation = False  # never attach a file that no longer exists
                stats["missing"] += 1
    db.commit()
    return stats


def save_upload(db: Session, filename: str, content: bytes) -> ResumeFile:
    clean = validate_upload(filename, content)
    s = get_settings()
    s.resumes_original.mkdir(parents=True, exist_ok=True)
    target = unique_path(s.resumes_original, clean)  # never overwrite
    target.write_bytes(content)
    row = register_file(db, target)
    process_resume(db, row)
    db.commit()
    return row


def archive_processed_copy(resume: ResumeFile) -> None:
    """Copy (never move) the extracted text next to processed/ for inspection."""
    s = get_settings()
    s.resumes_processed.mkdir(parents=True, exist_ok=True)
    if resume.raw_text:
        (s.resumes_processed / f"{safe_filename(Path(resume.filename).stem)}.txt").write_text(resume.raw_text, encoding="utf-8")
