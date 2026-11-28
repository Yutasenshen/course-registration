"""Fixed replies built from tool results.

Write actions (add / drop / grade): after a write tool runs, the answer is built here from
the tool's result instead of asking the LLM to phrase it. The reply can never claim success
when the database says otherwise, and it saves one model call.

Read tools (search, catalog, schedule, roster): the LLM phrases the answer, but when verify
finds times or seat numbers that no tool returned, describe_read() lists the tool's own
result instead (graph.verify). Only fields the tool returned are shown.
"""
import json

WRITE_TOOLS = {"add_course", "drop_course", "set_grade"}
READ_TOOLS = {"search_courses", "get_section_schedule", "query_catalog",
              "list_my_enrollments", "list_my_sections", "list_roster"}
_DAYS = ["", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _brief_line(s: dict) -> str:
    """One line for a section in the tools' compact form (tools._brief)."""
    extra = [f"{s['credits']} credits"] if s.get("credits") is not None else []
    if s.get("seats"):
        extra.append(f"seats {s['seats']}")
    if s.get("instructor"):
        extra.append(s["instructor"])
    time = f": {s['time']}" if s.get("time") else ""
    return f"• {s['section_id']} {s.get('title', '')}{time}" + (f" ({', '.join(extra)})" if extra else "")


def _catalog_lines(rows: list[dict]) -> list[str]:
    """query_catalog rows (one row per class meeting) -> one line per section, only returned columns."""
    order, by_id = [], {}
    for r in rows:
        key = r.get("section_id") or json.dumps(r, sort_keys=True)
        if key not in by_id:
            order.append(key)
            by_id[key] = []
        by_id[key].append(r)
    lines = []
    for key in order:
        group = by_id[key]
        first = group[0]
        if "section_id" not in first:                      # e.g. SELECT DISTINCT title, credits
            lines.append("• " + ", ".join(f"{k}: {v}" for k, v in first.items()))
            continue
        meetings = []
        for r in group:
            day = _DAYS[r["day_of_week"]] if isinstance(r.get("day_of_week"), int) and 1 <= r["day_of_week"] <= 7 else ""
            t = f"{r['start_time']}-{r['end_time']}" if r.get("start_time") and r.get("end_time") else ""
            m = " ".join(x for x in (day, t, f"({r['room']})" if r.get("room") else "") if x)
            if m and m not in meetings:
                meetings.append(m)
        extra = []
        if first.get("credits") is not None:
            extra.append(f"{first['credits']} credits")
        if first.get("instructor"):
            extra.append(first["instructor"])
        line = f"• {first['section_id']} {first.get('title', '')}".rstrip()
        if meetings:
            line += ": " + ", ".join(meetings)
        lines.append(line + (f" ({', '.join(extra)})" if extra else ""))
    return lines


def describe_read(tool_name: str, r) -> str | None:
    """Fixed answer from a read tool's result, or None if the result is an error / unusable."""
    if isinstance(r, dict) and r.get("ok") is False:
        return None
    if tool_name in ("search_courses", "list_my_sections") and isinstance(r, list):
        if not r:
            return "I found no matching course sections."
        return "Here is what I found:\n" + "\n".join(_brief_line(s) for s in r)
    if tool_name == "get_section_schedule" and isinstance(r, dict) and r.get("section_id"):
        return "Here is what I found:\n" + _brief_line(r)
    if tool_name == "query_catalog" and isinstance(r, dict) and isinstance(r.get("rows"), list):
        if not r["rows"]:
            return "No course in the catalog matches that question."
        return "Here is what I found:\n" + "\n".join(_catalog_lines(r["rows"]))
    if tool_name == "list_my_enrollments" and isinstance(r, dict) and "sections" in r:
        total = f"Total: {r.get('total_credits')} / {r.get('max_credits')} credits."
        if not r["sections"]:
            return "You are not enrolled in any section this term. " + total
        return "You are enrolled in:\n" + "\n".join(_brief_line(s) for s in r["sections"]) + "\n" + total
    if tool_name == "list_roster" and isinstance(r, dict) and "students" in r:
        head = f"{r.get('section_id')} {r.get('title', '')}".strip()
        if not r["students"]:
            return f"No students are enrolled in {head}."
        lines = [f"• {s['student_id']} {s['name']} (grade: {s.get('grade') or 'not set'})" for s in r["students"]]
        return f"Students in {head}:\n" + "\n".join(lines)
    return None


def read_fallback(tool_messages: list) -> str | None:
    """Fixed answer from the LAST successful read-tool result in tool_messages (newest wins)."""
    for m in reversed(tool_messages):
        if m.name not in READ_TOOLS:
            continue
        try:
            result = json.loads(m.content) if isinstance(m.content, str) else m.content
        except json.JSONDecodeError:
            continue
        text = describe_read(m.name, result)
        if text:
            return text
    return None


def _reason(r: dict) -> str:
    code = r.get("code")
    if code == "CREDIT_LIMIT":
        return (f"{r['current_credits']} + {r['section_credits']} credits would exceed the 18-credit limit.")
    if code == "SCHEDULE_CONFLICT":
        return f"it overlaps with {r['conflict_with']} ({r['conflict_title']})."
    return {
        "ALREADY_ENROLLED": "you are already enrolled in this section.",
        "SAME_COURSE": f"you already take another section of this course ({r.get('existing_section')}).",
        "SECTION_FULL": "this section is full.",
        "SECTION_NOT_FOUND": "that section does not exist. Try \"Find courses about ...\" first.",
        "NOT_ENROLLED": "that enrollment does not exist.",
        "GRADED": "the course already has a grade and cannot be dropped.",
        "FORBIDDEN": "you do not have permission to do this.",
        "BAD_GRADE": r.get("message", "the grade is not valid."),
    }.get(code, r.get("message", code or "unknown error."))


def describe(tool_name: str, r: dict) -> str:
    if r.get("code") == "NEED_USER_CHOICE":
        lines = [f"• {o['section_id']} {o['title']}: {o['time']} (seats {o['seats']})" for o in r["options"]]
        return ("This course has several sections:\n" + "\n".join(lines)
                + "\nWhich one would you like? Please type the section ID, e.g. "
                + r["options"][0]["section_id"] + ".")
    if tool_name == "add_course":
        if r.get("ok"):
            return (f"Registration confirmed: {r['section_id']} {r.get('title', '')}. "
                    f"You now have {r['total_credits']} credits. A confirmation email will be sent.")
        return f"Registration rejected: {_reason(r)}"
    if tool_name == "drop_course":
        if r.get("ok"):
            return f"Dropped {r['section_id']}. You now have {r['total_credits']} credits."
        return f"Could not drop the course: {_reason(r)}"
    if tool_name == "set_grade":
        if r.get("ok"):
            what = f"set to {r['grade']}" if r.get("grade") else "cleared"
            return f"Saved: the grade of {r['student_id']} in {r['section_id']} is {what}."
        return f"Could not save the grade: {_reason(r)}"
    return json.dumps(r)


def reply_for(tool_messages: list) -> str:
    """One reply for all write-tool results of the latest tool step."""
    parts = []
    for m in tool_messages:
        try:
            result = json.loads(m.content) if isinstance(m.content, str) else m.content
        except json.JSONDecodeError:
            result = {"ok": False, "message": str(m.content)}
        parts.append(describe(m.name, result if isinstance(result, dict) else {}))
    return "\n".join(parts)
