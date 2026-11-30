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
    said = {"messages": [HumanMessage(content="Set S003 in DB101-A to B+")]}
    assert tool(tools, "set_grade").invoke({"section_id": "DB101-A", "student_id": "S003", "grade": "B+",
                                            "state": said})["ok"]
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



# ---------------------------------------------------------------- write guards (app/agent/guards.py)
def said(*texts):
    return {"messages": [HumanMessage(content=t) for t in texts]}


def test_add_of_a_course_the_user_never_named_is_blocked():
    """Seen with Llama 3.2 3B: 'auto select course to 18 credits' -> add_course on a random section."""
    add = tool(make_student_tools(AMY), "add_course")
    for sec in ("WEB110-A", "DB101-A"):                      # one section / several sections
        r = add.invoke({"section_id": sec, "state": said("auto select course to 18 credits")})
        assert r["code"] == "NOT_REQUESTED"
    assert tool(make_student_tools(AMY), "list_my_enrollments").invoke({})["total_credits"] == 3   # unchanged


def test_add_allowed_by_course_name_or_id():
    add = tool(make_student_tools(AMY), "add_course")
    assert add.invoke({"section_id": "WEB110-A", "state": said("Add web programming")})["ok"] is True
    assert add.invoke({"section_id": "ST150-A", "state": said("I want ST150")})["ok"] is True


def test_drop_needs_the_users_words():
    tools = make_student_tools(AMY)
    drop = tool(tools, "drop_course")
    assert drop.invoke({"section_id": "NLP301-A", "state": said("Drop everything")})["code"] == "NOT_REQUESTED"
    assert drop.invoke({"section_id": "NLP301-A",
                        "state": said("auto select course to 18 credits")})["code"] == "NOT_REQUESTED"
    assert tool(tools, "list_my_enrollments").invoke({})["total_credits"] == 3             # still enrolled
    assert drop.invoke({"section_id": "NLP301-A", "state": said("drop nlp301-a")})["ok"] is True


def test_drop_by_course_title():
    drop = tool(make_student_tools(AMY), "drop_course")
    assert drop.invoke({"section_id": "NLP301-A", "state": said("Drop Natural Language Processing")})["ok"]


def test_grade_needs_student_and_grade_from_the_instructor():
    grade = tool(make_instructor_tools(LIN), "set_grade")
    args = {"section_id": "DB101-A", "student_id": "S003", "grade": "A"}
    assert grade.invoke({**args, "state": said("Give everyone a good grade")})["code"] == "NOT_REQUESTED"
    assert grade.invoke({**args, "state": said("Set S003 in DB101-A to B+")})["code"] == "NOT_REQUESTED"  # not A
    assert grade.invoke({**args, "state": said("Show the roster of DB101-A", "Give S003 an A")})["ok"]


def test_only_the_last_two_user_messages_count():
    add = tool(make_student_tools(AMY), "add_course")
    old = said("Find web programming", "thanks", "auto select course to 18 credits")
    assert add.invoke({"section_id": "WEB110-A", "state": old})["code"] == "NOT_REQUESTED"


# ---------------------------------------------------------------- choosing a section by its letter
def test_resolve_choice():
    from app.agent.guards import resolve_choice
    opts = [{"section_id": "DB101-A"}, {"section_id": "DB101-B"}]
    for text in ("B", "b", "section B", "I'll take B please", "db101-b", "B."):
        assert resolve_choice(text, opts) == "DB101-B", text
    for text in ("not B", "What time is B?", "A or B", "the Monday one", "C", "both"):
        assert resolve_choice(text, opts) is None, text


def test_model_passing_only_the_letter_still_adds_the_right_section():
    from langchain_core.messages import AIMessage, ToolMessage
    add = tool(make_student_tools(AMY), "add_course")
    question = add.invoke({"section_id": "DB101-A", "state": said("Add Database Systems")})
    assert question["code"] == "NEED_USER_CHOICE"
    import json
    history = [HumanMessage(content="Add Database Systems"),
               AIMessage(content="", tool_calls=[{"name": "add_course", "args": {"section_id": "DB101-A"}, "id": "c1"}]),
               ToolMessage(content=json.dumps(question), name="add_course", tool_call_id="c1"),
               AIMessage(content="This course has several sections..."),
               HumanMessage(content="b")]
    r = add.invoke({"section_id": "B", "state": {"messages": history}})
    assert r["ok"] is True and r["section_id"] == "DB101-B"


# ---------------------------------------------------------------- suggest_courses
def test_suggest_courses_lists_only_what_fits():
    r = tool(make_student_tools(AMY), "suggest_courses").invoke({})
    ids = {s["section_id"] for s in r["sections"]}
    assert r["current_credits"] == 3 and r["remaining_credits"] == 15
    assert "NLP301-A" not in ids                     # already taken (and full)
    assert "ST150-A" in ids and "DB101-A" in ids     # Wed 16-18 does not touch NLP301-A Wed 09-12
    assert tool(make_student_tools(AMY), "list_my_enrollments").invoke({})["total_credits"] == 3   # read-only


def test_suggest_courses_respects_the_credit_limit():
    ben = Principal(user_id=2, role="student", name="Ben", student_id="S002")    # 16 credits in the seed
    r = tool(make_student_tools(ben), "suggest_courses").invoke({})
    assert r["remaining_credits"] == 2
    assert {s["credits"] for s in r["sections"]} <= {2}


