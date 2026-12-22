"""Gmail OAuth 2.0 + MIME sending. Tokens are encrypted at rest; no passwords are ever stored."""
from __future__ import annotations

import base64
import json
import logging
import mimetypes
import secrets
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import User
from ..security import decrypt_secret, encrypt_secret, encryption_configured

log = logging.getLogger(__name__)
SCOPES = ["https://www.googleapis.com/auth/gmail.send", "https://www.googleapis.com/auth/gmail.readonly",
          "openid", "https://www.googleapis.com/auth/userinfo.email"]


class GmailAuthError(Exception):
    """Credentials missing/expired/revoked. Sending must stop."""


class GmailRateLimited(Exception):
    pass


class GmailSendError(Exception):
    """Unexpected API failure. Sending must stop."""


def oauth_configured() -> bool:
    s = get_settings()
    return bool(s.google_client_id and s.google_client_secret and encryption_configured())


def missing_config() -> list[str]:
    s = get_settings()
    out = []
    if not s.google_client_id: out.append("GOOGLE_CLIENT_ID")
    if not s.google_client_secret: out.append("GOOGLE_CLIENT_SECRET")
    if not encryption_configured(): out.append("APP_ENCRYPTION_KEY")
    return out


def _flow(state: str | None = None):
    from google_auth_oauthlib.flow import Flow
    s = get_settings()
    cfg = {"web": {"client_id": s.google_client_id, "client_secret": s.google_client_secret,
                   "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                   "token_uri": "https://oauth2.googleapis.com/token", "redirect_uris": [s.google_redirect_uri]}}
    return Flow.from_client_config(cfg, scopes=SCOPES, state=state, redirect_uri=s.google_redirect_uri)


def authorization_url() -> tuple[str, str, str | None]:
    if not oauth_configured():
        raise GmailAuthError(f"Gmail OAuth not configured: {', '.join(missing_config())}")
    state = secrets.token_urlsafe(24)
    flow = _flow(state)
    url, _ = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true", state=state)
    # Google requires the PKCE code_verifier from this step to be replayed on the callback, which builds a new Flow.
    return url, state, getattr(flow, "code_verifier", None)

def get_user(db: Session) -> User:
    u = db.query(User).first()
    if u is None:
        u = User(display_name="owner")
        db.add(u)
        db.flush()
    return u


def store_credentials(db: Session, creds, email: str | None) -> None:
    u = get_user(db)
    u.gmail_token_encrypted = encrypt_secret(json.dumps({
        "token": creds.token, "refresh_token": creds.refresh_token, "token_uri": creds.token_uri,
        "client_id": creds.client_id, "client_secret": creds.client_secret, "scopes": list(creds.scopes or SCOPES),
        "expiry": creds.expiry.isoformat() if creds.expiry else None}))
    u.gmail_address, u.gmail_auth_ok = email, True


def handle_callback(db: Session, code: str, state: str, code_verifier: str | None = None) -> str | None:
    import os
    os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")  # Google may reorder/rename scopes
    flow = _flow(state)
    if code_verifier:
        flow.code_verifier = code_verifier
    flow.fetch_token(code=code)
    creds = flow.credentials
    if "https://www.googleapis.com/auth/gmail.send" not in (creds.scopes or []):
        raise GmailAuthError("The gmail.send permission was not granted; tick every permission box and try again")
    email = None
    try:
        from googleapiclient.discovery import build
        email = build("gmail", "v1", credentials=creds, cache_discovery=False).users().getProfile(userId="me").execute().get("emailAddress")
    except Exception:
        log.warning("could not read Gmail profile address")
    store_credentials(db, creds, email)
    return email


def _credentials(db: Session):
    from google.auth.exceptions import RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    u = get_user(db)
    if not u.gmail_token_encrypted:
        raise GmailAuthError("Gmail is not connected")
    try:
        info = json.loads(decrypt_secret(u.gmail_token_encrypted))
    except Exception as exc:
        raise GmailAuthError("Stored Gmail credentials cannot be decrypted") from exc
    expiry = info.pop("expiry", None)
    if expiry:  # google-auth expects a naive UTC datetime
        from datetime import datetime
        info["expiry"] = datetime.fromisoformat(expiry).replace(tzinfo=None)
    creds = Credentials(**info)
    if not creds.valid:
        if not creds.refresh_token:
            u.gmail_auth_ok = False
            raise GmailAuthError("Gmail token expired and no refresh token is available; reconnect")
        try:
            creds.refresh(Request())
            store_credentials(db, creds, u.gmail_address)
        except RefreshError as exc:
            u.gmail_auth_ok = False
            raise GmailAuthError("Gmail authorization expired or was revoked; reconnect") from exc
    return creds


def build_mime(*, sender: str, to: str, subject: str, body: str, attachment: Path | None) -> EmailMessage:
    msg = EmailMessage()
    msg["To"], msg["From"], msg["Subject"] = to, sender, subject  # single recipient, never CC/BCC
    msg["Message-ID"] = make_msgid(domain=sender.split("@")[-1] if "@" in sender else None)
    msg.set_content(body)
    if attachment is not None:
        ctype, _ = mimetypes.guess_type(attachment.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        msg.add_attachment(attachment.read_bytes(), maintype=maintype, subtype=subtype, filename=attachment.name)
    return msg

def _google_error(exc) -> tuple[int | None, str, str]:
    """Pull Google's own status, reason and message out of an HttpError."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    reason, message = "", str(exc)
    try:
        body = json.loads(exc.content.decode("utf-8"))["error"]
        message = body.get("message", message)
        reason = (body.get("errors") or [{}])[0].get("reason") or body.get("status", "")
    except Exception:
        pass
    return status, reason, message

class GmailSender:
    """Thin wrapper so tests can inject a fake transport. Real calls go to the Gmail API."""

    def send(self, db: Session, msg: EmailMessage) -> dict:
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        creds = _credentials(db)
        service = build("gmail", "v1", credentials=creds, cache_discovery=False)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        try:
            res = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        except HttpError as exc:
            status, reason, message = _google_error(exc)
            log.warning("gmail send failed: status=%s reason=%s message=%s", status, reason, message[:200])
            low = f"{reason} {message}".lower()
            if status == 429 or any(k in low for k in ("ratelimit", "dailylimit", "quotaexceeded", "quota exceeded")):
                raise GmailRateLimited(f"{status} {reason}") from exc
            if status == 403 and any(k in low for k in ("accessnotconfigured", "service_disabled", "has not been used", "is disabled")):
                raise GmailSendError("The Gmail API is not enabled in your Google Cloud project. Enable it at "
                                     "https://console.cloud.google.com/apis/library/gmail.googleapis.com and try again") from exc
            if status == 401 or (status == 403 and any(k in low for k in ("insufficient", "scope", "invalid_grant", "autherror"))):
                get_user(db).gmail_auth_ok = False
                raise GmailAuthError(f"Gmail rejected the login ({status} {reason}). Reconnect Gmail and tick every permission box") from exc
            raise GmailSendError(f"Gmail refused the request ({status} {reason}): {message[:150]}") from ex
        return {"id": res.get("id"), "threadId": res.get("threadId"), "rfc_message_id": msg["Message-ID"]}
