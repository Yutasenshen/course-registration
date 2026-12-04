"""Guardrails for the write tools: the model may only change what the USER asked for.

Seen with Llama 3.2 3B: for "auto select course to 18 credits" (a feature the system does not
have) it called add_course and drop_course on sections the user never mentioned. The tools now
check the user's own recent words before writing:

  add_course   the user named the section, its course ID or its title
               (several sections: after the "which one?" question also its number, e.g. "2",
               or its instructor's name)
  drop_course  the user named the section, its course ID or its title
  set_grade    the user named the student ID and the grade
  (plan)       add_course also runs for every section of a plan the user just answered "yes" to

"Recent" = the user's latest two messages, so "Add Operating Systems" -> (question) -> "2" works,
but something said many turns ago does not count.
"""
import json
import re

from langchain_core.messages import HumanMessage, ToolMessage

from app import registration_service as svc

RECENT_USER_MESSAGES = 2
SECTION_RE = re.compile(r"[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z][0357][0-9]{2}")     # CS3009301
GRADE_RE = re.compile(r"(?<![\w-])(A\+|A-|A|B\+|B-|B|C\+|C-|C|D|F)(?![\w+-])", re.IGNORECASE)
# Words allowed around a choice ("I'll take number 2 please", "the one with Prof. Yao");
# anything else -> let the model handle it.
FILLER = {
    "add", "take", "choose", "pick", "want", "i", "i'll", "ill", "i'd", "id", "like", "would", "the", "one",
    "section", "sec", "class", "course", "option", "please", "pls", "ok", "okay", "yes", "yeah", "sure",
    "me", "for", "that", "this", "sign", "up", "enroll", "register", "in", "it", "to", "go", "with",
    "let's", "lets", "thanks", "thank", "you", "number", "no", "nr", "professor", "prof", "dr", "teacher",
    "instructor", "by", "taught", "of", "mr", "ms", "mrs",
}
# Title words that do not identify a course on their own ("Introduction to ...", "(I)").
GENERIC_TITLE_WORDS = {"INTRODUCTION", "PRINCIPLES", "FUNDAMENTALS", "FUNDAMENTAL", "ADVANCED", "SPECIAL",
                       "TOPICS", "APPLICATIONS", "APPLICATION", "THEORY", "WITH", "FROM", "INTO"}


def _is_user(m) -> bool:
    return isinstance(m, HumanMessage) and m.name is None and isinstance(m.content, str)


def recent_user_texts(messages: list, n: int = RECENT_USER_MESSAGES) -> list[str]:
    return [m.content for m in messages if _is_user(m)][-n:]


def _said(messages: list) -> str:
    return " ".join(recent_user_texts(messages)).upper()


def _words(text: str) -> set[str]:
    return set(re.findall(r"[A-Z0-9]+", text.upper()))


def names_course(section: dict, messages: list) -> bool:
    """The user's recent words contain the section ID, the course ID, the title, or most of the title's
    distinctive words ("Add computer networks" names "Introduction to Computer Networks")."""
    said = _said(messages)
    if section["section_id"] in said or section["course_id"] in said or section["title"].upper() in said:
        return True
    title_words = {w for w in _words(section["title"]) if len(w) >= 4}
    distinctive = (title_words - GENERIC_TITLE_WORDS) or title_words
    if not distinctive:
        return False
    return len(distinctive & _words(said)) / len(distinctive) >= 0.6


# ---------------------------------------------------------------- "which one?" -> "2" / "Yao"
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


def _name_words(name: str) -> set[str]:
    """'Chih-Yuan Yao' -> {'chih-yuan', 'chih', 'yuan', 'yao'} (words of 3+ letters)."""
    words = set()
    for w in re.split(r"[\s,]+", (name or "").lower()):
        w = w.strip(".")
        words |= {x for x in [w, *w.split("-")] if len(x) >= 3}
    return words


