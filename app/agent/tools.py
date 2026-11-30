"""Tools the agent may call (spec section 7).

The logged-in Principal is captured in a closure: the model only ever sees
arguments like section_id, never student_id, so it cannot act for someone else.
Every tool calls registration_service — the same code the web form uses.
Write tools first check that the user actually asked for that change (app/agent/guards.py).
"""
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from app import registration_service as svc
from app.agent import guards
from app.agent.interests import ANY, normalize
from app.agent.text_to_sql import CATALOG_COLUMNS, EXAMPLE_SQL, run_catalog_query
from app.auth import Principal

DAYS = ["", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _brief(section: dict) -> dict:
    """Compact form that a 3B model reads easily."""
    return {
        "section_id": section["section_id"],
        "title": section["title"],
        "credits": section["credits"],
        "instructor": section["instructor"],
        "time": ", ".join(f"{DAYS[m['day']]} {m['start']}-{m['end']}" for m in section["meetings"]),
        "seats": f"{section['enrolled']}/{section['capacity']}",
    }


# ---------------------------------------------------------------- shared tools
@tool
def search_courses(keyword: str) -> list[dict] | dict:
    """Search this term's course sections by course name, course ID or instructor.
    Example keyword: 'database', 'DB101', 'Lin'. Returns section_id, title, credits, time."""
    rows = svc.search_sections(keyword)
    if not rows:
        return {"ok": False, "code": "NO_MATCH", "message": f"No course matches '{keyword}'."}
    return [_brief(r) for r in rows[:10]]


def _one_id(section_id) -> str:
    """The model sometimes sends [] or ["DB101-A"] instead of "DB101-A"."""
    if isinstance(section_id, (list, tuple)):
        section_id = section_id[0] if section_id else ""
    return str(section_id or "").strip()


def _schedule_of(section_id: str) -> dict:
    s = svc.get_section(section_id)
    if s is None:
        return {"ok": False, "code": "SECTION_NOT_FOUND"}
    return _brief(s)


@tool
def get_section_schedule(section_id: str | list[str] | None = None) -> dict:
    """Return the meeting times, credits and instructor of one section, e.g. 'DB101-A'."""
    sec = _one_id(section_id)
    if not sec:
        return {"ok": False, "code": "NEED_SECTION_ID",
                "message": "Give one section ID such as DB101-A, or call list_my_sections for your own sections."}
    return _schedule_of(sec)


@tool(description=(
    "Run ONE read-only PostgreSQL SELECT on the view course_catalog("
    + CATALOG_COLUMNS + "). One row per class meeting. Use it for catalog questions such as "
    "'Which courses have 3 credits?' or 'What is taught on Friday?'. No other tables exist for you. "
    "The sql argument must be SQL, never the user's question. Example for 'What is taught on Friday?': "
    + EXAMPLE_SQL + ". Always include section_id and title in the SELECT list."
))
def query_catalog(sql: str) -> dict:
    return run_catalog_query(sql)


# ---------------------------------------------------------------- per-role tools
def make_student_tools(principal: Principal) -> list:
    @tool
    def list_my_enrollments() -> dict:
        """List the current student's enrolled sections and total credits this term."""
        data = svc.get_enrollments(principal)
        return {"total_credits": data["total_credits"], "max_credits": data["max_credits"],
                "sections": [_brief(s) for s in data["sections"]]}

    @tool("get_section_schedule")
    def student_section_schedule(section_id: str | list[str] | None = None) -> dict:
        """Return the meeting times, credits and instructor of one section, e.g. 'DB101-A'."""
        sec = _one_id(section_id)
        if not sec:
            # Seen with Llama 3.2 3B: "Show my schedule" -> get_section_schedule(section_id=[]).
            return list_my_enrollments.invoke({})
        return _schedule_of(sec)

    @tool
    def suggest_courses() -> dict:
        """List sections the current student can still add: no time conflict, not full, not a course
        they already take, and within the 18-credit limit. Read-only: it adds nothing.
        Use it for requests like 'pick courses for me' or 'what else can I take?'."""
        r = svc.suggest_sections(principal)
        if not r.get("ok"):
            return r
        return {**{k: r[k] for k in ("current_credits", "max_credits", "remaining_credits")},
                "sections": [_brief(s) for s in r["sections"]]}

    @tool
    def plan_courses(interests: list[str] | None = None) -> dict:
        """Propose courses that fill the student's credits up to 18 (auto select). Adds nothing.
        interests: English topic words the student said, e.g. ["hardware"]; empty if not said."""
        if not interests:
            s = svc.suggest_sections(principal)
            if not s.get("ok"):
                return s
            if s["remaining_credits"] > 0 and s["sections"]:
                return {"ok": True, "need_interests": True, "current_credits": s["current_credits"],
                        "max_credits": s["max_credits"], "remaining_credits": s["remaining_credits"],
                        "topics": svc.all_topics()}
        wanted = [i for i in normalize(interests) if i != ANY]
        r = svc.plan_sections(principal, wanted)
        if not r.get("ok"):
            return r
        keys = ("current_credits", "max_credits", "remaining_credits", "plan_credits", "total_after",
                "interests", "unknown_interests", "smallest_credits")
        return {**{k: r[k] for k in keys},
                "sections": [{**_brief(x), "matches": x.get("matches", [])} for x in r["sections"]]}

    @tool
    def add_course(section_id: str, state: Annotated[dict, InjectedState]) -> dict:
        """Register the current student in ONE section the user asked for, e.g. 'DB101-A'.
        If you only know the course name, call search_courses first.
        Registration succeeded only if the result has "ok": true."""
        # `state` is filled in by LangGraph (the conversation); the model never sees or sets it.
        messages = state.get("messages", [])
        section_id = guards.choice_from_letter(section_id, messages) or section_id   # "B" -> "DB101-B"
        blocked = guards.check_add(section_id, messages, _brief)
        if blocked:
            return {**blocked, "section_id": section_id.strip().upper()}
        r = svc.add_enrollment(principal, section_id)
        return r if "section_id" in r else {**r, "section_id": section_id.strip().upper()}

    @tool
    def drop_course(section_id: str, state: Annotated[dict, InjectedState]) -> dict:
        """Drop the current student's enrollment in ONE section the user asked to drop, e.g. 'AI201-A'.
        The drop succeeded only if the result has "ok": true."""
        blocked = guards.check_drop(section_id, state.get("messages", []))
        if blocked:
            return blocked
        return svc.drop_enrollment(principal, section_id)

    return [search_courses, student_section_schedule, query_catalog, list_my_enrollments, suggest_courses,
            plan_courses, add_course, drop_course]


def make_instructor_tools(principal: Principal) -> list:
    @tool
    def list_my_sections() -> list[dict]:
        """List the sections taught by the current instructor this term."""
        return [_brief(s) for s in svc.instructor_sections(principal)]

    @tool
    def list_roster(section_id: str) -> dict:
        """List the students enrolled in one of the instructor's own sections, with grades."""
        r = svc.get_roster(principal, section_id)
        if not r.get("ok"):
            return r
        return {"section_id": r["section_id"], "title": r["title"],
                "students": [{"student_id": s["student_id"], "name": s["name"], "grade": s["grade"]}
                             for s in r["students"]]}

    @tool
    def set_grade(section_id: str, student_id: str, grade: str, state: Annotated[dict, InjectedState]) -> dict:
        """Assign or update one student's grade in one of the instructor's own sections, exactly as the
        instructor said. grade must be one of A+, A, A-, B+, B, B-, C+, C, C-, D, F. student_id looks like 'S003'."""
        blocked = guards.check_grade(section_id, student_id, grade, state.get("messages", []))
        if blocked:
            return blocked
        return svc.set_grade(principal, section_id, student_id, grade)

    return [search_courses, get_section_schedule, query_catalog, list_my_sections, list_roster, set_grade]


def make_tools(principal: Principal) -> list:
    return make_student_tools(principal) if principal.role == "student" else make_instructor_tools(principal)
