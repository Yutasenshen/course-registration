"""Agent tools and Text-to-SQL guard. No Ollama needed: tools are called directly.

Seed: Amy B11202012 (ET 4th year, even ID, 0 credits), Ben B11315027 (CS 3rd year, 16 credits).
CS3009301 / CS3009302 = Operating Systems (two sections, both M6,M7,T8); ET4209701 meets T8 too.
"""
import json

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent.text_to_sql import UnsafeQuery, run_catalog_query, validate_catalog_select
from app.agent.tools import make_instructor_tools, make_student_tools
from app.auth import Principal

AMY = Principal(user_id=1, role="student", name="Amy", student_id="B11202012")
BEN = Principal(user_id=2, role="student", name="Ben", student_id="B11315027")
LAI = Principal(user_id=3, role="instructor", name="Yu-Chi Lai", instructor_id="T0192")


def tool(tools, name):
    return next(t for t in tools if t.name == name)


def said(*texts):
    return {"messages": [HumanMessage(content=t) for t in texts]}


def test_student_tools_use_the_logged_in_student():
    tools = make_student_tools(AMY)
    assert "student_id" not in tool(tools, "add_course").args      # the model cannot choose the student
    assert tool(tools, "add_course").invoke({"section_id": "CS3009301", "state": said("Add CS3009301")})["ok"] is True
    r = tool(tools, "add_course").invoke({"section_id": "ET4209701", "state": said("add et4209701")})
    assert r["code"] == "SCHEDULE_CONFLICT" and r["conflict_slot"] == "T8"
    assert tool(tools, "list_my_enrollments").invoke({})["total_credits"] == 3


def test_search_tool():
    r = tool(make_student_tools(AMY), "search_courses").invoke({"keyword": "operating systems"})
    assert {s["section_id"] for s in r["sections"]} == {"CS3009301", "CS3009302"} and r["total"] == 2
    first = r["sections"][0]
    assert first["time"] == "M6,M7 (TR-313); T8 (TR-409-2)" and first["instructor"] == "Shin-Ming Cheng"


def test_search_by_instructor_and_limit():
    tools = make_student_tools(AMY)
    assert {s["section_id"] for s in tool(tools, "search_courses").invoke({"keyword": "Yu-Chi Lai"})["sections"]} \
        == {"CS3026701", "CS3901701"}
    r = tool(tools, "search_courses").invoke({"keyword": "design"})
    assert len(r["sections"]) == 10 and r["total"] > 10


def test_search_filters_from_the_users_words():
    from app.agent.guards import search_filters, strip_filter_words
    assert search_filters("Find general education courses about music") == {"dept": "GEN"}
    assert search_filters("通識課有哪些") == {"dept": "GEN"}
    assert search_filters("Show area c courses") == {"dept": "GEN", "area": "C"}
    assert search_filters("Show CS courses") == {"dept": "CS"}
    assert search_filters("courses of the mechanical engineering department") == {"dept": "ME"}
    assert search_filters("Find design courses") == {"dept": "DT"}
    assert search_filters("Find courses about operating systems") == {}
    assert search_filters("Add CS3009301") == {}
    assert strip_filter_words("general education music", {"dept": "GEN"}) == "music"
    assert strip_filter_words("CS courses", {"dept": "CS"}) == ""


def test_search_by_department_and_area():
    from app import registration_service as svc
    gen = svc.search_sections("", "GEN")
    assert len(gen) == 169 and all(r["level"] == "general" for r in gen)
    assert {r["ge_area"] for r in svc.search_sections("", "GEN", "c")} == {"C"}
    assert all(r["course_id"].startswith("ME") for r in svc.search_sections("", "ME"))
    assert [r["section_id"] for r in svc.search_sections("operating", "CS")] == ["CS3009301", "CS3009302"]
    assert svc.search_sections("operating", "ET") == []
    f = svc.catalog_filters()
    assert [d["code"] for d in f["departments"]] == ["CS", "DT", "ET", "MI", "ME"]
    assert f["general"]["sections"] == 169 and [a["area"] for a in f["areas"]] == list("ABCDEF")