def resolve_choice(text: str, options: list[dict]) -> str | None:
    """Answer to the numbered "which one?" list -> the chosen section ID when exactly one option fits:
    '2', '(2)', 'number 2', "I'll take 2", 'CS3009302 please', 'Yao', 'the one with Prof. Chih-Yuan Yao'.
    Questions or any other word ("not 2", "what time is 2?") -> None (the model handles it)."""
    if not options or "?" in text:
        return None
    ids = [o["section_id"].upper() for o in options]
    chosen = set()
    for token in re.findall(r"[A-Za-z0-9'+]+(?:-[A-Za-z0-9]+)*", text):
        up, low = token.upper(), token.lower()
        if up in ids:
            chosen.add(up)
        elif token.isdigit() and 1 <= int(token) <= len(ids):
            chosen.add(ids[int(token) - 1])
        elif low in FILLER:
            continue
        else:
            teachers = {i for i, o in zip(ids, options) if low in _name_words(o.get("instructor", ""))}
            if not teachers:
                return None
            chosen |= teachers if len(teachers) == 1 else {"<ambiguous>", *teachers}
    return chosen.pop() if len(chosen) == 1 else None


def choice_from_reply(section_id: str, messages: list) -> str | None:
    """After the numbered question the model may pass '2', a name or the full ID: the full ID if the
    user's own reply chose exactly that option (the model cannot pick a different one)."""
    options = pending_choice(messages)
    texts = recent_user_texts(messages, 1)
    if not options or not texts:
        return None
    chosen = resolve_choice(texts[0], options)
    sec = (section_id or "").strip().upper()
    if not chosen:
        return None
    number = str([o["section_id"].upper() for o in options].index(chosen) + 1)
    if sec in (chosen, number) or not SECTION_RE.fullmatch(sec):
        return chosen
    return None


# ---------------------------------------------------------------- "Add Operating Systems" without the model
# Seen with Llama 3.2 3B on the real catalog: for "Add Operating Systems" it called search_courses (a list,
# no question) or add_course(section_id="search_courses"). A plain "add <course>" is now matched here.
ADD_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+|i want to\s+|i'd like to\s+|i would like to\s+)?"
    r"(?:add|enroll(?:\s+me)?\s+in|register(?:\s+me)?\s+(?:for|in)|sign\s+me\s+up\s+for)\s+"
    r"(?:the\s+)?(?:course\s+|class\s+)?(?P<target>.+?)\s*(?:course|class)?\s*(?:please)?[.!]*\s*$",
    re.IGNORECASE)
COURSE_RE = re.compile(r"[A-Z]{2}[0-9G][0-9]{2}[0-9A-Z]")                   # CS3009


def add_request_target(text: str) -> str | None:
    """'Add Operating Systems' -> 'Operating Systems'; questions and other sentences -> None."""
    if not text or "?" in text:
        return None
    m = ADD_RE.match(text)
    return m.group("target").strip() if m else None


def sections_named(target: str) -> list[dict]:
    """Sections of the ONE course the words name: a course code (CS3009301 / CS3009) or a title
    ('operating systems'). Several different courses or none -> [] (the model handles it)."""
    up = target.strip().upper()
    if SECTION_RE.fullmatch(up):
        s = svc.get_section(up)
        return [s] if s else []
    if COURSE_RE.fullmatch(up):
        return svc.sections_of_course(up)
    low = target.strip().lower()
    rows = [r for r in svc.search_sections(target) if low in r["title"].lower()]   # title only, not instructors
    exact = [r for r in rows if r["title"].lower() == low]
    rows = exact or rows
    return rows if len({r["course_id"] for r in rows}) == 1 else []


# ---------------------------------------------------------------- department / general education filters
GEN_RE = re.compile(r"\b(general[- ]?education|gen[- ]?ed|ge)\b(?=\s*(courses?|classes?|area|\b))|通識",
                    re.IGNORECASE)
AREA_RE = re.compile(r"\b(?:area|dimension)\s*([A-Fa-f])\b|向度\s*([A-Fa-f])")
DEPT_NAMES = {
    "ET": ["electronic engineering", "electronic and computer engineering", "electronics", "電子系", "電子工程"],
    "CS": ["computer science", "csie", "資工", "資訊工程"],
    "ME": ["mechanical engineering", "mechanical", "機械系", "機械工程"],
    "MI": ["information management", "資管", "資訊管理"],
    "DT": ["design", "設計系"],
}
DEPT_WORD = r"(?:department|dept\.?|courses?|classes?|系)"
FILTER_WORDS = {"courses", "course", "classes", "class", "department", "dept", "general", "education", "gen", "ed",
                "ge", "area", "dimension", "all", "the", "of", "in", "from", "offered", "by", "any", "list", "show"}


