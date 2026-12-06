"""Guardrails for the write tools: the model may only change what the USER asked for.

Seen with Llama 3.2 3B: for "auto select course to 18 credits" (a feature the system does not
have) it called add_course and drop_course on sections the user never mentioned. The tools now
check the user's own recent words before writing:

  add_course   the user named the section, its course ID or its title
               (several sections: after the "which one?" question also its number, e.g. "2",
               or its instructor's name)
  drop_course  the user named the section, its course ID or its title, or chose it from the
               numbered list we showed for "drop the course on Monday" (number, code or "yes")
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


# ---------------------------------------------------------------- instructor: roster / grade without the model
# Seen with Llama 3.2 3B (instructor bench): set_grade(grade="A+") for "an A", and the tool call printed as
# text ({"name":"set_grade","parameters{...}}) so nothing ran. A sentence that already holds every value is
# turned into the tool call here; set_grade / list_roster still run all their checks.
STUDENT_ID_RE = re.compile(r"\b[BM][0-9]{8}\b", re.IGNORECASE)
ROSTER_RE = re.compile(r"\b(roster|students|enrolled|registered|taking|who\s+is\s+in|class\s+list)\b", re.IGNORECASE)
GRADE_WORD_RE = re.compile(r"\b(grade|give|set|change|update|assign|mark|put)\b", re.IGNORECASE)


def roster_request(text: str) -> str | None:
    """'Show the roster of CS3026701', 'Who is enrolled in CS3026701?', 'list students in cs3026701'
    -> 'CS3026701'. One section code, no student ID, no grade word."""
    if not text or STUDENT_ID_RE.search(text) or GRADE_WORD_RE.search(text) or not ROSTER_RE.search(text):
        return None
    codes = {c.upper() for c in re.findall(r"\b[A-Za-z]{2}[0-9Gg][0-9]{2}[0-9A-Za-z][0357][0-9]{2}\b", text)}
    return codes.pop() if len(codes) == 1 else None


def grade_request(text: str) -> dict | None:
    """'Give B11315027 an A in CS3026701', "Change B11315027's grade in CS3026701 to B+",
    'set b11315027 cs3026701 A-' -> {"section_id", "student_id", "grade"}: exactly one of each, else None."""
    if not text or "?" in text or not GRADE_WORD_RE.search(text):
        return None
    students = {m.upper() for m in STUDENT_ID_RE.findall(text)}
    codes = {c.upper() for c in re.findall(r"\b[A-Za-z]{2}[0-9Gg][0-9]{2}[0-9A-Za-z][0357][0-9]{2}\b", text)}
    grades = {g.upper() for g in GRADE_RE.findall(text) if g != "a"}           # "a" = article
    if len(students) == 1 and len(codes) == 1 and len(grades) == 1:
        return {"section_id": codes.pop(), "student_id": students.pop(), "grade": grades.pop()}
    return None


# ---------------------------------------------------------------- "drop the course on Monday" without the model
# Seen with Llama 3.2 3B: for "drop the course which on monday" it printed a query_catalog call as text
# (all Monday courses of the school). A drop request is now matched against the student's OWN schedule:
# by course code or title -> drop that one; by weekday -> always list that day's courses and ask which one.
DROP_RE = re.compile(
    r"^\s*(?:please\s+|can you\s+|could you\s+|i want to\s+|i'd like to\s+|i would like to\s+|help me\s+)?"
    r"(?:drop|withdraw(?:\s+from)?|remove|quit|unenroll(?:\s+from)?)\s+(?P<target>.+?)\s*(?:please)?[.!?]*\s*$",
    re.IGNORECASE)
DAYS = {"monday": "M", "mon": "M", "tuesday": "T", "tue": "T", "tues": "T", "wednesday": "W", "wed": "W",
        "thursday": "R", "thu": "R", "thur": "R", "thurs": "R", "friday": "F", "fri": "F",
        "saturday": "S", "sat": "S", "sunday": "U", "sun": "U"}
DAY_NAMES = {"M": "Monday", "T": "Tuesday", "W": "Wednesday", "R": "Thursday", "F": "Friday",
             "S": "Saturday", "U": "Sunday"}
DROP_FILLER = {"the", "my", "a", "an", "course", "courses", "class", "classes", "lecture", "section", "one",
               "which", "that", "is", "are", "on", "in", "at", "i", "have", "take", "taking", "from", "of",
               "every", "day", "it", "this", "me", "for", "please", "subject", "s"}
NO_WORDS = {"no", "nope", "cancel", "keep", "never", "mind", "don't", "dont", "not", "stop", "nothing", "none"}
CODE_ANY_RE = re.compile(r"\b[A-Za-z]{2}[0-9Gg][0-9]{2}[0-9A-Za-z](?:[0357][0-9]{2})?\b")


def _day_of(word: str) -> str | None:
    """'monday' / 'mon' / 'mondays' -> 'M'."""
    return DAYS.get(word) or (DAYS.get(word[:-1]) if word.endswith("s") else None)


def drop_request(text: str) -> dict | None:
    """'drop the course which on monday' -> {"day": "M", "codes": set(), "words": ""};
    'Drop CS3009301' -> {"day": None, "codes": {"CS3009301"}, "words": ""};
    'drop operating systems' -> {"day": None, "codes": set(), "words": "operating systems"}.
    Not a drop sentence, two weekdays, "drop everything" (nothing named) -> None (the model handles it)."""
    m = DROP_RE.match(text or "")
    if not m:
        return None
    target = m.group("target")
    codes = {c.upper() for c in CODE_ANY_RE.findall(target)}
    days, rest = set(), []
    for w in re.findall(r"[a-z0-9']+", CODE_ANY_RE.sub(" ", target).lower()):
        d = _day_of(w)
        if d:
            days.add(d)
        elif w not in DROP_FILLER:
            rest.append(w)
    if len(days) > 1 or (not days and not codes and not rest) or set(rest) & {"everything", "all"}:
        return None
    return {"day": days.pop() if days else None, "codes": codes, "words": " ".join(rest)}


def _title_fits(title: str, words: str) -> bool:
    """'operating systems' fits 'Operating Systems'; 'computer graphics' fits 'Introduction to Computer Graphics'."""
    if not words:
        return False
    if words in title.lower():
        return True
    title_words = {w for w in _words(title) if len(w) >= 4}
    distinctive = (title_words - GENERIC_TITLE_WORDS) or title_words
    return bool(distinctive) and len(distinctive & _words(words)) / len(distinctive) >= 0.6


def drop_matches(req: dict, sections: list[dict]) -> list[dict]:
    """The student's own sections that the drop request points at (sections: registration_service rows)."""
    rows = sections
    if req["day"]:
        rows = [s for s in rows if any(mt["code"][:1] == req["day"] for mt in s.get("meetings") or [])]
    if req["codes"]:
        return [s for s in rows if s["section_id"] in req["codes"] or s["course_id"] in req["codes"]]
    if req["words"]:
        named = [s for s in rows if _title_fits(s["title"], req["words"])]
        if named or not req["day"]:
            return named                      # "drop my monday morning class": 'morning' names nothing -> by day
    return rows if req["day"] else []


