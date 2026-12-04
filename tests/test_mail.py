"""Email pipeline without real Gmail: the MCP server runs in memory with a fake sender."""
import asyncio
import sys
from pathlib import Path

import psycopg
from fastmcp import Client
from fastmcp.exceptions import ToolError
from psycopg.rows import dict_row

from app import registration_service as svc
from app.auth import Principal
from mail import notifier
from tests.conftest import TEST_DB

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "mail"))   # gmail_server imports gmail_sender
import gmail_server  # noqa: E402

AMY = Principal(user_id=1, role="student", name="Amy Wang", student_id="B11202012")


def outbox():
    with psycopg.connect(TEST_DB, row_factory=dict_row) as conn:
        return conn.execute(
            "SELECT event_id, event_type, status, attempts, gmail_message_id, error FROM email_outbox ORDER BY event_id"
        ).fetchall()


def fake_gmail(monkeypatch, sent):
    def send(to, subject, body):
        sent.append((to, subject, body))
        return {"status": "accepted", "message_id": f"msg-{len(sent)}"}
    monkeypatch.setattr(gmail_server, "send_email", send)
    monkeypatch.setenv("DATABASE_URL", TEST_DB)
    monkeypatch.delenv("MAIL_REDIRECT_TO", raising=False)


def run_worker():
    async def go():
        async with Client(gmail_server.mcp) as client:                 # in-memory MCP session
            async def call(eid):
                return (await client.call_tool("send_registration_email", {"event_id": eid})).data
            return await notifier.process_pending(call, dsn=TEST_DB)
    return asyncio.run(go())


def test_commit_then_email(monkeypatch):
    sent = []
    fake_gmail(monkeypatch, sent)
    assert svc.add_enrollment(AMY, "CS3009301")["ok"]
    assert not svc.add_enrollment(AMY, "ET4209701")["ok"]              # conflict (T8): rolled back, no event
    assert run_worker() == {"sent": 1, "retry": 0, "failed": 0}

    to, subject, body = sent[0]
    assert to == "b11202012@example.edu"                                 # recipient from the database
    assert subject == "[Course Registration] CS3009301 Operating Systems confirmed"
    assert "M6  Mon 13:20-14:10  (TR-313)" in body and "T8  Tue 15:30-16:20  (TR-409-2)" in body
    assert "Instructor:  Shin-Ming Cheng" in body and "now 3 credits" in body
    assert [(e["status"], e["gmail_message_id"]) for e in outbox()] == [("SENT", "msg-1")]
    assert run_worker() == {"sent": 0, "retry": 0, "failed": 0}         # never sent twice


def test_redirect_for_demos(monkeypatch):
    sent = []
    fake_gmail(monkeypatch, sent)
    monkeypatch.setenv("MAIL_REDIRECT_TO", "me@gmail.com")
    svc.add_enrollment(AMY, "CS3009301")
    run_worker()
    assert sent[0][0] == "me@gmail.com"


def test_gmail_error_retries_then_fails(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DB)
    monkeypatch.setattr(gmail_server, "send_email", lambda *a: (_ for _ in ()).throw(ToolError("GMAIL_HTTP_503: busy")))
    svc.add_enrollment(AMY, "CS3009301")
    for expected in ("PENDING", "PENDING", "FAILED"):
        run_worker()
        assert outbox()[0]["status"] == expected
    assert outbox()[0]["attempts"] == 3


def test_auth_error_stops_worker_and_keeps_event(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", TEST_DB)

    def no_token(*a):
        raise gmail_server.GmailAuthError("mail/token.json not found")
    monkeypatch.setattr(gmail_server, "send_email", no_token)
    svc.add_enrollment(AMY, "CS3009301")
    try:
        run_worker()
        raise AssertionError("worker should stop")
    except notifier.StopWorker as e:
        assert "AUTH" in str(e)
    row = outbox()[0]
    assert row["status"] == "PENDING" and row["attempts"] == 0           # will be sent after re-authorizing


def test_drop_email_text(monkeypatch):
    sent = []
    fake_gmail(monkeypatch, sent)
    svc.add_enrollment(AMY, "CS3009301")
    svc.drop_enrollment(AMY, "CS3009301")
    run_worker()
    assert [s[1] for s in sent] == ["[Course Registration] CS3009301 Operating Systems confirmed",
                                    "[Course Registration] CS3009301 Operating Systems dropped"]
