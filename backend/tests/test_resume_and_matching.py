from pathlib import Path

import pytest

from app.config import get_settings
from app.models import ResumeFile
from app.security import validate_upload
from app.services.resume_engine import scan_resume_directory, save_upload
from tests.conftest import AI_RESUME, WEB_RESUME


def test_upload_processes_and_tags(db):
    r = save_upload(db, "ai.txt", AI_RESUME.encode())
    assert r.index_status == "INDEXED"
    assert r.profile.name == "Alex Tester"
    assert r.profile.graduation_year == 2027
    assert {"python", "pytorch", "opencv"} <= {s.skill for s in r.skills}
    assert "Computer Vision" in r.tags
    assert {e.section for e in r.embeddings} >= {"skills", "projects", "overall"}
    assert [p["name"] for p in r.profile.projects] == ["Chest X-ray Detector", "RAG Assistant"]


def test_upload_never_overwrites(db):
    a = save_upload(db, "same.txt", AI_RESUME.encode())
    b = save_upload(db, "same.txt", WEB_RESUME.encode())
    assert a.path != b.path
    assert Path(a.path).read_text() == AI_RESUME
    assert Path(b.path).read_text() == WEB_RESUME


def test_upload_validation():
    with pytest.raises(ValueError):
        validate_upload("evil.exe", b"MZ....")
    with pytest.raises(ValueError):
        validate_upload("fake.pdf", b"not a pdf")
    with pytest.raises(ValueError):
        validate_upload("empty.txt", b"")
    assert validate_upload("../../etc/passwd.txt", b"hello") == "passwd.txt"


def test_directory_scan_detects_new_and_missing(db):
    s = get_settings()
    p = s.resumes_original / "dropped.md"
    p.write_text(AI_RESUME)
    stats = scan_resume_directory(db)
    assert stats["new"] == 1
    assert scan_resume_directory(db)["unchanged"] == 1
    p.unlink()
    stats = scan_resume_directory(db)
    assert stats["missing"] == 1
    row = db.query(ResumeFile).one()
    assert row.index_status == "MISSING" and row.enabled_for_automation is False


def test_original_file_untouched_after_processing(db):
    r = save_upload(db, "o.txt", AI_RESUME.encode())
    assert Path(r.path).read_text() == AI_RESUME