def test_instructor_tools():
    tools = make_instructor_tools(LAI)
    ok = {"messages": [HumanMessage(content="Set B11315027 in CS3026701 to B+")]}
    assert tool(tools, "set_grade").invoke({"section_id": "CS3026701", "student_id": "B11315027", "grade": "B+",
                                            "state": ok})["ok"]
    assert tool(tools, "list_roster").invoke({"section_id": "CS3009301"})["code"] == "FORBIDDEN"
    assert [s["section_id"] for s in tool(tools, "list_my_sections").invoke({})] == ["CS3026701", "CS3901701"]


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
    r = run_catalog_query("```sql\nSELECT DISTINCT course_id, credits FROM course_catalog WHERE credits = 4 "
                          "ORDER BY course_id\n```")
    assert r["ok"] and [row["course_id"] for row in r["rows"]] == ["CS161A", "ET161A"]


def test_catalog_uses_ntust_periods():
    r = run_catalog_query("SELECT slot, start_time, end_time, room FROM course_catalog "
                          "WHERE section_id = 'CS3009301' ORDER BY day, period")
    assert [row["slot"] for row in r["rows"]] == ["M6", "M7", "T8"]
    assert r["rows"][0] == {"slot": "M6", "start_time": "13:20", "end_time": "14:10", "room": "TR-313"}


def test_question_instead_of_sql_gets_an_example():
    """Seen with Llama 3.2 3B: query_catalog(sql="What is taught on Friday?")."""
    r = run_catalog_query("What is taught on Friday?")
    assert r["code"] == "REJECTED_SQL"
    assert "not a question" in r["message"] and "day = 'F'" in r["message"]


def test_sql_error_gets_an_example():
    r = run_catalog_query("SELECT section_id FROM course_catalog WHERE day_of_week = 5")    # old column name
    assert r["code"] == "SQL_ERROR" and "F=Fri" in r["message"]


def test_double_quoted_text_is_read_as_text():
    """Seen with Llama 3.2 3B: WHERE day = "F" (in SQL that is a column named F)."""
    r = run_catalog_query('SELECT DISTINCT section_id, slot FROM course_catalog WHERE day = "F" AND department = "MI"')
    assert r["ok"] and r["rows"] and all(row["slot"].startswith("F") for row in r["rows"])
    assert "'title'" not in validate_catalog_select('SELECT "title" FROM course_catalog')   # columns stay columns


def test_add_request_target():
    from app.agent.guards import add_request_target
    assert add_request_target("Add Operating Systems") == "Operating Systems"
    assert add_request_target("please add the course operating systems.") == "operating systems"
    assert add_request_target("I want to enroll in Discrete Mathematics") == "Discrete Mathematics"
    assert add_request_target("Can you add CS3009301?") is None            # a question: the model decides
    assert add_request_target("What can I still take") is None
    assert add_request_target("Drop Operating Systems") is None


def test_sections_named():
    from app.agent.guards import sections_named
    assert [s["section_id"] for s in sections_named("operating systems")] == ["CS3009301", "CS3009302"]
    assert [s["section_id"] for s in sections_named("cs3009302")] == ["CS3009302"]
    assert [s["section_id"] for s in sections_named("ET161A")] == ["ET161A001", "ET161A002"]
    assert sections_named("Calculus (I)") == []                           # three different courses
    assert sections_named("Hsieh") == []                                  # instructors are not course names
    assert sections_named("XX9999301") == []


def test_is_schedule_request():
    from app.agent.guards import is_schedule_request
    for text in ("Show my schedule", "show my timetable please?", "my courses", "What are my classes?",
                 "What courses am I taking?", "list my enrollments"):
        assert is_schedule_request(text), text
    for text in ("Show the schedule of CS3009301", "Find courses about operating systems", "courses",
                 "What is taught on Friday?", "Drop my courses"):
        assert not is_schedule_request(text), text


