"""Fixed replies built from tool results.

Write actions (add / drop / grade): after a write tool runs, the answer is built here from
the tool's result instead of asking the LLM to phrase it. The reply can never claim success
when the database says otherwise, and it saves one model call.

Read tools (search, catalog, schedule, roster): the model chooses the tool and its arguments,
then read_reply() lists the tool's result (graph `answer` node). Only fields the tool returned
are shown, so the reply cannot contain invented times, seats or enrollments.
"""
import json
import re

WRITE_TOOLS = {"add_course", "drop_course", "set_grade"}
READ_TOOLS = {"search_courses", "get_section_schedule", "query_catalog",
              "list_my_enrollments", "list_my_sections", "list_roster", "suggest_courses",
              "plan_courses"}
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


def _plan_reply(r: dict) -> str:
    cur, mx, left = r.get("current_credits"), r.get("max_credits"), r.get("remaining_credits")
    have = f"You have {cur} / {mx} credits"
    focus = r.get("interests") or []
    head = f"Focus: {', '.join(focus)}. " if focus else ""
    notes = []
    if r.get("unknown_interests"):
        notes.append(f"No course is tagged {', '.join(r['unknown_interests'])}, so I could not match that.")
    if not left:
        return head + have + ", the maximum. There is nothing left to add."
    if not r["sections"]:
        small = r.get("smallest_credits")
        why = (f"the smallest course has {small} credits but only {left} are left" if small and small > left
               else "every remaining section overlaps your schedule, is full, or needs more credits than you have left")
        return head + have + f". I cannot add anything: {why}."
    matched = [x for x in r["sections"] if x.get("matches")]
    if focus and not matched and not r.get("unknown_interests"):
        notes.append(f"No course that fits your schedule matches {', '.join(focus)}, so this plan uses other courses.")
    lines = [_brief_line(x) + (f" - matches: {', '.join(x['matches'])}" if x.get("matches") else "")
             for x in r["sections"]]
    n = len(r["sections"])
    text = (head + have + f". I can add {r.get('plan_credits')} credits with these {n} section" + ("s" if n > 1 else "")
            + " (no time conflicts with each other or with your schedule):\n" + "\n".join(lines)
            + f"\nTotal after adding: {r.get('total_after')} / {mx} credits.")
    if r.get("total_after", 0) < mx:
        text += " That is as close to 18 as your schedule allows."
    if notes:
        text += "\n" + " ".join(notes)
    return text + '\nReply "yes" to add all of them, or tell me which course you want instead.'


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
    if tool_name in ("list_my_enrollments", "get_section_schedule") and isinstance(r, dict) and "sections" in r:
        total = f"Total: {r.get('total_credits')} / {r.get('max_credits')} credits."
        if not r["sections"]:
            return "You are not enrolled in any section this term. " + total
        return "You are enrolled in:\n" + "\n".join(_brief_line(s) for s in r["sections"]) + "\n" + total
    if tool_name == "plan_courses" and isinstance(r, dict) and r.get("need_interests"):
        return (f"You have {r.get('current_credits')} / {r.get('max_credits')} credits, so "
                f"{r.get('remaining_credits')} credits are left. What would you like to focus on? "
                "For example: " + ", ".join(r.get("topics") or ["hardware", "ai", "math", "web"])
                + ' - or say "anything".')
    if tool_name == "plan_courses" and isinstance(r, dict) and "sections" in r:
        return _plan_reply(r)
    if tool_name == "suggest_courses" and isinstance(r, dict) and "sections" in r:
        have = f"You have {r.get('current_credits')} / {r.get('max_credits')} credits"
        if not r["sections"]:
            return (have + ". No other section fits: the rest overlap your schedule, are full, "
                    "or have too many credits.")
        return (have + f", so {r.get('remaining_credits')} credits are left. "
                "These sections fit your current schedule:\n" + "\n".join(_brief_line(s) for s in r["sections"])
                + "\nEach one fits on its own; two of them may still overlap each other. "
                  "I will not add any of them unless you ask.")
    if tool_name == "list_roster" and isinstance(r, dict) and "students" in r:
        head = f"{r.get('section_id')} {r.get('title', '')}".strip()
        if not r["students"]:
            return f"No students are enrolled in {head}."
        lines = [f"• {s['student_id']} {s['name']} (grade: {s.get('grade') or 'not set'})" for s in r["students"]]
        return f"Students in {head}:\n" + "\n".join(lines)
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
        letters = [o["section_id"].rsplit("-", 1)[-1] for o in r["options"] if "-" in o["section_id"]]
        how = (f"just the letter ({' or '.join(letters)}) or the section ID, e.g. {r['options'][0]['section_id']}."
               if letters else f"the section ID, e.g. {r['options'][0]['section_id']}.")
        return ("This course has several sections:\n" + "\n".join(lines)
                + "\nWhich one would you like? Type " + how)
    if r.get("code") == "NOT_REQUESTED":
        return {
            "add": "I did not add anything. Tell me which course you want, for example: Add WEB110-A. "
                   "To see what still fits your schedule, ask: What can I still take?",
            "drop": "I did not drop anything. To drop a course, type its section ID, for example: Drop DB101-A.",
        }.get(r.get("action"), "I did not change any grade. Tell me the section, the student ID and the "
                               "grade, for example: Set S003 in DB101-A to B+.")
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


