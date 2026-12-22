"""Layered, independent email verification.

Layers: 1 syntax, 2 DNS/MX, 3 optional provider (Hunter), 4 company association, 5 recipient quality.
No SMTP probing / VRFY. DNS never proves a mailbox exists; the layers report what each check actually showed.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Callable

import dns.exception
import dns.resolver
from email_validator import EmailNotValidError, validate_email

from ..config import get_settings
from ..models import EmailVerificationStatus as S
from .usage import metered
from .discovery.extract import FREE_EMAIL_DOMAINS
from .discovery.http import RateLimited, request_with_backoff

log = logging.getLogger(__name__)

DISPOSABLE = {"mailinator.com", "guerrillamail.com", "10minutemail.com", "tempmail.com", "yopmail.com",
              "trashmail.com", "sharklasers.com", "getnada.com", "throwawaymail.com"}
RESERVED_DOMAINS = {"example.com", "example.org", "example.net", "test.com", "localhost", "invalid"}
GENERIC_LOCALPARTS = re.compile(r"^(hr|hiring|careers?|jobs?|recruit(?:ment|er|ing)?|talent|people|apply|resume|cv|"
                                r"join|work|team|info|contact|hello|admin)$", re.I)
ROLE_PRIORITY = [
    (re.compile(r"hr manager|human resources", re.I), 1),
    (re.compile(r"talent acquisition", re.I), 2),
    (re.compile(r"recruit", re.I), 3),
    (re.compile(r"hiring manager", re.I), 4),
    (re.compile(r"engineering manager|head of engineering|vp engineering|cto", re.I), 5),
    (re.compile(r"tech(?:nical)? lead|team lead|staff engineer|principal", re.I), 6),
    (re.compile(r"careers?|recruitment|hr\b|people", re.I), 7),
]

Resolver = Callable[[str], tuple[bool, bool, str | None]]  # domain -> (domain_exists, has_mx, error)


def default_resolver(domain: str) -> tuple[bool, bool, str | None]:
    r = dns.resolver.Resolver()
    r.lifetime = 4.0
    try:
        mx = r.resolve(domain, "MX")
        return True, len(mx) > 0, None
    except dns.resolver.NoAnswer:
        try:  # RFC 5321 implicit MX: fall back to A/AAAA
            r.resolve(domain, "A")
            return True, True, "no MX record; falling back to A record"
        except dns.exception.DNSException:
            return True, False, "domain exists but has no mail records"
    except dns.resolver.NXDOMAIN:
        return False, False, "domain does not exist"
    except (dns.resolver.NoNameservers, dns.exception.Timeout) as exc:
        return False, False, f"transient DNS error: {type(exc).__name__}"
    except dns.exception.DNSException as exc:
        return False, False, f"DNS error: {type(exc).__name__}"


@dataclass
class EmailCheck:
    email: str
    status: str = S.UNKNOWN.value
    layers: dict = field(default_factory=dict)
    company_associated: bool = False
    provider: str | None = None
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)

    @property
    def sendable_without_review(self) -> bool:
        return self.status == S.VERIFIED.value


@metered("hunter", on_blocked=None)
def hunter_verify(email: str) -> dict | None:
    key = get_settings().hunter_api_key
    if not key:
        return None
    try:
        r = request_with_backoff("GET", "https://api.hunter.io/v2/email-verifier",
                                 params={"email": email, "api_key": key})
        if r.status_code != 200:
            return {"error": f"hunter http {r.status_code}"}
        return r.json().get("data", {})
    except RateLimited:
        return {"error": "hunter rate limited"}
    except Exception as exc:
        return {"error": f"{type(exc).__name__}"}


def domain_matches_company(domain: str, company_domain: str | None, company_name: str | None) -> bool:
    d = domain.lower()
    if company_domain:
        cd = company_domain.lower().removeprefix("www.")
        if d == cd or d.endswith("." + cd) or cd.endswith("." + d):
            return True
    if company_name:
        token = re.sub(r"[^a-z0-9]", "", re.sub(r"\b(pvt|private|ltd|limited|llp|inc|technologies|solutions|labs)\b", "", company_name.lower()))
        label = re.sub(r"[^a-z0-9]", "", d.split(".")[0])
        if len(token) >= 4 and (token in label or label in token) and len(label) >= 4:
            return True
    return False


def verify_email(email: str, *, company_name: str | None = None, company_domain: str | None = None,
                 evidence: dict | None = None, designation: str | None = None,
                 resolver: Resolver = default_resolver, provider: Callable[[str], dict | None] = hunter_verify,
                 require_provider: bool = False) -> EmailCheck:
    """evidence: {"in_post": bool, "published_on_company_site": bool, "source_url": str|None, "provider_source": bool}"""
    ev = evidence or {}
    chk = EmailCheck(email=email.strip().lower())

    # Layer 1: syntax
    try:
        v = validate_email(chk.email, check_deliverability=False)
        chk.email = v.normalized.lower()
        local, domain = v.local_part, v.domain.lower()
        chk.layers["syntax"] = {"ok": True}
    except EmailNotValidError as exc:
        chk.status = S.INVALID.value
        chk.layers["syntax"] = {"ok": False, "error": str(exc)}
        return chk

    if domain in DISPOSABLE or domain in RESERVED_DOMAINS or domain.endswith((".invalid", ".test", ".example", ".localhost")):
        chk.status = S.UNSUPPORTED_DOMAIN.value
        chk.layers["domain_policy"] = {"ok": False, "domain": domain}
        chk.notes.append("Disposable, reserved or test domain")
        return chk

    # Layer 2: DNS
    exists, has_mx, err = resolver(domain)
    chk.layers["dns"] = {"domain_exists": exists, "has_mail_route": has_mx, "note": err}
    if not exists and err and err.startswith("transient"):
        chk.status = S.UNKNOWN.value
        chk.notes.append("DNS lookup failed transiently; cannot confirm domain")
        return chk
    if not exists or not has_mx:
        chk.status = S.INVALID.value
        chk.notes.append(err or "No mail route for domain")
        return chk

    # Layer 3: provider (optional)
    prov = provider(chk.email)
    provider_result = None
    if prov is not None:
        chk.provider = "hunter"
        provider_result = prov.get("status") if not prov.get("error") else None
        chk.layers["provider"] = {"status": prov.get("status"), "result": prov.get("result"), "error": prov.get("error")}
        if provider_result == "invalid":
            chk.status = S.INVALID.value
            chk.notes.append("Provider reports the mailbox as undeliverable")
            return chk
    else:
        chk.layers["provider"] = {"status": "not_configured"}

    # Layer 4: company association (evidence-based)
    free = domain in FREE_EMAIL_DOMAINS
    domain_ok = domain_matches_company(domain, company_domain, company_name) and not free
    associated = bool(ev.get("in_post") or ev.get("published_on_company_site") or ev.get("provider_source")) and \
        (domain_ok or (ev.get("in_post") and not free and company_domain is None))
    # an address explicitly given as the application address in the hiring post is the hiring party's own
    # statement; a free-mail address is accepted as "supplied by the poster" but never counts as company-domain
    chk.company_associated = bool(associated)
    chk.layers["company_association"] = {
        "associated": chk.company_associated, "domain_matches_company": domain_ok, "free_mail_domain": free,
        "evidence": {k: v for k, v in ev.items() if v}}

    # Layer 5: recipient quality
    generic = bool(GENERIC_LOCALPARTS.match(local))
    role_rank = next((rank for rx, rank in ROLE_PRIORITY if rx.search(designation or "") or (generic and rx.search(local))), None)
    quality = 0.4 + (0.2 if ev.get("source_url") else 0) + (0.2 if role_rank else 0) + (0.1 if generic else 0)
    chk.layers["recipient_quality"] = {"generic_inbox": generic, "role_rank": role_rank, "score": round(min(quality, 1.0), 2)}

    # Final status. VERIFIED needs: valid syntax + mail route + company association backed by a source.
    # With a provider configured, it must also report deliverable; with require_provider it is mandatory.
    if provider_result == "accept_all" or (prov and prov.get("accept_all")):
        chk.status = S.ACCEPT_ALL.value
    elif provider_result in ("webmail",) and not chk.company_associated:
        chk.status = S.PROBABLY_VALID.value
    elif chk.company_associated and provider_result == "valid":
        chk.status = S.VERIFIED.value
    elif chk.company_associated and provider_result in (None, "unknown") and prov is None and not require_provider:
        # no provider available: evidence-based verification (published/explicit application address)
        chk.status = S.VERIFIED.value
        chk.notes.append("Verified by source evidence + DNS; mailbox deliverability not independently confirmed")
    elif chk.company_associated:
        chk.status = S.PROBABLY_VALID.value
    elif provider_result == "valid":
        chk.status = S.PROBABLY_VALID.value
        chk.notes.append("Deliverable but company association is unproven")
    else:
        chk.status = S.UNKNOWN.value if not free else S.PROBABLY_VALID.value
        if free:
            chk.notes.append("Free-mail address; not tied to a company domain")
    chk.confidence = round(min(1.0, 0.35 + 0.15 * bool(exists) + 0.2 * chk.company_associated
                               + 0.2 * (provider_result == "valid") + 0.1 * bool(ev.get("source_url"))), 2)
    return chk
