"""Outbox worker: sends confirmation emails AFTER the registration has committed.

    python -m mail.notifier            # keep running, check every 5 s
    python -m mail.notifier --once     # send what is pending, then exit

Flow (Lecture 03, "commit, then notify"):
  1. registration_service writes enrollment + email_outbox row in ONE transaction
     (rolled back -> no row -> no email).
  2. This worker claims a PENDING row (FOR UPDATE SKIP LOCKED, so two workers never
     take the same row) and marks it SENDING.
  3. It calls the MCP tool send_registration_email(event_id) on mail/gmail_server.py.
  4. Result is recorded: SENT + Gmail message id, back to PENDING for a retry,
     or FAILED. Database success and email status are separate outcomes.
"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

import psycopg
from fastmcp import Client
from fastmcp.client.transports import PythonStdioTransport
from fastmcp.exceptions import ToolError
from psycopg.rows import dict_row

from app.config import DATABASE_URL

SERVER = Path(__file__).resolve().with_name("gmail_server.py")
MAX_ATTEMPTS = 3


class StopWorker(Exception):
    """Gmail authorization is broken: retrying would not help."""


def claim(conn):
    return conn.execute(
        """UPDATE email_outbox SET status = 'SENDING', attempts = attempts + 1
           WHERE event_id = (
               SELECT event_id FROM email_outbox
               WHERE status = 'PENDING' AND attempts < %s
               ORDER BY event_id
               FOR UPDATE SKIP LOCKED
               LIMIT 1)
           RETURNING event_id, attempts""",
        (MAX_ATTEMPTS,),
    ).fetchone()


def _set(conn, event_id, status, *, error=None, message_id=None, undo_attempt=False):
    conn.execute(
        """UPDATE email_outbox
           SET status = %s, error = %s, gmail_message_id = COALESCE(%s, gmail_message_id),
               attempts = attempts - %s
           WHERE event_id = %s""",
        (status, error, message_id, 1 if undo_attempt else 0, event_id),
    )


async def process_pending(call_tool, dsn: str = DATABASE_URL) -> dict:
    """Send every PENDING event once. `call_tool(event_id)` returns the MCP tool's result dict."""
    counts = {"sent": 0, "retry": 0, "failed": 0}
    with psycopg.connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        while job := claim(conn):
            event_id = job["event_id"]
            try:
                result = await call_tool(event_id)
            except ToolError as e:                      # the server says it did NOT send
                msg = str(e)
                if msg.startswith("AUTH:"):
                    _set(conn, event_id, "PENDING", error=msg, undo_attempt=True)
                    raise StopWorker(msg) from e
                final = job["attempts"] >= MAX_ATTEMPTS
                _set(conn, event_id, "FAILED" if final else "PENDING", error=msg)
                counts["failed" if final else "retry"] += 1
                print(f"  event {event_id}: {'FAILED' if final else 'will retry'} ({msg})")
                if not final:
                    break                                # try again on the next round
            except Exception as e:                       # timeout / crash: maybe sent, maybe not
                _set(conn, event_id, "FAILED",
                     error=f"UNKNOWN_OUTCOME: {e!r}. Check the Gmail Sent folder before resending.")
                counts["failed"] += 1
                print(f"  event {event_id}: unknown outcome, marked FAILED ({e!r})")
            else:
                _set(conn, event_id, "SENT", message_id=result["message_id"])
                counts["sent"] += 1
                print(f"  event {event_id}: sent to {result.get('to')} (Gmail id {result['message_id']})")
    return counts


def _warn_stuck(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        n = conn.execute("SELECT count(*) FROM email_outbox WHERE status = 'SENDING'").fetchone()[0]
    if n:
        print(f"Warning: {n} event(s) stuck in SENDING (worker stopped mid-send). "
              "Check the Gmail Sent folder, then set them to SENT or PENDING by hand.")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Send pending registration emails.")
    parser.add_argument("--once", action="store_true", help="process pending events once and exit")
    parser.add_argument("--interval", type=float, default=5.0, help="seconds between checks")
    args = parser.parse_args()

    _warn_stuck(DATABASE_URL)
    # stdio subprocesses do not inherit our environment: pass what the server needs.
    env = {"DATABASE_URL": DATABASE_URL}
    if os.environ.get("MAIL_REDIRECT_TO"):
        env["MAIL_REDIRECT_TO"] = os.environ["MAIL_REDIRECT_TO"]
    transport = PythonStdioTransport(SERVER, env=env, python_cmd=sys.executable)

    async with Client(transport) as client:
        tools = [t.name for t in await client.list_tools()]
        print(f"Connected to MCP server {SERVER.name}, tools: {tools}")

        async def call(event_id: int) -> dict:
            result = await client.call_tool("send_registration_email", {"event_id": event_id}, timeout=60)
            return result.data

        print("Watching email_outbox. Press Ctrl+C to stop.")
        while True:
            try:
                counts = await process_pending(call)
            except StopWorker as e:
                print(f"Stopped: {e}")
                return 1
            if any(counts.values()):
                print(f"Round done: {counts}")
            if args.once:
                return 0
            await asyncio.sleep(args.interval)


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("Stopped.")
