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

# 寫入工具：執行後由 confirm 節點用固定句子回報
WRITE_TOOLS = {"add_course", "drop_course", "set_grade"}
# 讀取工具：執行後由 answer 節點直接列出結果
READ_TOOLS = {"search_courses", "get_section_schedule", "query_catalog",
              "list_my_enrollments", "list_my_sections", "list_roster", "suggest_courses",
              "plan_courses", "list_department_topics"}


# 一個班級的一行文字：班號、課名、學分、教師、時間、名額
def _brief_line(s: dict) -> str:
    """One line for a section in the tools' compact form (tools._brief)."""
    extra = [f"{s['credits']} credits"] if s.get("credits") is not None else []
    if s.get("ge_area"):
        extra.append(f"general education area {s['ge_area']}")
    if s.get("seats"):
        extra.append(f"seats {s['seats']}")
    if s.get("instructor"):
        extra.append(s["instructor"])
    time = f": {s['time']}" if s.get("time") else ""
    return f"• {s['section_id']} {s.get('title', '')}{time}" + (f" ({', '.join(extra)})" if extra else "")


PERIOD_ORDER = ["0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "A", "B", "C", "D"]


def _slot_order(r: dict) -> tuple:
    """Rows come in any order (the model's SQL may have no ORDER BY): sort by weekday, then period."""
    slot = r.get("slot") or f"{r.get('day') or ''}{r.get('period') or ''}"
    day, period = slot[:1], slot[1:]
    return ("MTWRFSU".find(day) if day else 9,
            PERIOD_ORDER.index(period) if period in PERIOD_ORDER else 99)


# 把 Text-to-SQL 的結果（每節一列）合併成每班一行
def _catalog_lines(rows: list[dict]) -> list[str]:
    """query_catalog rows (one row per class period) -> one line per section, only returned columns.
    Periods are shown in NTUST notation: W6,W7 (TR-512)."""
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
        meetings = []                                     # [[codes], room]
        for r in sorted(group, key=_slot_order):
            code = r.get("slot") or (f"{r['day']}{r['period']}" if r.get("day") and r.get("period") else r.get("day"))
            if not code:
                continue
            room = r.get("room")
            if meetings and meetings[-1][1] == room:
                if code not in meetings[-1][0]:
                    meetings[-1][0].append(code)
            else:
                meetings.append([[code], room])
        meetings = [",".join(codes) + (f" ({room})" if room else "") for codes, room in meetings]
        extra = []
        if first.get("credits") is not None:
            extra.append(f"{first['credits']} credits")
        if first.get("instructor"):
            extra.append(first["instructor"])
        line = f"• {first['section_id']} {first.get('title', '')}".rstrip()
        if meetings:
            line += ": " + "; ".join(meetings)
        lines.append(line + (f" ({', '.join(extra)})" if extra else ""))
    return lines


# 沒排進方案的興趣：逐一說明原因，能自己加選的列出來
MISSING_WHY = {
    "general_only": "the only {t} courses you could take are general education courses, which you asked me to leave out.",
    "busy": "every {t} course open to you overlaps your schedule, is full, or needs more credits than you have left.",
    "not_eligible": "no {t} course is open to you (department, year or degree rules).",
}


def _missing_lines(r: dict) -> str:
    out = []
    for m in r.get("missing_interests") or []:
        t = m["interest"]
        if m["status"] == "fits_alone" and m.get("options"):
            out.append(f"No {t} course fits into this plan together with the others. You can still add one "
                       f"yourself instead of a course above:\n" + "\n".join(_brief_line(o) for o in m["options"]))
        elif m["status"] in MISSING_WHY:
            out.append(f"No {t} course in this plan: " + MISSING_WHY[m["status"]].format(t=t))
    return ("\n" + "\n".join(out)) if out else ""


# 自動選課方案的回覆：列出建議班級，並詢問是否全部加選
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
    text += _missing_lines(r)
    if r.get("exclude_general"):
        text += '\nGeneral education courses are left out, as you asked (say "include general courses" to bring them back).'
    return text + '\nReply "yes" to add all of them, or tell me which course you want instead.'


ROSTER_ERRORS = {
    "FORBIDDEN": "You can only see the students of sections you teach. Ask \"List my sections\" to see them.",
    "SECTION_NOT_FOUND": "That course code does not exist. Ask \"List my sections\" to see yours.",
}


# 依讀取工具的種類產生固定格式回覆；結果是錯誤時回傳 None
def describe_read(tool_name: str, r) -> str | None:
    """Fixed answer from a read tool's result, or None if the result is an error / unusable."""
    if tool_name == "list_roster" and isinstance(r, dict) and r.get("code") in ROSTER_ERRORS:
        # Seen with Llama 3.2 3B: FORBIDDEN -> "the course code is not unique, give me the semester".
        return ROSTER_ERRORS[r["code"]]
    if isinstance(r, dict) and r.get("ok") is False:
        return None
    if tool_name == "list_my_sections" and isinstance(r, list):
        if not r:
            return "You teach no sections this term."
        return "Here is what I found:\n" + "\n".join(_brief_line(s) for s in r)
    if tool_name == "search_courses" and isinstance(r, dict) and isinstance(r.get("sections"), list):
        if not r["sections"]:
            return "I found no matching course sections."
        more = r.get("total", 0) - len(r["sections"])
        scope = ("general education" if r.get("dept") == "GEN" else f"{r['dept']} department") if r.get("dept") else ""
        if r.get("area"):
            scope += f", area {r['area']}"
        if r.get("topic"):
            scope = ", ".join(x for x in (f"topic: {r['topic']}", scope) if x)
        if r.get("general_left_out"):
            scope = ", ".join(x for x in (scope, "general education left out") if x)
        head = f"Here is what I found ({scope}):\n" if scope else "Here is what I found:\n"
        return (head + "\n".join(_brief_line(s) for s in r["sections"])
                + (f"\n... and {more} more. Add a word to narrow the search." if more > 0 else ""))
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
    if tool_name == "list_department_topics" and isinstance(r, dict) and "topics" in r:
        if not r["topics"]:
            return f"I found no course topics for {r.get('department_name')} this term."
        lines = [f"• {x['topic']}: {x['you_can_take']} of {x['sections']} sections open to you" for x in r["topics"]]
        return (f"Course topics of {r.get('department_name')} ({r.get('department')}) this term:\n" + "\n".join(lines)
                + '\nTo plan around one, say for example "auto select ' + r["topics"][0]["topic"]
                + ' courses to 18 credits".')
    if tool_name == "suggest_courses" and isinstance(r, dict) and "sections" in r:
        have = f"You have {r.get('current_credits')} / {r.get('max_credits')} credits"
        if not r["sections"]:
            return (have + ". No other section fits: the rest overlap your schedule, are full, "
                    "or have too many credits.")
        more = r.get("total", 0) - len(r["sections"])
        return (have + f", so {r.get('remaining_credits')} credits are left. "
                "These sections fit your current schedule (best matches for your department and year first):\n"
                + "\n".join(_brief_line(s) for s in r["sections"])
                + (f"\n... and {more} more." if more > 0 else "")
                + "\nEach one fits on its own; two of them may still overlap each other. "
                  "I will not add any of them unless you ask.")
    if tool_name == "list_roster" and isinstance(r, dict) and "students" in r:
        head = f"{r.get('section_id')} {r.get('title', '')}".strip()
        if not r["students"]:
            return f"No students are enrolled in {head}."
        lines = [f"• {s['student_id']} {s['name']} (grade: {s.get('grade') or 'not set'})" for s in r["students"]]
        return f"Students in {head}:\n" + "\n".join(lines)
    return None


YEAR_NAMES = {1: "first", 2: "second", 3: "third", 4: "fourth"}


# 把錯誤代碼（衝堂、超修、額滿…）轉成給使用者看的說明
# ISO 時間字串轉成台北時間，例如 Tue 2027-01-05 09:00
def _taipei(iso: str | None) -> str:
    from datetime import datetime, timedelta, timezone
    try:
        t = datetime.fromisoformat(iso).astimezone(timezone(timedelta(hours=8)))
    except (TypeError, ValueError):
        return str(iso)
    return t.strftime("%a %Y-%m-%d %H:%M")


def _reason(r: dict) -> str:
    code = r.get("code")
    if code == "CREDIT_LIMIT":
        return (f"{r['current_credits']} + {r['section_credits']} credits would exceed the 18-credit limit.")
    if code == "SCHEDULE_CONFLICT":
        slot = f" (both meet in {r['conflict_slot']})" if r.get("conflict_slot") else ""
        return f"it overlaps with {r['conflict_with']} {r['conflict_title']}{slot}."
    if code == "GRADUATE_ONLY":
        oy = r.get("open_year")
        if not oy:
            return "this is a graduate course and it is not open to undergraduate students."
        who = f"{YEAR_NAMES.get(oy, oy)}-year and older undergraduates"
        if r.get("open_own_dept"):
            who += f" of the {r.get('department')} department"
        return f"this is a graduate course; during add/drop it is open only to {who}."
    if code == "UNDERGRADUATE_ONLY":
        return "master students can only take graduate courses, and this is an undergraduate course."
    if code == "DEPARTMENT_RESTRICTED":
        if r.get("only_depts"):
            return f"only students of {', '.join(r['only_depts'])} may take this section."
        return f"students of {', '.join(r.get('excluded_depts') or [])} may not take this section."
    if code == "ID_PARITY":
        return f"this section is only for students whose student ID ends in an {r.get('id_parity')} number."
    if code == "REGISTRATION_CLOSED":
        # 不在加退選開放時段：說明開放或截止的時間（台北時間）
        if r.get("state") == "not_open":
            return f"add / drop opens on {_taipei(r.get('opens_at'))} (Taipei time); you can browse courses until then."
        return f"add / drop closed on {_taipei(r.get('closes_at'))} (Taipei time)."
    return {
        "ALREADY_ENROLLED": "you are already enrolled in this section.",
        "SAME_COURSE": f"you already take another section of this course ({r.get('existing_section')}).",
        "SECTION_FULL": "this section is full.",
        "SECTION_CANCELLED": "this section has been cancelled by the registrar.",
        "SECTION_NOT_FOUND": "that course code does not exist. Try \"Find courses about ...\" first.",
        "NOT_ENROLLED": "that enrollment does not exist.",
        "GRADED": "the course already has a grade and cannot be dropped.",
        "FORBIDDEN": "you do not have permission to do this.",
        "BAD_GRADE": r.get("message", "the grade is not valid."),
    }.get(code, r.get("message", code or "unknown error."))


# 寫入工具的固定回覆：成功或失敗都依資料庫實際回傳的結果
def describe(tool_name: str, r: dict) -> str:
    if r.get("code") == "NEED_USER_CHOICE":
        opts = r["options"]
        lines = [f"({i}) {o['section_id']} {o['title']} - {o.get('instructor') or 'TBA'} - {o['time']} "
                 f"(seats {o['seats']})" for i, o in enumerate(opts, 1)]
        numbers = " or ".join(str(i) for i in range(1, len(opts) + 1))
        head = "This course has several sections you can take:" if len(opts) > 1 else \
               "This is the section of this course you can take:"
        return (head + "\n" + "\n".join(lines) + f"\nWhich one would you like? Type just the number ({numbers}), "
                "the instructor's name, or the course code, e.g. " + opts[0]["section_id"] + ".")
    if r.get("code") == "NOT_REQUESTED":
        return {
            "add": "I did not add anything. Tell me which course you want, for example: Add CS3009301. "
                   "To see what still fits your schedule, ask: What can I still take?",
            "drop": "I did not drop anything. To drop a course, type its course code or its day, for example: "
                    "Drop CS3009301, or Drop the course on Monday.",
        }.get(r.get("action"), "I did not change any grade. Tell me the course code, the student ID and the "
                               "grade, for example: Set B11315027 in CS3009301 to B+.")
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


# 一次加選多門課（自動選課）時，整理成功與失敗的清單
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


# confirm 節點使用：把本輪所有寫入工具的結果組成回覆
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


_SECTION_ID = re.compile(r"\b[A-Z]{2}[0-9G]\d{2}[0-9A-Z][0357]\d{2}\b")
_CATALOG_TOOLS = {"search_courses", "get_section_schedule", "query_catalog", "suggest_courses"}


# answer 節點使用：把讀取工具的結果組成回覆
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
        reply += f"\nTo add one, tell me its course code (for example {first.group(0)})."
    return reply
