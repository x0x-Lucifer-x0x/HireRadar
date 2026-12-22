import os
import tempfile
from pathlib import Path

import pytest

# Configure the environment BEFORE the app modules are imported.
_TMP = Path(tempfile.mkdtemp(prefix="jh-test-"))
os.environ.update({
    # Set TEST_DATABASE_URL=postgresql+psycopg://... to run the suite against PostgreSQL + pgvector.
    "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{_TMP}/test.sqlite3",
    "ASSETS_DIR": str(_TMP / "assets"),
    "SECRET_KEY": "test-secret-key-for-unit-tests-only-0123456789",
    "ADMIN_PASSWORD": "test-password",
    "APP_ENCRYPTION_KEY": "bYZyDGk0cFZ5L7MFXq0w3mYVv0xJ0m7C3m0nq3y6Q9k=",
    "REDIS_URL": "redis://127.0.0.1:1/0",  # unreachable on purpose: code must fall back gracefully
    "GROQ_API_KEY": "", "GEMINI_API_KEY": "", "OPENROUTER_API_KEY": "", "SERPER_API_KEY": "", "TAVILY_API_KEY": "", "EXA_API_KEY": "",
    "HUNTER_API_KEY": "", "X_BEARER_TOKEN": "", "REDDIT_CLIENT_ID": "", "REDDIT_CLIENT_SECRET": "",
    "GOOGLE_CLIENT_ID": "", "GOOGLE_CLIENT_SECRET": "",
    "EMBEDDING_BACKEND": "hashing",
    "AUTO_SEND_ENABLED": "false",
})

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app import models  # noqa: E402,F401
from app.db import Base, SessionLocal, engine  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    s = get_settings()
    for d in (s.resumes_original, s.resumes_processed, s.resumes_generated, s.assets_path / "profile"):
        d.mkdir(parents=True, exist_ok=True)
    yield
    for p in list(s.resumes_original.glob("*")) + list(s.resumes_processed.glob("*")):
        p.unlink()


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# NOTE: resume text below is a synthetic *test fixture* for exercising the parser; it is never shipped
# in assets/ and does not represent any real person.
AI_RESUME = """Alex Tester
alex.tester@example.com

Education
B.Tech in Artificial Intelligence, Example Institute of Technology, 2023 - 2027

Skills
Languages: Python, C++, SQL
Frameworks: PyTorch, OpenCV, LangChain, FastAPI
Tools: Docker, Git, PostgreSQL

Projects
Chest X-ray Detector
- Built a computer vision pipeline with PyTorch and OpenCV for object detection on chest X-rays
RAG Assistant
- LLM RAG application with LangChain, embeddings and FastAPI

Internships
Python Backend Intern, Example Pvt Ltd
- Built REST APIs with FastAPI and PostgreSQL
"""

WEB_RESUME = """Sam Sample
sam.sample@example.com

Education
B.E. in Computer Engineering, Sample College, 2022 - 2026

Skills
Languages: JavaScript, TypeScript, Java
Frameworks: React, Next.js, Node.js, Express, Tailwind
Tools: Git, MongoDB, Docker

Projects
Storefront App
- Full stack e-commerce with React, Next.js, Node.js and MongoDB
"""


@pytest.fixture
def two_resumes(db):
    from app.services.resume_engine import save_upload

    a = save_upload(db, "ai_resume.txt", AI_RESUME.encode())
    b = save_upload(db, "web_resume.md", WEB_RESUME.encode())
    return a, b