# ---------------------------------------------------------------- plan_courses (auto select to 18 credits)
def _overlaps(a, b):
    return any(x["day"] == y["day"] and x["start"] < y["end"] and y["start"] < x["end"]
               for x in a["meetings"] for y in b["meetings"])


def test_plan_fills_the_remaining_credits_without_conflicts():
    from app import registration_service as svc
    plan = svc.plan_sections(AMY)                               # Amy: NLP301-A, 3 credits
    secs = plan["sections"]
    assert plan["total_after"] == 18 and plan["plan_credits"] == 15
    assert len({s["course_id"] for s in secs}) == len(secs)     # one section per course
    mine = svc.get_enrollments(AMY)["sections"]
    for i, a in enumerate(secs):
        assert not any(_overlaps(a, m) for m in mine)
        assert not any(_overlaps(a, b) for b in secs[i + 1:])
    assert svc.plan_sections(AMY)["sections"] == secs           # same plan every time
    assert svc.get_enrollments(AMY)["total_credits"] == 3       # read-only


def test_plan_with_two_credits_left():
    from app import registration_service as svc
    ben = Principal(user_id=2, role="student", name="Ben", student_id="S002")
    plan = svc.plan_sections(ben)
    assert plan["remaining_credits"] == 2 and plan["total_after"] <= 18
    assert [s["credits"] for s in plan["sections"]] in ([2], [])


def test_is_yes():
    from app.agent.guards import is_yes
    for text in ("yes", "Yes please", "ok", "OK, add them all", "go ahead", "sure", "yes, add all of them"):
        assert is_yes(text), text
    for text in ("no", "not yet", "yes but not AI201-A", "what is AI201-A?", "swap AI201-A", ""):
        assert not is_yes(text), text



# ---------------------------------------------------------------- interests (app/agent/interests.py) and topics
def test_extract_interests():
    from app.agent.interests import extract_interests
    assert extract_interests("I want to strengthen my hardware skills") == ["hardware"]
    assert extract_interests("我想加強硬體實力") == ["hardware"]
    assert extract_interests("AI and math please") == ["ai", "math"]
    assert extract_interests("anything is fine") == ["any"]
    assert extract_interests("hmm") == []
    assert extract_interests("I said hi") == []                    # "ai" only as a whole word


def test_normalize_model_words():
    from app.agent.interests import normalize
    assert normalize(["Operating System", "ML"]) == ["systems", "machine-learning"]
    assert normalize("hardware, networking") == ["hardware", "networking"]
    assert normalize(["any", "ai"]) == ["ai"]
    assert normalize(["robotics"]) == ["robotics"]


def test_plan_prefers_interests_but_still_fills_the_credits():
    from app import registration_service as svc
    plain = svc.plan_sections(AMY)
    hw = svc.plan_sections(AMY, ["hardware"])
    assert plain["total_after"] == hw["total_after"] == 18
    ids = {s["section_id"] for s in hw["sections"]}
    assert {"CS210-A", "CN220-A"} <= ids
    assert all(("hardware" in s["matches"]) == (s["section_id"] in ("CS210-A", "CN220-A")) for s in hw["sections"])


def test_plan_starts_from_current_credits():
    """Item 1: a student with 9 credits gets a 9-credit plan; her courses stay."""
    from app import registration_service as svc
    for sec in ("CS102-A", "MA101-A"):                              # Amy: 3 -> 9 credits
        assert svc.add_enrollment(AMY, sec)["ok"]
    plan = svc.plan_sections(AMY, ["hardware"])
    assert plan["current_credits"] == 9 and plan["plan_credits"] == 9 and plan["total_after"] == 18
    assert not {"CS102-A", "MA101-A", "NLP301-A"} & {s["section_id"] for s in plan["sections"]}


def test_old_database_without_topics_table_still_plans():
    import psycopg
    from app import registration_service as svc
    from tests.conftest import TEST_DB
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP TABLE course_topics")
    assert svc.course_topics() == {}
    assert svc.plan_sections(AMY, ["hardware"])["total_after"] == 18


def test_migration_script_adds_topics_and_keeps_data():
    import psycopg
    from pathlib import Path
    from app import registration_service as svc
    from tests.conftest import TEST_DB
    sql = (Path(__file__).resolve().parent.parent / "db" / "add_course_topics.sql").read_text(encoding="utf-8")
    assert svc.add_enrollment(AMY, "WEB110-A")["ok"]
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP TABLE course_topics")
        conn.execute(sql)
        conn.execute(sql)                                           # running it twice is fine
    assert svc.course_topics()["CS210"] == ["concurrency", "hardware", "low-level", "systems"]
    assert svc.get_enrollments(AMY)["total_credits"] == 6           # data kept


# ---------------------------------------------------------------- get_section_schedule without a section
def test_schedule_without_section_gives_the_students_own_schedule():
    """Seen with Llama 3.2 3B: 'Show my schedule' -> get_section_schedule(section_id=[])."""
    sched = tool(make_student_tools(AMY), "get_section_schedule")
    for bad in ([], "", None):
        r = sched.invoke({"section_id": bad})
        assert r["total_credits"] == 3 and [s["section_id"] for s in r["sections"]] == ["NLP301-A"]
    assert sched.invoke({"section_id": ["DB101-A"]})["section_id"] == "DB101-A"
    assert sched.invoke({"section_id": "DB101-A"})["time"] == "Mon 09:00-12:00"


def test_instructor_schedule_without_section_asks_for_one():
    r = tool(make_instructor_tools(LIN), "get_section_schedule").invoke({"section_id": []})
    assert r["code"] == "NEED_SECTION_ID"
