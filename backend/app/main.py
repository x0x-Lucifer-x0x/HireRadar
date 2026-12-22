from __future__ import annotations

import logging
import sys
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text

from .api.routes import public, router
from .api.usage_routes import router as usage_router
from .config import get_settings
from .db import SessionLocal, engine
from .security import RedactingFilter


def configure_logging() -> None:
    root = logging.getLogger()
    if not root.handlers:
        h = logging.StreamHandler(sys.stdout)
        h.setFormatter(logging.Formatter('{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}'))
        root.addHandler(h)
    root.setLevel(logging.INFO)
    for h in root.handlers:
        h.addFilter(RedactingFilter())


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    s = get_settings()
    for d in (s.resumes_original, s.resumes_processed, s.resumes_generated, s.assets_path / "profile"):
        d.mkdir(parents=True, exist_ok=True)
    log = logging.getLogger("startup")
    if not s.admin_password or not s.secret_key:
        log.warning("ADMIN_PASSWORD / SECRET_KEY not set: dashboard login is disabled until configured")
    try:
        from .services.resume_engine import scan_resume_directory
        from .services import scheduling
        with SessionLocal() as db:
            scheduling.recover_stale_runs(db)
            scan_resume_directory(db)
    except Exception as exc:  # DB not migrated yet etc.: the API must still come up and report it via /health
        log.warning("startup tasks skipped: %s", type(exc).__name__)
    yield


app = FastAPI(title="AI Job Hunter", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in get_settings().cors_origins.split(",") if o.strip()],
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(public)
app.include_router(router)
app.include_router(usage_router)


@app.get("/health")
def health():
    out = {"status": "ok", "database": "ok", "redis": "unavailable"}
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
    except Exception:
        out["database"], out["status"] = "error", "degraded"
    try:
        import redis
        redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.5).ping()
        out["redis"] = "ok"
    except Exception:
        pass  # Redis is optional for the API itself
    return JSONResponse(out, status_code=200 if out["database"] == "ok" else 503)


def _err(code: str, message: str, status: int, **extra):
    return JSONResponse({"error": {"code": code, "message": message, **extra}}, status_code=status)


@app.exception_handler(HTTPException)
async def http_exc(_: Request, exc: HTTPException):
    d = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
    return _err(d.get("code", "error"), d.get("message", "Error"), exc.status_code, **{k: v for k, v in d.items() if k not in ("code", "message")})


@app.exception_handler(RequestValidationError)
async def validation_exc(_: Request, exc: RequestValidationError):
    return _err("validation_error", "Request validation failed", 422,
                fields=[{"loc": [str(x) for x in e["loc"]], "message": e["msg"]} for e in exc.errors()])


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):
    logging.getLogger("api").exception("unhandled error")  # details stay in logs, never in the response
    return _err("internal_error", "An unexpected error occurred", 500)
