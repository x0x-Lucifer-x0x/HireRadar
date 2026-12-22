"""Polite HTTP client: conservative timeouts, exponential backoff, Retry-After support.

No proxy rotation, no header spoofing, no randomised access patterns. The User-Agent
honestly identifies this tool.
"""
from __future__ import annotations

import email.utils
import logging
import time
from datetime import datetime, timezone

import httpx

log = logging.getLogger(__name__)
USER_AGENT = "ai-job-hunter/0.1 (personal job-search tool)"
RETRY_STATUSES = {429, 500, 502, 503, 504}


class RateLimited(Exception):
    def __init__(self, retry_after: float | None):
        super().__init__("rate limited")
        self.retry_after = retry_after


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        dt = email.utils.parsedate_to_datetime(value)
        return max(0.0, (dt - datetime.now(timezone.utc)).total_seconds())
    except Exception:
        return None


def request_with_backoff(method: str, url: str, *, max_attempts: int = 4, base_delay: float = 1.0,
                         max_delay: float = 60.0, sleep=time.sleep, client: httpx.Client | None = None,
                         **kwargs) -> httpx.Response:
    headers = {"User-Agent": USER_AGENT, **kwargs.pop("headers", {})}
    own = client is None
    client = client or httpx.Client(timeout=20.0, follow_redirects=True)
    try:
        last: httpx.Response | None = None
        for attempt in range(max_attempts):
            try:
                resp = client.request(method, url, headers=headers, **kwargs)
            except (httpx.TransportError, httpx.TimeoutException) as exc:
                if attempt == max_attempts - 1:
                    raise
                sleep(min(max_delay, base_delay * (2 ** attempt)))
                log.warning("transport error %s; retrying", type(exc).__name__)
                continue
            if resp.status_code not in RETRY_STATUSES:
                return resp
            last = resp
            if attempt == max_attempts - 1:
                break
            ra = parse_retry_after(resp.headers.get("Retry-After"))
            delay = ra if ra is not None else base_delay * (2 ** attempt)
            if ra is not None and ra > max_delay:
                raise RateLimited(ra)  # provider asked us to wait longer than we are willing to
            sleep(min(max_delay, delay))
        assert last is not None
        if last.status_code == 429:
            raise RateLimited(parse_retry_after(last.headers.get("Retry-After")))
        return last
    finally:
        if own:
            client.close()
