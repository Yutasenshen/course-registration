"""Send one email through the Gmail API (Lecture 03, steps 7-8)."""
import base64
from email.message import EmailMessage
from pathlib import Path

from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/gmail.send"]
TOKEN = Path(__file__).resolve().with_name("token.json")   # next to this file, not cwd-relative


class GmailAuthError(RuntimeError):
    """token.json missing, expired or revoked: run `python mail/authorize.py` again."""


def _service():
    if not TOKEN.exists():
        raise GmailAuthError("mail/token.json not found. Run: python mail/authorize.py")
    creds = Credentials.from_authorized_user_file(str(TOKEN), SCOPES)
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            raise GmailAuthError(f"Gmail token expired or revoked ({e}). Run: python mail/authorize.py") from e
        TOKEN.write_text(creds.to_json(), encoding="utf-8")
    return build("gmail", "v1", credentials=creds, cache_discovery=False)


def send_email(to: str, subject: str, body: str) -> dict:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    sent = _service().users().messages().send(userId="me", body={"raw": raw}).execute()
    # "accepted" = Gmail took the message; it is not proof that it reached the inbox.
    return {"status": "accepted", "message_id": sent["id"]}
