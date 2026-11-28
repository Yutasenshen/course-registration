"""Agent tools and Text-to-SQL guard. No Ollama needed: tools are called directly."""
import pytest
from langchain_core.messages import HumanMessage

from app.agent.text_to_sql import UnsafeQuery, run_catalog_query, validate_catalog_select
from app.agent.tools import make_instructor_tools, make_student_tools
from app.auth import Principal

AMY = Principal(user_id=1, role="student", name="Amy", student_id="S001")
LIN = Principal(user_id=3, role="instructor", name="Dr. Lin", instructor_id="T001")


def tool(tools, name):
    return next(t for t in tools if t.name == name)


def test_student_tools_use_the_logged_in_student():
    tools = make_student_tools(AMY)
    assert "student_id" not in tool(tools, "add_course").args      # the model cannot choose the student
    said = lambda text: {"messages": [HumanMessage(content=text)]}
    assert tool(tools, "add_course").invoke({"section_id": "DB101-A", "state": said("Add DB101-A")})["ok"] is True
    assert tool(tools, "add_course").invoke(
        {"section_id": "AI201-A", "state": said("add ai201-a")})["code"] == "SCHEDULE_CONFLICT"
    assert tool(tools, "list_my_enrollments").invoke({})["total_credits"] == 6


def test_search_tool():
    rows = tool(make_student_tools(AMY), "search_courses").invoke({"keyword": "database"})
    assert {r["section_id"] for r in rows} == {"DB101-A", "DB101-B"}


def test_instructor_tools():
    tools = make_instructor_tools(LIN)
    assert tool(tools, "set_grade").invoke({"section_id": "DB101-A", "student_id": "S003", "grade": "B+"})["ok"]
    assert tool(tools, "list_roster").invoke({"section_id": "AI201-A"})["code"] == "FORBIDDEN"


# ---------- Text-to-SQL guard ----------
@pytest.mark.parametrize("sql", [
    "DELETE FROM enrollments",
    "SELECT * FROM enrollments",
    "SELECT * FROM course_catalog; DROP TABLE students",
    "SELECT * FROM public.course_catalog",
    "SELECT * FROM course_catalog UNION SELECT * FROM users",
    "SELECT name FROM students WHERE student_id IN (SELECT student_id FROM course_catalog)",
    "UPDATE courses SET credits = 1",
])
def test_rejects_unsafe_sql(sql):
    with pytest.raises(UnsafeQuery):
        validate_catalog_select(sql)


def test_forces_limit():
    assert "LIMIT 20" in validate_catalog_select("SELECT title FROM course_catalog")
    assert "LIMIT 5" in validate_catalog_select("SELECT title FROM course_catalog LIMIT 5")
    assert "LIMIT 20" in validate_catalog_select("SELECT title FROM course_catalog LIMIT 999")


def test_runs_catalog_query():
    r = run_catalog_query("```sql\nSELECT DISTINCT course_id, credits FROM course_catalog WHERE credits = 2 ORDER BY course_id\n```")
    assert r["ok"] and [row["course_id"] for row in r["rows"]] == ["SE230", "ST150"]


def test_add_course_needs_the_users_choice():
    """DB101 has two sections: the model may not pick one the user never named."""
    add = tool(make_student_tools(AMY), "add_course")
    r = add.invoke({"section_id": "DB101-A", "state": {"messages": [HumanMessage(content="Add Database Systems")]}})
    assert r["code"] == "NEED_USER_CHOICE"
    assert {o["section_id"] for o in r["options"]} == {"DB101-A", "DB101-B"}
    # a course with only one section can be added from its name
    r = add.invoke({"section_id": "WEB110-A", "state": {"messages": [HumanMessage(content="Add Web Programming")]}})
    assert r["ok"] is True
    # the model never sees the injected state argument
    assert "state" not in add.args


def test_question_instead_of_sql_gets_an_example():
    """Seen with Llama 3.2 3B: query_catalog(sql="What is taught on Friday?")."""
    r = run_catalog_query("What is taught on Friday?")
    assert r["code"] == "REJECTED_SQL"
    assert "not a question" in r["message"] and "day_of_week = 5" in r["message"]


def test_sql_error_gets_an_example():
    r = run_catalog_query("SELECT section_id FROM course_catalog WHERE day_of_week = 'Friday'")
    assert r["code"] == "SQL_ERROR" and "5=Fri" in r["message"]


def test_example_sql_in_the_hint_is_valid():
    from app.agent.text_to_sql import EXAMPLE_SQL
    r = run_catalog_query(EXAMPLE_SQL)
    assert r["ok"] and {row["section_id"] for row in r["rows"]} == {"CN220-A", "SE230-A"}