def _batch_add_reply(results: list[dict]) -> str:
    """Several add_course results at once (a confirmed plan): one line each, then the final total."""
    lines, totals = [], []
    for r in results:
        if r.get("ok"):
            lines.append(f"Registration confirmed: {r['section_id']} {r.get('title', '')}.")
            totals.append(r["total_credits"])
        else:
            lines.append(f"Registration rejected for {r.get('section_id', '?')}: {_reason(r)}")
    if totals:
        lines.append(f"You now have {max(totals)} credits. A confirmation email will be sent for each course.")
    return "\n".join(lines)


def reply_for(tool_messages: list) -> str:
    """One reply for all write-tool results of the latest tool step."""
    parsed = []
    for m in tool_messages:
        try:
            result = json.loads(m.content) if isinstance(m.content, str) else m.content
        except json.JSONDecodeError:
            result = {"ok": False, "message": str(m.content)}
        parsed.append((m.name, result if isinstance(result, dict) else {}))
    adds = [r for name, r in parsed if name == "add_course" and r.get("code") not in ("NEED_USER_CHOICE", "NOT_REQUESTED")]
    if len(adds) > 1 and len(adds) == len(parsed):
        return _batch_add_reply(adds)
    parts = []
    for name, result in parsed:
        text = describe(name, result)
        if text not in parts:                       # e.g. two blocked drops -> one line
            parts.append(text)
    return "\n".join(parts)


_SECTION_ID = re.compile(r"\b[A-Z]{2,5}\d{3}-[A-Z]\b")
_CATALOG_TOOLS = {"search_courses", "get_section_schedule", "query_catalog", "suggest_courses"}


def read_reply(tool_messages: list, student: bool = True) -> str | None:
    """The answer for a tool step that only ran read tools: every result in fixed words.
    None if any of them failed (the model then sees the error and can retry, e.g. fix its SQL)."""
    parts, names = [], set()
    for m in tool_messages:
        if m.name not in READ_TOOLS:
            return None
        try:
            result = json.loads(m.content) if isinstance(m.content, str) else m.content
        except json.JSONDecodeError:
            return None
        text = describe_read(m.name, result)
        if text is None:
            return None
        parts.append(text)
        own_schedule = isinstance(result, dict) and "total_credits" in result and "sections" in result
        if not own_schedule:
            names.add(m.name)
    if not parts:
        return None
    reply = "\n\n".join(parts)
    first = _SECTION_ID.search(reply)
    if student and first and names & _CATALOG_TOOLS:
        reply += f"\nTo add one, tell me its section ID (for example {first.group(0)})."
    return reply