def test_instructor_sentences():
    from app.agent.guards import grade_request, roster_request
    assert roster_request("Show the roster of CS3026701") == "CS3026701"
    assert roster_request("who is enrolled in cs3026701?") == "CS3026701"
    assert roster_request("List students in CS3026701 please") == "CS3026701"
    assert roster_request("Give B11315027 an A in CS3026701") is None
    assert roster_request("Show CS3026701") is None                      # no roster word: the model decides
    want = {"section_id": "CS3026701", "student_id": "B11315027", "grade": "A"}
    assert grade_request("Give B11315027 an A in CS3026701") == want
    assert grade_request("set b11315027 cs3026701 a") is None           # lower-case "a" is an article
    assert grade_request("Change B11315027's grade in CS3026701 to B+") == {**want, "grade": "B+"}
    assert grade_request("Give everyone an A") is None
    assert grade_request("Give B11315027 an A or B in CS3026701") is None   # two grades
    assert grade_request("What grade does B11315027 have in CS3026701?") is None


def test_example_sql_in_the_hint_is_valid():
    from app.agent.text_to_sql import EXAMPLE_SQL
    r = run_catalog_query(EXAMPLE_SQL)
    assert r["ok"] and len(r["rows"]) == 20 and all(row["slot"].startswith("F") for row in r["rows"])


# ---------------------------------------------------------------- write guards (app/agent/guards.py)
def test_add_course_needs_the_users_choice():
    """Operating Systems has two sections: the model may not pick one the user never named."""
    add = tool(make_student_tools(AMY), "add_course")
    r = add.invoke({"section_id": "CS3009301", "state": said("Add Operating Systems")})
    assert r["code"] == "NEED_USER_CHOICE"
    assert [o["section_id"] for o in r["options"]] == ["CS3009301", "CS3009302"]
    assert r["options"][1]["instructor"] == "Jen-Wei Hsieh"
    # a course with only one section can be added from its name
    r = add.invoke({"section_id": "ET4209701", "state": said("Add Semiconductor Devices")})
    assert r["ok"] is True
    # the model never sees the injected state argument
    assert "state" not in add.args


def test_choice_only_offers_sections_the_student_may_take():
    """Calculus (I) of ET: one section for odd IDs, one for even IDs. Amy's ID is even."""
    add = tool(make_student_tools(AMY), "add_course")
    r = add.invoke({"section_id": "ET161A002", "state": said("Add Calculus (I)")})
    assert r["ok"] is True and r["section_id"] == "ET161A002"         # the only one she may take: no question


def test_add_of_a_course_the_user_never_named_is_blocked():
    """Seen with Llama 3.2 3B: 'auto select course to 18 credits' -> add_course on a random section."""
    add = tool(make_student_tools(AMY), "add_course")
    for sec in ("ET4209701", "CS3009301"):                    # one section / several sections
        r = add.invoke({"section_id": sec, "state": said("auto select course to 18 credits")})
        assert r["code"] == "NOT_REQUESTED"
    assert tool(make_student_tools(AMY), "list_my_enrollments").invoke({})["total_credits"] == 0   # unchanged


def test_add_allowed_by_course_name_or_code():
    add = tool(make_student_tools(AMY), "add_course")
    assert add.invoke({"section_id": "ET4209701", "state": said("Add semiconductor devices")})["ok"] is True
    assert add.invoke({"section_id": "ET4301701", "state": said("I want ET4301")})["ok"] is True


def test_title_must_be_named_not_just_one_common_word():
    """Many titles share words such as 'design': one shared word does not name a course."""
    add = tool(make_student_tools(AMY), "add_course")
    assert add.invoke({"section_id": "ET4104701", "state": said("Add a design course")})["code"] == "NOT_REQUESTED"
    assert add.invoke({"section_id": "ET4104701",
                       "state": said("Add design of electronic circuits")})["ok"] is True


def test_drop_needs_the_users_words():
    tools = make_student_tools(BEN)
    drop = tool(tools, "drop_course")
    assert drop.invoke({"section_id": "CS3009301", "state": said("Drop everything")})["code"] == "NOT_REQUESTED"
    assert drop.invoke({"section_id": "CS3009301",
                        "state": said("auto select course to 18 credits")})["code"] == "NOT_REQUESTED"
    assert tool(tools, "list_my_enrollments").invoke({})["total_credits"] == 16             # still enrolled
    assert drop.invoke({"section_id": "CS3009301", "state": said("drop cs3009301")})["ok"] is True


