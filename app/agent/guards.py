"""Guardrails for the write tools: the model may only change what the USER asked for.

Seen with Llama 3.2 3B: for "auto select course to 18 credits" (a feature the system does not
have) it called add_course and drop_course on sections the user never mentioned. The tools now
check the user's own recent words before writing:

  add_course   the user named the section, its course ID or its title
               (several sections: the section ID, or just its letter after the "which one?" question)
  drop_course  the user named the section, its course ID or its title
  set_grade    the user named the student ID and the grade
  (plan)       add_course also runs for every section of a plan the user just answered "yes" to

"Recent" = the user's latest two messages, so "Add Web Programming" -> (question) -> "yes" works,
but something said many turns ago does not count.
"""
import json
import re

from langchain_core.messages import HumanMessage, ToolMessage

from app import registration_service as svc

RECENT_USER_MESSAGES = 2
GRADE_RE = re.compile(r"(?<![\w-])(A\+|A-|A|B\+|B-|B|C\+|C-|C|D|F)(?![\w+-])", re.IGNORECASE)
# Words allowed around a choice ("I'll take B please"); anything else -> let the model handle it.
FILLER = {
    "add", "take", "choose", "pick", "want", "i", "i'll", "ill", "i'd", "id", "like", "would", "the", "one",
    "section", "sec", "class", "course", "option", "please", "pls", "ok", "okay", "yes", "yeah", "sure",
    "me", "for", "that", "this", "sign", "up", "enroll", "register", "in", "it", "to", "go", "with",
    "let's", "lets", "thanks", "thank", "you",
}


def _is_user(m) -> bool:
    return isinstance(m, HumanMessage) and m.name is None and isinstance(m.content, str)


def recent_user_texts(messages: list, n: int = RECENT_USER_MESSAGES) -> list[str]:
    return [m.content for m in messages if _is_user(m)][-n:]


def _said(messages: list) -> str:
    return " ".join(recent_user_texts(messages)).upper()


def _words(text: str) -> set[str]:
    return set(re.findall(r"[A-Z0-9]+", text.upper()))


def names_course(section: dict, messages: list) -> bool:
    """The user's recent words contain the section ID, the course ID or a word of the title."""
    said = _said(messages)
    if section["section_id"] in said or section["course_id"] in said or section["title"].upper() in said:
        return True
    title_words = {w for w in _words(section["title"]) if len(w) >= 4}
    return bool(title_words & _words(said))


# ---------------------------------------------------------------- "which one?" -> "B"
def pending_choice(messages: list) -> list[dict] | None:
    """Options of the "several sections, which one?" question, if the previous turn ended with it."""
    starts = [i for i, m in enumerate(messages) if _is_user(m)]
    if len(starts) < 2:
        return None
    for m in reversed(messages[starts[-2]:starts[-1]]):
        if isinstance(m, ToolMessage) and m.name == "add_course":
            try:
                r = json.loads(m.content) if isinstance(m.content, str) else m.content
            except json.JSONDecodeError:
                return None
            return r.get("options") if isinstance(r, dict) and r.get("code") == "NEED_USER_CHOICE" else None
    return None


def resolve_choice(text: str, options: list[dict]) -> str | None:
    """'B', 'b', 'section B', "I'll take B", 'DB101-B please' -> 'DB101-B' when exactly one option fits.
    Questions or any other word ("not B", "what time is B?") -> None (the model handles it)."""
    if not options or "?" in text:
        return None
    ids = {o["section_id"].upper() for o in options}
    by_letter = {i.rsplit("-", 1)[-1]: i for i in ids if "-" in i}
    chosen = set()
    for token in re.findall(r"[A-Za-z0-9'+]+(?:-[A-Za-z0-9]+)*", text):
        up = token.upper()
        if up in ids:
            chosen.add(up)
        elif len(up) == 1 and up in by_letter:
            chosen.add(by_letter[up])
        elif token.lower() not in FILLER:
            return None
    return chosen.pop() if len(chosen) == 1 else None


def choice_from_letter(section_id: str, messages: list) -> str | None:
    """The model passed just 'B' (or 'DB101-B') after the question: the full ID if the user chose it."""
    options = pending_choice(messages)
    texts = recent_user_texts(messages, 1)
    if not options or not texts:
        return None
    chosen = resolve_choice(texts[0], options)
    sec = section_id.strip().upper()
    if chosen and (sec == chosen or sec == chosen.rsplit("-", 1)[-1]):
        return chosen
    return None


