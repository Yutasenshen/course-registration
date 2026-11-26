"""MCP server exposing ONE tool: send the confirmation email for one outbox event.

Started as a stdio subprocess by mail/notifier.py (not by the LLM agent).
The caller passes only an event_id: the recipient and the text come from the
database and a fixed template, so nobody can make this tool send arbitrary mail.

Environment (passed in by notifier.py, because stdio subprocesses get a minimal env):
    DATABASE_URL      the course_reg database
    MAIL_REDIRECT_TO  optional: send every email to this address instead (for demos)
"""
import os
from datetime import datetime

import psycopg
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from googleapiclient.errors import HttpError
from psycopg.rows import dict_row

from gmail_sender import GmailAuthError, send_email

mcp = FastMCP("Registration Mail")
DAYS = ["", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def load_event(event_id: int) -> dict | None:
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
        ev = conn.execute(
            """SELECT o.event_id, o.event_type, o.created_at, o.section_id,
                      st.student_id, st.name, st.email,
                      c.course_id, c.title, c.credits, s.term, i.name AS instructor
               FROM email_outbox o
               JOIN students st   ON st.student_id = o.student_id
               JOIN sections s    ON s.section_id = o.section_id
               JOIN courses c     ON c.course_id = s.course_id
               JOIN instructors i ON i.instructor_id = s.instructor_id
               WHERE o.event_id = %s""",
            (event_id,),
        ).fetchone()
        if ev is None:
            return None
        ev["meetings"] = conn.execute(
            """SELECT day_of_week, to_char(start_time, 'HH24:MI') AS start,
                      to_char(end_time, 'HH24:MI') AS "end", room
               FROM schedules WHERE section_id = %s ORDER BY day_of_week, start_time""",
            (ev["section_id"],),
        ).fetchall()
        ev["total_credits"] = conn.execute(
            """SELECT COALESCE(SUM(c.credits), 0) AS t FROM enrollments e
               JOIN sections s ON s.section_id = e.section_id JOIN courses c ON c.course_id = s.course_id
               WHERE e.student_id = %s AND s.term = %s""",
            (ev["student_id"], ev["term"]),
        ).fetchone()["t"]
    return ev


def render(ev: dict) -> tuple[str, str]:
    """Fixed template -> (subject, body)."""
    enrolled = ev["event_type"] == "ENROLLED"
    action = "confirmed" if enrolled else "dropped"
    subject = f"[Course Registration] {ev['section_id']} {ev['title']} {action}"
    times = "\n".join(
        f"  {DAYS[m['day_of_week']]} {m['start']}-{m['end']}" + (f"  ({m['room']})" if m["room"] else "")
        for m in ev["meetings"]
    ) or "  (no meetings scheduled)"
    when = ev["created_at"].strftime("%Y-%m-%d %H:%M") if isinstance(ev["created_at"], datetime) else ev["created_at"]
    body = f"""Dear {ev['name']},

Your course registration has been {action}.

  Section:     {ev['section_id']}
  Course:      {ev['course_id']} {ev['title']} ({ev['credits']} credits)
  Instructor:  {ev['instructor']}
  Term:        {ev['term']}
  Time:
{times}

Your total for {ev['term']} is now {ev['total_credits']} credits.
Registration time: {when}

This is an automatic message from the University Course Registration System.
"""
    return subject, body


@mcp.tool
def send_registration_email(event_id: int) -> dict:
    """Send the fixed confirmation email for one email_outbox event."""
    ev = load_event(event_id)
    if ev is None:
        raise ToolError(f"Unknown event_id: {event_id}")
    to = os.environ.get("MAIL_REDIRECT_TO") or ev["email"]
    subject, body = render(ev)
    try:
        result = send_email(to, subject, body)
    except GmailAuthError as e:
        raise ToolError(f"AUTH: {e}") from e
    except HttpError as e:
        raise ToolError(f"GMAIL_HTTP_{e.resp.status}: {e.reason}") from e
    return {**result, "to": to}


if __name__ == "__main__":
    mcp.run(transport="stdio", show_banner=False)