def test_drop_by_course_title():
    drop = tool(make_student_tools(BEN), "drop_course")
    assert drop.invoke({"section_id": "CS3009301", "state": said("Drop Operating Systems")})["ok"]


def test_grade_needs_student_and_grade_from_the_instructor():
    grade = tool(make_instructor_tools(LAI), "set_grade")
    args = {"section_id": "CS3026701", "student_id": "B11315027", "grade": "A"}
    assert grade.invoke({**args, "state": said("Give everyone a good grade")})["code"] == "NOT_REQUESTED"
    assert grade.invoke({**args, "state": said("Set B11315027 in CS3026701 to B+")})["code"] == "NOT_REQUESTED"
    assert grade.invoke({**args, "state": said("Show the roster of CS3026701", "Give B11315027 an A")})["ok"]


def test_only_the_last_two_user_messages_count():
    add = tool(make_student_tools(AMY), "add_course")
    old = said("Find semiconductor devices", "thanks", "auto select course to 18 credits")
    assert add.invoke({"section_id": "ET4209701", "state": old})["code"] == "NOT_REQUESTED"


# ---------------------------------------------------------------- choosing a section by number or instructor
OPTS = [{"section_id": "CS3009301", "instructor": "Shin-Ming Cheng"},
        {"section_id": "CS3009302", "instructor": "Jen-Wei Hsieh"}]


def test_resolve_choice():
    from app.agent.guards import resolve_choice
    for text in ("2", "(2)", "number 2", "I'll take 2 please", "cs3009302", "2.", "Hsieh",
                 "the one with Prof. Jen-Wei Hsieh", "jen-wei"):
        assert resolve_choice(text, OPTS) == "CS3009302", text
    for text in ("not 2", "What time is 2?", "1 or 2", "the Monday one", "3", "both", "Wang"):
        assert resolve_choice(text, OPTS) is None, text


def test_same_instructor_in_two_options_is_ambiguous():
    from app.agent.guards import resolve_choice
    opts = [{"section_id": "ET4702301", "instructor": "Wang, Huan-Chun"},
            {"section_id": "ET4702302", "instructor": "Wang, Huan-Chun"}]
    assert resolve_choice("Wang", opts) is None and resolve_choice("2", opts) == "ET4702302"


def _choice_history(question, answer):
    return [HumanMessage(content="Add Operating Systems"),
            AIMessage(content="", tool_calls=[{"name": "add_course", "args": {"section_id": "CS3009301"}, "id": "c1"}]),
            ToolMessage(content=json.dumps(question), name="add_course", tool_call_id="c1"),
            AIMessage(content="This course has several sections..."),
            HumanMessage(content=answer)]


def test_model_passing_only_the_number_still_adds_the_right_section():
    add = tool(make_student_tools(AMY), "add_course")
    question = add.invoke({"section_id": "CS3009301", "state": said("Add Operating Systems")})
    assert question["code"] == "NEED_USER_CHOICE"
    r = add.invoke({"section_id": "2", "state": {"messages": _choice_history(question, "2")}})
    assert r["ok"] is True and r["section_id"] == "CS3009302"


def test_model_cannot_swap_the_chosen_section():
    add = tool(make_student_tools(AMY), "add_course")
    question = add.invoke({"section_id": "CS3009301", "state": said("Add Operating Systems")})
    r = add.invoke({"section_id": "CS3009301", "state": {"messages": _choice_history(question, "Hsieh")}})
    assert r["ok"] is False and r["code"] == "NEED_USER_CHOICE"   # user chose CS3009302: asked again, not added


# ---------------------------------------------------------------- suggest_courses
def test_suggest_courses_lists_only_what_fits():
    r = tool(make_student_tools(BEN), "suggest_courses").invoke({})
    assert r["current_credits"] == 16 and r["remaining_credits"] == 2
    assert {s["credits"] for s in r["sections"]} <= {1, 2} and r["total"] >= len(r["sections"])
    ids = {s["section_id"] for s in r["sections"]}
    assert "MIG004301" not in ids                            # CS students may not take it
    assert tool(make_student_tools(BEN), "list_my_enrollments").invoke({})["total_credits"] == 16   # read-only