# ---------------------------------------------------------------- course plan -> "yes"
YES_STRONG = {"yes", "y", "yeah", "yep", "ok", "okay", "sure", "confirm", "go"}
YES_WORDS = YES_STRONG | {"please", "do", "it", "add", "them", "all", "ahead", "sounds", "good", "great", "fine",
                          "that", "those", "thanks", "thank", "you", "the", "plan", "these", "of"}


def _previous_turn_tool(messages: list, tool_name: str):
    """Parsed result of `tool_name` in the previous turn (between the last two user messages), else None."""
    starts = [i for i, m in enumerate(messages) if _is_user(m)]
    if len(starts) < 2:
        return None
    for m in reversed(messages[starts[-2]:starts[-1]]):
        if isinstance(m, ToolMessage) and m.name == tool_name:
            try:
                return json.loads(m.content) if isinstance(m.content, str) else m.content
            except json.JSONDecodeError:
                return None
    return None


def pending_plan(messages: list) -> list[str] | None:
    """Section IDs of the plan proposed in the previous turn (plan_courses), else None."""
    r = _previous_turn_tool(messages, "plan_courses")
    if isinstance(r, dict) and r.get("sections"):
        return [s["section_id"] for s in r["sections"]]
    return None


def pending_interest_question(messages: list) -> bool:
    """The previous turn ended with plan_courses asking "what would you like to focus on?"."""
    r = _previous_turn_tool(messages, "plan_courses")
    return isinstance(r, dict) and bool(r.get("need_interests"))


def is_yes(text: str) -> bool:
    """'yes', 'ok add them all', 'yes please' -> True. Questions, 'no', 'not ...', other words -> False."""
    if "?" in text:
        return False
    words = re.findall(r"[a-z']+", text.lower())
    return bool(words) and set(words) <= YES_WORDS and bool(set(words) & YES_STRONG or {"add", "all"} <= set(words))


def plan_confirmed(messages: list) -> list[str]:
    """The plan's section IDs if the user's latest message accepts it, else []."""
    plan = pending_plan(messages)
    texts = recent_user_texts(messages, 1)
    return plan if plan and texts and is_yes(texts[0]) else []


# ---------------------------------------------------------------- per-tool checks
def not_requested(action: str) -> dict:
    return {"ok": False, "code": "NOT_REQUESTED", "action": action,
            "message": f"The user did not ask to {action} this. Nothing was changed. "
                       "Ask the user what they want; do not call the tool again."}


def check_add(section_id: str, messages: list, brief) -> dict | None:
    """None = allowed. Otherwise a result for the model / fixed reply."""
    sec = section_id.strip().upper()
    if sec in _said(messages) or choice_from_letter(sec, messages) == sec or sec in plan_confirmed(messages):
        return None
    section = svc.get_section(sec)
    if section is None:
        return None                                   # the service reports SECTION_NOT_FOUND
    if not names_course(section, messages):
        return not_requested("add")
    siblings = svc.sections_of_course(section["course_id"])
    if len(siblings) <= 1:
        return None                                   # "Add Web Programming": one section, named course
    return {
        "ok": False, "code": "NEED_USER_CHOICE",
        "message": "Several sections exist and the user has not chosen one. "
                   "Show these options and ask the user to choose. Do not add anything yet.",
        "options": [brief(r) for r in siblings],
    }


def check_drop(section_id: str, messages: list) -> dict | None:
    sec = section_id.strip().upper()
    if sec in _said(messages):
        return None
    section = svc.get_section(sec)
    if section is not None and names_course(section, messages):
        return None                                   # "Drop Database Systems" (one section per course)
    return not_requested("drop")


def check_grade(section_id: str, student_id: str, grade: str, messages: list) -> dict | None:
    texts = recent_user_texts(messages)
    said = " ".join(texts).upper()
    stu = (student_id or "").strip().upper()
    grades_said = {g.upper() for t in texts for g in GRADE_RE.findall(t) if g != "a"}   # "a" = article
    section = svc.get_section(section_id)
    section_ok = section is not None and names_course(section, messages)
    if stu and stu in said and (grade or "").strip().upper() in grades_said and section_ok:
        return None
    return not_requested("change a grade")