DROP_CHOICE_NAME = "drop_choice"
_OPTION_LINE = re.compile(r"^\((\d+)\)\s+([A-Z]{2}[0-9G][0-9]{2}[0-9A-Z][0357][0-9]{2})\b", re.MULTILINE)


def pending_drop_choice(messages: list) -> list[dict] | None:
    """Sections of our "which one do you want to drop?" list, if the previous turn ended with it.
    The list is read back from our own message (name=drop_choice), then looked up again in the database."""
    starts = [i for i, m in enumerate(messages) if _is_user(m)]
    if len(starts) < 2:
        return None
    for m in reversed(messages[starts[-2]:starts[-1]]):
        if getattr(m, "name", None) == DROP_CHOICE_NAME and isinstance(m.content, str):
            ids = [sec for _, sec in sorted(_OPTION_LINE.findall(m.content), key=lambda x: int(x[0]))]
            rows = [svc.get_section(sec) for sec in ids]
            return [r for r in rows if r] or None
    return None


def is_no(text: str) -> bool:
    """'no', 'cancel', 'keep it', 'never mind' -> True."""
    words = set(re.findall(r"[a-z']+", (text or "").lower()))
    return bool(words & NO_WORDS) and not words & {"yes", "drop"}


def drop_choice(messages: list) -> str | None:
    """The user's answer to our drop list -> the chosen section ID: '1', '(2)', 'CS3009301', the instructor's
    name, or 'yes' when the list had one course. Anything else -> None."""
    options = pending_drop_choice(messages)
    texts = recent_user_texts(messages, 1)
    if not options or not texts:
        return None
    text = re.sub(r"\b(drop|withdraw|remove)\b", " ", texts[0], flags=re.IGNORECASE)   # "drop 2", "drop it"
    if is_no(text):
        return None
    bare = set(re.findall(r"[a-z0-9']+", text.lower())) - {"it", "please", "the", "one", "this", "that", "course"}
    if len(options) == 1 and (is_yes(text) or (not bare and "?" not in text)):     # "yes", "drop it"
        return options[0]["section_id"]
    return resolve_choice(text, options)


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
    if sec in _said(messages) or drop_choice(messages) == sec:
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