def test_suggestions_put_the_own_department_and_year_first():
    from app import registration_service as svc
    rows = svc.suggest_sections(AMY)["sections"]
    assert rows[0]["section_id"].startswith("ET4")             # ET, 4th-year courses first
    assert not any(r["level"] == "graduate" and r["open_year"] is None for r in rows)
    assert not any(r["section_id"] == "ET161A001" for r in rows)   # odd IDs only


# ---------------------------------------------------------------- plan_courses (auto select to 18 credits)
def _overlaps(a, b):
    return bool({m["code"] for m in a["meetings"]} & {m["code"] for m in b["meetings"]})


def test_plan_fills_the_remaining_credits_without_conflicts():
    from app import registration_service as svc
    plan = svc.plan_sections(AMY)
    secs = plan["sections"]
    assert plan["total_after"] == 18 and plan["plan_credits"] == 18
    assert len({s["course_id"] for s in secs}) == len(secs)     # one section per course
    for i, a in enumerate(secs):
        assert not any(_overlaps(a, b) for b in secs[i + 1:])
    assert all(s["course_id"].startswith("ET4") for s in secs)  # her department and year
    assert svc.plan_sections(AMY)["sections"] == secs           # same plan every time
    assert svc.get_enrollments(AMY)["total_credits"] == 0       # read-only


def test_plan_with_two_credits_left():
    from app import registration_service as svc
    plan = svc.plan_sections(BEN)
    assert plan["remaining_credits"] == 2 and plan["total_after"] == 18
    assert [s["credits"] for s in plan["sections"]] == [2]


def test_master_students_get_graduate_courses_only():
    from app import registration_service as svc
    frank = Principal(user_id=4, role="student", name="Frank", student_id="M11402005")
    plan = svc.plan_sections(frank, ["ai"])
    assert plan["total_after"] == 18 and all(s["level"] == "graduate" for s in plan["sections"])
    assert plan["sections"][0]["matches"] == ["ai"]


def test_is_yes():
    from app.agent.guards import is_yes
    for text in ("yes", "Yes please", "ok", "OK, add them all", "go ahead", "sure", "yes, add all of them"):
        assert is_yes(text), text
    for text in ("no", "not yet", "yes but not CS3009301", "what is CS3009301?", "swap CS3009301", ""):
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
    assert normalize(["Operating System", "ML"]) == ["systems", "ai"]
    assert normalize("hardware, networking") == ["hardware", "networking"]
    assert normalize(["any", "ai"]) == ["ai"]
    assert normalize(["robotics"]) == ["control"]
    assert normalize(["astronomy"]) == ["astronomy"]                 # unknown words are kept


def test_every_course_has_a_topic():
    from app import registration_service as svc
    from tests.conftest import TEST_DB
    import psycopg
    with psycopg.connect(TEST_DB) as conn:
        n = conn.execute("SELECT count(*) FROM courses").fetchone()[0]
    assert len(svc.course_topics()) == n


def test_plan_prefers_interests_but_still_fills_the_credits():
    from app import registration_service as svc
    plain = svc.plan_sections(AMY)
    hw = svc.plan_sections(AMY, ["hardware"])
    assert plain["total_after"] == hw["total_after"] == 18
    assert all(s["matches"] == ["hardware"] for s in hw["sections"])
    assert sum(bool(s["matches"]) for s in hw["sections"]) > sum(
        "hardware" in svc.course_topics().get(s["course_id"], []) for s in plain["sections"])


def test_plan_starts_from_current_credits():
    """A student with 9 credits gets a 9-credit plan; her courses stay."""
    from app import registration_service as svc
    for sec in ("ET4209701", "ET4301701", "ET4104701"):              # Amy: 0 -> 9 credits
        assert svc.add_enrollment(AMY, sec)["ok"]
    plan = svc.plan_sections(AMY, ["hardware"])
    assert plan["current_credits"] == 9 and plan["plan_credits"] == 9 and plan["total_after"] == 18
    assert not {"ET4209701", "ET4301701", "ET4104701"} & {s["section_id"] for s in plan["sections"]}