def search_filters(text: str) -> dict:
    """Department / general education filters the user asked for in words:
    'general education courses about music' -> {"dept": "GEN"}; 'area C' -> {"dept": "GEN", "area": "C"};
    'Show CS courses', 'mechanical engineering department' -> {"dept": "CS"} / {"dept": "ME"}."""
    text = text or ""
    found: dict = {}
    m = AREA_RE.search(text)
    if m:
        found = {"dept": "GEN", "area": (m.group(1) or m.group(2)).upper()}
    elif GEN_RE.search(text):
        found = {"dept": "GEN"}
    if found:
        return found
    for code, names in DEPT_NAMES.items():
        if re.search(rf"\b{code}\s+{DEPT_WORD}", text) or re.search(rf"\b{DEPT_WORD}\s+of\s+{code}\b", text):
            return {"dept": code}
        for name in names:
            if re.search(r"[一-鿿]", name):
                if name in text:
                    return {"dept": code}
            elif re.search(rf"\b{re.escape(name)}\s+{DEPT_WORD}", text, re.IGNORECASE) or \
                    re.search(rf"\bdepartment\s+of\s+{re.escape(name)}\b", text, re.IGNORECASE):
                return {"dept": code}
    return {}


def strip_filter_words(keyword: str, filters: dict) -> str:
    """The model often passes the filter itself as the keyword ('general education', 'CS'): drop it."""
    if not filters:
        return keyword
    k = AREA_RE.sub(" ", GEN_RE.sub(" ", keyword or ""))
    for code, names in DEPT_NAMES.items():
        if filters.get("dept") == code:
            k = re.sub(rf"\b{code}\b", " ", k)
            for name in names:
                k = re.sub(re.escape(name), " ", k, flags=re.IGNORECASE)
    words = [w for w in re.findall(r"[^\s]+", k) if w.lower().strip(".,") not in FILTER_WORDS]
    return " ".join(words)


SCHEDULE_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+)?(?:show|list|display|view|see|check|what(?:'s| is| are))?\s*"
    r"(?:me\s+)?(?:my|current|the)?\s*(?:own\s+)?(?:schedule|timetable|courses|classes|enrollments?|sections)"
    r"(?:\s+(?:this|for this)\s+term)?(?:\s+please)?\s*[?.!]*\s*$"
    r"|^\s*what\s+(?:courses|classes)\s+am\s+i\s+(?:taking|enrolled\s+in)\s*[?.!]*\s*$",
    re.IGNORECASE)


def is_schedule_request(text: str) -> bool:
    """'Show my schedule', 'my courses', 'What courses am I taking?' -> True (answered without the model)."""
    return bool(text) and bool(SCHEDULE_RE.match(text)) and bool(re.search(r"\b(my|i|current)\b", text, re.I))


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


def check_add(section_id: str, messages: list, brief, can_take=None) -> dict | None:
    """None = allowed. Otherwise a result for the model / fixed reply.
    can_take(section) -> bool: the student may take it (sections they may not take are not offered)."""
    sec = section_id.strip().upper()
    if sec in _said(messages) or choice_from_reply(sec, messages) == sec or sec in plan_confirmed(messages):
        return None
    section = svc.get_section(sec)
    if section is None:
        return None                                   # the service reports SECTION_NOT_FOUND
    if not names_course(section, messages):
        return not_requested("add")
    siblings = svc.sections_of_course(section["course_id"])
    if can_take is not None:
        siblings = [r for r in siblings if can_take(r)]
    if not siblings or [r["section_id"] for r in siblings] == [sec]:
        return None                                   # "Add Discrete Mathematics": one section, named course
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
        return None                                   # "Drop Operating Systems" (the student has one section)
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
