"""Search provider abstraction (Serper / Tavily / Exa). Unconfigured providers are reported, never faked."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from ...config import get_settings
from .http import RateLimited, request_with_backoff

from .. import usage as _usage  # noqa: E402
log = logging.getLogger(__name__)

# Rough, configurable per-request cost estimates (USD) used only for the cost tracker.
COST_PER_REQUEST = {"serper": 0.001, "tavily": 0.008, "exa": 0.005}


@dataclass
class SearchHit:
    url: str
    title: str
    snippet: str
    provider: str
    published_at: datetime | None = None  # only set when the provider reports a real post date
    raw: dict = field(default_factory=dict)


class SearchProvider(Protocol):
    name: str

    def configured(self) -> bool: ...
    def missing_config(self) -> list[str]: ...
    def search(self, query: str, num: int = 10) -> list[SearchHit]: ...


def _parse_dt(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


class SerperProvider:
    name = "serper"

    def configured(self) -> bool:
        return bool(get_settings().serper_api_key)

    def missing_config(self) -> list[str]:
        return [] if self.configured() else ["SERPER_API_KEY"]

    @_usage.metered("serper", credits=1)
    def search(self, query: str, num: int = 10) -> list[SearchHit]:
        r = request_with_backoff(
            "POST", "https://google.serper.dev/search",
            headers={"X-API-KEY": get_settings().serper_api_key, "Content-Type": "application/json"},
            content=json.dumps({"q": query, "num": num, "gl": "in", "tbs": "qdr:w"}))
        r.raise_for_status()
        out = []
        for item in r.json().get("organic", []):
            out.append(SearchHit(url=item.get("link", ""), title=item.get("title", ""),
                                 snippet=item.get("snippet", ""), provider=self.name,
                                 published_at=None, raw={"date_text": item.get("date")}))
        return out


class TavilyProvider:
    name = "tavily"

    def configured(self) -> bool:
        return bool(get_settings().tavily_api_key)

    def missing_config(self) -> list[str]:
        return [] if self.configured() else ["TAVILY_API_KEY"]

    @_usage.metered("tavily", credits=1)
    def search(self, query: str, num: int = 10) -> list[SearchHit]:
        r = request_with_backoff(
            "POST", "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {get_settings().tavily_api_key}", "Content-Type": "application/json"},
            content=json.dumps({"query": query, "max_results": num, "days": 7, "topic": "general"}))
        r.raise_for_status()
        return [SearchHit(url=i.get("url", ""), title=i.get("title", ""), snippet=i.get("content", ""),
                          provider=self.name, published_at=_parse_dt(i.get("published_date")), raw={})
                for i in r.json().get("results", [])]


class ExaProvider:
    name = "exa"

    def configured(self) -> bool:
        return bool(get_settings().exa_api_key)

    def missing_config(self) -> list[str]:
        return [] if self.configured() else ["EXA_API_KEY"]

    @_usage.metered("exa")
    def search(self, query: str, num: int = 10) -> list[SearchHit]:
        r = request_with_backoff(
            "POST", "https://api.exa.ai/search",
            headers={"x-api-key": get_settings().exa_api_key, "Content-Type": "application/json"},
            content=json.dumps({"query": query, "numResults": num, "contents": {"text": {"maxCharacters": 2000}}}))
        r.raise_for_status()
        return [SearchHit(url=i.get("url", ""), title=i.get("title", "") or "",
                          snippet=(i.get("text") or "")[:2000], provider=self.name,
                          published_at=_parse_dt(i.get("publishedDate")), raw={})
                for i in r.json().get("results", [])]


PROVIDERS: dict[str, SearchProvider] = {p.name: p for p in (SerperProvider(), TavilyProvider(), ExaProvider())}


def provider_status() -> list[dict]:
    return [{"name": n, "configured": p.configured(), "missing": p.missing_config()} for n, p in PROVIDERS.items()]


# ---------------------------------------------------------------- caching
class QueryCache:
    """24h cache. Uses Redis when reachable, else in-process memory."""

    def __init__(self, ttl: int = 24 * 3600):
        self.ttl = ttl
        self._mem: dict[str, tuple[float, str]] = {}
        self._redis = None
        url = get_settings().redis_url
        try:
            if url:  # REDIS_URL empty = free cloud mode: use the database cache instead
                import redis

                r = redis.Redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)
                r.ping()
                self._redis = r
        except Exception:
            self._redis = None

    # Database tier: survives between stateless runs (GitHub Actions) without needing Redis.
    def _db_get(self, k: str) -> str | None:
        try:
            from datetime import datetime, timezone
            from ...db import SessionLocal
            from ...models import QueryCacheEntry
            with SessionLocal() as db:
                row = db.get(QueryCacheEntry, k)
                if row is not None:
                    exp = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
                    if exp > datetime.now(timezone.utc):  # SQLite returns naive datetimes
                        return row.payload
        except Exception:
            log.debug("db cache read failed", exc_info=True)
        return None

    def _db_set(self, k: str, payload: str) -> bool:
        try:
            from datetime import datetime, timedelta, timezone
            from ...db import SessionLocal
            from ...models import QueryCacheEntry
            exp = datetime.now(timezone.utc) + timedelta(seconds=self.ttl)
            with SessionLocal() as db:
                row = db.get(QueryCacheEntry, k)
                if row is None:
                    db.add(QueryCacheEntry(key=k, payload=payload, expires_at=exp))
                else:
                    row.payload, row.expires_at = payload, exp
                db.commit()
            return True
        except Exception:
            log.debug("db cache write failed", exc_info=True)
            return False

    @staticmethod
    def key(provider: str, query: str) -> str:
        return "jh:q:" + hashlib.sha256(f"{provider}|{query}".encode()).hexdigest()

    def get(self, provider: str, query: str) -> list[SearchHit] | None:
        k = self.key(provider, query)
        raw = None
        if self._redis is not None:
            try:
                v = self._redis.get(k)
                raw = v.decode() if v else None
            except Exception:
                raw = None
        else:
            raw = self._db_get(k)
            if raw is None:
                item = self._mem.get(k)
                if item and item[0] > time.time():
                    raw = item[1]
        if raw is None:
            return None
        return [SearchHit(url=h["url"], title=h["title"], snippet=h["snippet"], provider=h["provider"],
                          published_at=_parse_dt(h.get("published_at")), raw=h.get("raw", {}))
                for h in json.loads(raw)]

    def set(self, provider: str, query: str, hits: list[SearchHit]) -> None:
        payload = json.dumps([{**h.__dict__, "published_at": h.published_at.isoformat() if h.published_at else None}
                              for h in hits])
        k = self.key(provider, query)
        if self._redis is not None:
            try:
                self._redis.setex(k, self.ttl, payload)
                return
            except Exception:
                pass
        if not self._db_set(k, payload):
            self._mem[k] = (time.time() + self.ttl, payload)
