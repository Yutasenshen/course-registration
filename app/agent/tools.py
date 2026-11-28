"""Tools the agent may call (spec section 7).

The logged-in Principal is captured in a closure: the model only ever sees
arguments like section_id, never student_id, so it cannot act for someone else.
Every tool calls registration_service — the same code the web form uses.
"""
from typing import Annotated

from langchain_core.messages import HumanMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from app import registration_service as svc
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


def _user_chose(section_id: str, messages: list) -> dict | None:
    """Guardrail: the model may only add a section the USER named, unless the course has one section.
    Returns None if allowed, otherwise a result telling the model to ask the user."""
    sec = section_id.strip().upper()
    recent_user_text = " ".join(
        m.content.upper() for m in messages[-12:]
        if isinstance(m, HumanMessage) and m.name is None and isinstance(m.content, str)
    )
    if sec in recent_user_text:
        return None
    section = svc.get_section(sec)
    if section is None:
        return None                     # let the service report SECTION_NOT_FOUND
    siblings = [r for r in svc.search_sections(section["course_id"]) if r["course_id"] == section["course_id"]]
    if len(siblings) <= 1:
        return None
    return {
        "ok": False, "code": "NEED_USER_CHOICE",
        "message": "Several sections exist and the user has not chosen one. "
                   "Show these options and ask the user to type the section ID. Do not add anything yet.",
        "options": [_brief(r) for r in siblings],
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


@tool
def get_section_schedule(section_id: str) -> dict:
    """Return the meeting times, credits and instructor of one section, e.g. 'DB101-A'."""
    s = svc.get_section(section_id)
    if s is None:
        return {"ok": False, "code": "SECTION_NOT_FOUND"}
    return _brief(s)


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

    @tool
    def add_course(section_id: str, state: Annotated[dict, InjectedState]) -> dict:
        """Register the current student in ONE section, e.g. 'DB101-A'.
        If you only know the course name, call search_courses first.
        Registration succeeded only if the result has "ok": true."""
        # `state` is filled in by LangGraph (the conversation); the model never sees or sets it.
        blocked = _user_chose(section_id, state.get("messages", []))
        if blocked:
            return blocked
        return svc.add_enrollment(principal, section_id)

    @tool
    def drop_course(section_id: str) -> dict:
        """Drop the current student's enrollment in ONE section, e.g. 'AI201-A'.
        The drop succeeded only if the result has "ok": true."""
        return svc.drop_enrollment(principal, section_id)

    return [search_courses, get_section_schedule, query_catalog, list_my_enrollments, add_course, drop_course]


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
    def set_grade(section_id: str, student_id: str, grade: str) -> dict:
        """Assign or update one student's grade in one of the instructor's own sections.
        grade must be one of A+, A, A-, B+, B, B-, C+, C, C-, D, F. student_id looks like 'S003'."""
        return svc.set_grade(principal, section_id, student_id, grade)

    return [search_courses, get_section_schedule, query_catalog, list_my_sections, list_roster, set_grade]


def make_tools(principal: Principal) -> list:
    return make_student_tools(principal) if principal.role == "student" else make_instructor_tools(principal)
