"""Replaceable source adapters. Each yields RawPost objects and only uses permitted access:

* LinkedIn: public post URLs + snippets surfaced by search-provider APIs. We never fetch, log in to,
  or automate LinkedIn. If the snippet is too thin to process, the post is flagged for manual content import.
* X / Reddit: official APIs with the user's own credentials.
* RSS / company pages: public feeds and pages, robots.txt respected.
"""
from __future__ import annotations

import html
import logging
import re
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Protocol
from urllib.parse import urlparse

from ...config import get_settings
from .. import usage
from .http import RateLimited, request_with_backoff, USER_AGENT
from .providers import PROVIDERS, QueryCache, SearchHit
from .queries import LINKEDIN_SITE, REDDIT_SITES, X_SITE, generate_queries

log = logging.getLogger(__name__)
MIN_USABLE_TEXT = 120  # below this, a post is too thin to extract from reliably


@dataclass
class RawPost:
    url: str
    title: str
    text: str
    source_name: str
    published_at: datetime | None = None
    author: str | None = None
    provider: str | None = None
    needs_manual_content: bool = False


@dataclass
class AdapterReport:
    adapter: str
    queries: list[dict] = field(default_factory=list)  # {provider, query, count, cached, error}
    posts: list[RawPost] = field(default_factory=list)
    skipped_reason: str | None = None


class Adapter(Protocol):
    name: str

    def collect(self, ctx: "DiscoveryContext") -> AdapterReport: ...


@dataclass
class DiscoveryContext:
    titles: list[str]
    cities: list[str]
    query_offset: int = 0
    queries_per_provider: int = 6
    cache: QueryCache | None = None
    rss_sources: list[dict] = field(default_factory=list)       # {url,label}
    company_pages: list[dict] = field(default_factory=list)     # {url,label}
    provider_used: dict[str, int] = field(default_factory=dict)  # provider -> requests this run
    provider_quota_ok: dict[str, bool] = field(default_factory=dict)


def _hit_to_post(hit: SearchHit, source_name: str) -> RawPost:
    text = html.unescape(f"{hit.title}\n{hit.snippet}").strip()
    thin = len(hit.snippet.strip()) < MIN_USABLE_TEXT and source_name == "linkedin"
    return RawPost(url=hit.url, title=html.unescape(hit.title), text=html.unescape(hit.snippet),
                   source_name=source_name, published_at=hit.published_at, provider=hit.provider,
                   needs_manual_content=thin)


def _run_search(ctx: DiscoveryContext, report: AdapterReport, queries: list[str], source_name: str,
                url_filter=lambda u: True) -> None:
    configured = [p for p in PROVIDERS.values() if p.configured()]
    if not configured:
        report.skipped_reason = "No search provider configured (set SERPER_API_KEY, TAVILY_API_KEY or EXA_API_KEY)"
        return
    cache = ctx.cache or QueryCache()
    for i, q in enumerate(queries):
        provider = configured[i % len(configured)]  # spread load across providers
        if not ctx.provider_quota_ok.get(provider.name, True):
            report.queries.append({"provider": provider.name, "query": q, "count": 0, "cached": False,
                                   "error": "provider quota exhausted"})
            continue
        entry = {"provider": provider.name, "query": q, "count": 0, "cached": False, "error": None}
        try:
            hits = cache.get(provider.name, q)
            if hits is not None:
                entry["cached"] = True
            else:
                hits = provider.search(q)
                cache.set(provider.name, q, hits)
                ctx.provider_used[provider.name] = ctx.provider_used.get(provider.name, 0) + 1
            hits = [h for h in hits if h.url and url_filter(h.url)]
            entry["count"] = len(hits)
            report.posts.extend(_hit_to_post(h, source_name) for h in hits)
        except RateLimited as exc:
            entry["error"] = f"rate limited (retry after {exc.retry_after})"
            ctx.provider_quota_ok[provider.name] = False  # stop using this provider for the rest of the run
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
        report.queries.append(entry)