def test_database_without_topics_table_still_plans():
    import psycopg
    from app import registration_service as svc
    from tests.conftest import TEST_DB
    with psycopg.connect(TEST_DB, autocommit=True) as conn:
        conn.execute("DROP TABLE course_topics")
    assert svc.course_topics() == {}
    assert svc.plan_sections(AMY, ["hardware"])["total_after"] == 18


# ---------------------------------------------------------------- get_section_schedule without a section
def test_schedule_without_section_gives_the_students_own_schedule():
    """Seen with Llama 3.2 3B: 'Show my schedule' -> get_section_schedule(section_id=[])."""
    sched = tool(make_student_tools(BEN), "get_section_schedule")
    for bad in ([], "", None, "list_my_enrollments"):
        r = sched.invoke({"section_id": bad})
        assert r["total_credits"] == 16 and len(r["sections"]) == 6
    assert sched.invoke({"section_id": ["CS3009301"]})["section_id"] == "CS3009301"
    assert sched.invoke({"section_id": "CS3009301"})["time"] == "M6,M7 (TR-313); T8 (TR-409-2)"


def test_instructor_schedule_without_section_asks_for_one():
    r = tool(make_instructor_tools(LAI), "get_section_schedule").invoke({"section_id": []})
    assert r["code"] == "NEED_SECTION_ID"


def test_drop_request_parsing():
    from app.agent.guards import drop_request
    assert drop_request("drop the course which on monday") == {"day": "M", "codes": set(), "words": ""}
    assert drop_request("Please drop my Mondays class.")["day"] == "M"
    assert drop_request("Drop CS3009301") == {"day": None, "codes": {"CS3009301"}, "words": ""}
    assert drop_request("withdraw from operating systems")["words"] == "operating systems"
    assert drop_request("Drop everything") is None                   # names nothing: the model / guard handles it
    assert drop_request("drop my monday and friday classes") is None  # two days
    assert drop_request("What can I drop?") is None


def test_drop_chosen_from_our_list_passes_the_guard():
    from app.agent.guards import DROP_CHOICE_NAME
    question = AIMessage(content="Your courses on Monday:\n(1) CS3004301 Introduction to Computer Networks - x - M1\n"
                                 "(2) CS3009301 Operating Systems - Shin-Ming Cheng - M6,M7\nWhich one?",
                         name=DROP_CHOICE_NAME)
    state = {"messages": [HumanMessage(content="drop the monday course"), question, HumanMessage(content="2")]}
    drop = tool(make_student_tools(BEN), "drop_course")
    assert drop.invoke({"section_id": "CS3004301", "state": state})["code"] == "NOT_REQUESTED"   # not the chosen one
    assert drop.invoke({"section_id": "CS3009301", "state": state})["ok"] is True


def test_plan_covers_every_interest():
    """Before: the 20 candidates were all ET hardware courses, so 'hardware + ai' gave no AI course."""
    from app import registration_service as svc
    plan = svc.plan_sections(AMY, ["hardware", "ai"])
    assert plan["total_after"] == 18 and not plan["missing_interests"]
    assert {m for s in plan["sections"] for m in s["matches"]} == {"hardware", "ai"}


def test_plan_can_leave_out_general_education():
    from app import registration_service as svc
    plan = svc.plan_sections(BEN, exclude_general=True)                 # Ben: 2 credits left
    assert all(s["level"] != "general" for s in plan["sections"])
    assert svc.plan_sections(BEN)["sections"][0]["level"] == "general"  # default: a 2-credit GE course


def test_department_topics():
    from app import registration_service as svc
    r = svc.department_topics(AMY)
    assert r["department"] == "ET" and r["topics"][0]["topic"] == "hardware"
    assert all(t["you_can_take"] <= t["sections"] for t in r["topics"])


def test_conversation_sentences():
    from app.agent import guards as g
    assert g.topic_search_target("no, find some courses which are related to ai") == "ai"
    assert g.topic_search_target("i want Artificial Intelligence") == "Artificial Intelligence"
    assert g.topic_search_target("I want to drop CS3009301") is None
    assert g.wants_new_topic("i want to change topic") and g.wants_new_topic("another topic")
    assert g.general_preference("don't suggest general courses to me") == "exclude"
    assert g.general_preference("include general courses again") == "include"
    assert g.wants_department_topics("tell me the topics which are included in my department")
