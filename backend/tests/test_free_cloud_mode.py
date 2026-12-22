"""Stateless-runner support: resumes/profile restored from the DB, DB-backed cache, one-shot CLI."""
import json
from pathlib import Path

from app import cli
from app.config import get_settings
from app.models import ApplicationEmail, StoredFile
from app.services import candidate
from app.services.discovery.providers import QueryCache, SearchHit
from app.services.resume_engine import ensure_local, save_upload
from app.services.restore import restore_files
from tests.conftest import AI_RESUME


def test_resume_is_stored_in_db_and_restored_without_touching_original(db):
    r = save_upload(db, "ai.txt", AI_RESUME.encode())
    assert db.get(StoredFile, f"resume:{r.id}").content == AI_RESUME.encode()
    original = Path(r.path)
    original.unlink()                                   # simulate a fresh machine
    local = ensure_local(r)
    assert local is not None and local != original and local.read_bytes() == AI_RESUME.encode()
    assert ".restored" in local.parts
    assert not original.exists()                        # original location is never recreated or overwritten
    local.write_text("changed")                         # an existing restored file is never overwritten
    assert ensure_local(r).read_text() == "changed"


def test_scan_ignores_restored_copies(db):
    from app.models import ResumeFile
    from app.services.resume_engine import scan_resume_directory
    r = save_upload(db, "ai.txt", AI_RESUME.encode())
    Path(r.path).unlink(); ensure_local(r)
    scan_resume_directory(db)
    assert db.query(ResumeFile).count() == 1            # .restored/ copy was not registered as a new resume


def test_restore_files_profile_and_attachment_repoint(db):
    r = save_upload(db, "ai.txt", AI_RESUME.encode())
    candidate.save_profile({"full_name": "Alex Tester"}, db)
    gen = get_settings().profile_path
    gen.unlink(); Path(r.path).unlink()
    out = restore_files(db)
    assert out["profile_restored"] and gen.exists()
    assert json.loads(gen.read_text())["full_name"] == "Alex Tester"
    assert out["resumes_restored"] == 1


def test_db_cache_survives_new_instances_without_redis():
    hit = SearchHit(url="https://x.example/p", title="t", snippet="s", provider="serper")
    QueryCache().set("serper", "ai engineer pune", [hit])
    got = QueryCache().get("serper", "ai engineer pune")      # a brand-new instance = a new stateless run
    assert got and got[0].url == "https://x.example/p"
    assert QueryCache().get("serper", "something else") is None


def test_cli_status_and_run_exit_cleanly(capsys):
    assert cli.main(["status"]) == 0
    assert "llm" in json.loads(capsys.readouterr().out)
    assert cli.main(["run"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert {"restore", "discovery", "send"} <= set(out)


def test_cli_scan_and_push_profile(capsys, db):
    s = get_settings()
    (s.resumes_original / "cli.txt").write_text(AI_RESUME)
    assert cli.main(["scan"]) == 0
    assert json.loads(capsys.readouterr().out)["new"] == 1
    assert cli.main(["push-profile"]) == 0
    capsys.readouterr()
    from app.models import StoredFile
    db.expire_all()
    assert db.query(StoredFile).filter(StoredFile.key.like("resume:%")).count() == 1
    assert db.get(StoredFile, "profile") is not None