class LinkedInSearchAdapter:
    name = "linkedin"

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        report = AdapterReport(self.name)
        qs = generate_queries(LINKEDIN_SITE, titles=ctx.titles, cities=ctx.cities,
                              limit=ctx.queries_per_provider, offset=ctx.query_offset)
        _run_search(ctx, report, qs, "linkedin", lambda u: "linkedin.com/posts" in u or "linkedin.com/feed/update" in u)
        return report


class WebAnnouncementSearchAdapter:
    """Open-web hiring announcements (company blogs/newsrooms/communities) via search providers.
    Known job boards are excluded from the query so they never become the primary source."""
    name = "web_search"
    EXCLUDE = "-site:naukri.com -site:indeed.com -site:glassdoor.com -site:linkedin.com/jobs -site:foundit.in"

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        report = AdapterReport(self.name)
        qs = [q.replace(LINKEDIN_SITE, "").strip() + " " + self.EXCLUDE
              for q in generate_queries(LINKEDIN_SITE, titles=ctx.titles, cities=ctx.cities,
                                        limit=max(2, ctx.queries_per_provider // 2), offset=ctx.query_offset + 7)]
        _run_search(ctx, report, qs, "web_search")
        return report


class XAdapter:
    name = "x"

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        report = AdapterReport(self.name)
        token = get_settings().x_bearer_token
        if not token:
            report.skipped_reason = "X_BEARER_TOKEN not configured"
            return report
        if usage.is_blocked("x"):
            report.skipped_reason = "X is disconnected on the API Usage page"
            return report
        titles = ctx.titles[: max(3, ctx.queries_per_provider)]
        for t in titles:
            q = f'("we are hiring" OR "looking for" OR hiring) "{t}" (fresher OR freshers OR intern OR "0-1 years") India -is:retweet lang:en'
            entry = {"provider": "x", "query": q, "count": 0, "cached": False, "error": None}
            try:
                r = request_with_backoff(
                    "GET", "https://api.x.com/2/tweets/search/recent",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"query": q, "max_results": 25, "tweet.fields": "created_at,author_id",
                            "expansions": "author_id", "user.fields": "username,name"})
                if r.status_code in (401, 403):
                    entry["error"] = f"X API denied access ({r.status_code}); check plan/credentials"
                    report.queries.append(entry)
                    break
                r.raise_for_status()
                usage.record("x", requests=1)
                data = r.json()
                users = {u["id"]: u for u in data.get("includes", {}).get("users", [])}
                for tw in data.get("data", []):
                    u = users.get(tw.get("author_id"), {})
                    report.posts.append(RawPost(
                        url=f"https://x.com/{u.get('username', 'i')}/status/{tw['id']}", title="", text=tw["text"],
                        source_name="x", author=u.get("name"),
                        published_at=datetime.fromisoformat(tw["created_at"].replace("Z", "+00:00")) if tw.get("created_at") else None))
                entry["count"] = len(data.get("data", []))
            except RateLimited as exc:
                entry["error"] = f"rate limited (retry after {exc.retry_after})"
                report.queries.append(entry)
                break
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            report.queries.append(entry)
        return report


class RedditAdapter:
    name = "reddit"
    SUBREDDITS = ["developersIndia", "forhire", "indianstartups", "csMajorsIndia"]

    def _token(self) -> str | None:
        s = get_settings()
        r = request_with_backoff("POST", "https://www.reddit.com/api/v1/access_token",
                                 auth=(s.reddit_client_id, s.reddit_client_secret),
                                 data={"grant_type": "client_credentials"},
                                 headers={"User-Agent": s.reddit_user_agent})
        return r.json().get("access_token") if r.status_code == 200 else None

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        report = AdapterReport(self.name)
        s = get_settings()
        if not (s.reddit_client_id and s.reddit_client_secret):
            report.skipped_reason = "REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET not configured"
            return report
        if usage.is_blocked("reddit"):
            report.skipped_reason = "Reddit is disconnected on the API Usage page"
            return report
        try:
            token = self._token()
        except Exception as exc:
            report.skipped_reason = f"Reddit auth failed: {type(exc).__name__}"
            return report
        if not token:
            report.skipped_reason = "Reddit auth rejected the credentials"
            return report
        for sub in self.SUBREDDITS:
            entry = {"provider": "reddit", "query": f"r/{sub} hiring", "count": 0, "cached": False, "error": None}
            try:
                r = request_with_backoff(
                    "GET", f"https://oauth.reddit.com/r/{sub}/search",
                    headers={"Authorization": f"bearer {token}", "User-Agent": s.reddit_user_agent},
                    params={"q": "hiring OR \"looking for\" OR opening fresher OR intern", "restrict_sr": 1,
                            "sort": "new", "t": "week", "limit": 25})
                r.raise_for_status()
                usage.record("reddit", requests=1)
                for ch in r.json().get("data", {}).get("children", []):
                    d = ch["data"]
                    report.posts.append(RawPost(
                        url=f"https://www.reddit.com{d['permalink']}", title=d.get("title", ""),
                        text=d.get("selftext", ""), source_name="reddit", author=d.get("author"),
                        published_at=datetime.fromtimestamp(d["created_utc"], tz=timezone.utc)))
                    entry["count"] += 1
            except RateLimited as exc:
                entry["error"] = f"rate limited (retry after {exc.retry_after})"
                report.queries.append(entry)
                break
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            report.queries.append(entry)
        return report


class RSSAdapter:
    name = "rss"

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        import feedparser

        report = AdapterReport(self.name)
        if not ctx.rss_sources:
            report.skipped_reason = "No RSS sources configured (add them in Settings → Sources)"
            return report
        for src in ctx.rss_sources:
            entry = {"provider": "rss", "query": src["url"], "count": 0, "cached": False, "error": None}
            try:
                r = request_with_backoff("GET", src["url"])
                r.raise_for_status()
                feed = feedparser.parse(r.content)
                for e in feed.entries[:40]:
                    pub = None
                    if getattr(e, "published_parsed", None):
                        pub = datetime(*e.published_parsed[:6], tzinfo=timezone.utc)
                    body = re.sub(r"<[^>]+>", " ", html.unescape(getattr(e, "summary", "") or ""))
                    report.posts.append(RawPost(url=e.get("link", ""), title=e.get("title", ""), text=body,
                                                source_name="rss", published_at=pub,
                                                author=src.get("label")))
                    entry["count"] += 1
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            report.queries.append(entry)
        return report


def robots_allows(url: str) -> bool:
    p = urlparse(url)
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = request_with_backoff("GET", f"{p.scheme}://{p.netloc}/robots.txt", max_attempts=2)
        if r.status_code >= 400:
            return True  # no robots.txt published
        rp.parse(r.text.splitlines())
        return rp.can_fetch(USER_AGENT, url)
    except Exception:
        return False  # cannot confirm permission -> do not fetch


def html_to_text(raw: str) -> tuple[str, str]:
    title_m = re.search(r"<title[^>]*>(.*?)</title>", raw, re.I | re.S)
    title = html.unescape(title_m.group(1)).strip() if title_m else ""
    raw = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", raw)
    return title, re.sub(r"\s+", " ", html.unescape(text)).strip()


class CompanySiteAdapter:
    """Monitors user-configured company announcement / hiring pages (public, robots.txt respected)."""
    name = "company_site"

    def collect(self, ctx: DiscoveryContext) -> AdapterReport:
        report = AdapterReport(self.name)
        if not ctx.company_pages:
            report.skipped_reason = "No company pages configured (add them in Settings → Sources)"
            return report
        for page in ctx.company_pages:
            url = page["url"]
            entry = {"provider": "company_site", "query": url, "count": 0, "cached": False, "error": None}
            try:
                if not robots_allows(url):
                    entry["error"] = "blocked by robots.txt (or robots.txt unreadable)"
                else:
                    r = request_with_backoff("GET", url)
                    r.raise_for_status()
                    title, text = html_to_text(r.text)
                    report.posts.append(RawPost(url=url, title=title or page.get("label", ""), text=text[:6000],
                                                source_name="company_site", author=page.get("label")))
                    entry["count"] = 1
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            report.queries.append(entry)
        return report


ADAPTERS: dict[str, Adapter] = {a.name: a for a in (
    LinkedInSearchAdapter(), WebAnnouncementSearchAdapter(), XAdapter(), RedditAdapter(),
    RSSAdapter(), CompanySiteAdapter())}