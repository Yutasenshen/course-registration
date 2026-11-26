"""Fixed replies for write actions (add / drop / grade).

After a write tool runs, the answer is built here from the tool's result instead of
asking the LLM to phrase it. The reply can never claim success when the database says
otherwise, and it saves one model call. Search and catalog questions still go to the LLM.
"""
import json

WRITE_TOOLS = {"add_course", "drop_course", "set_grade"}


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
