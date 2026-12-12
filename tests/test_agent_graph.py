"""The agent graph with a scripted fake model (no Ollama): routing and the ID check.

Seed: Amy B11202012 (ET 4th year, even ID, 0 credits), Ben B11315027 (CS 3rd year, 16 credits).
CS3009301 / CS3009302 = Operating Systems (M6,M7,T8), ET4209701 Semiconductor Devices (T8,W3,W4).
"""
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from app import registration_service as svc
from app.agent import graph
from app.auth import Principal

AMY_ID, BEN_ID = "B11202012", "B11315027"


class ScriptedModel(GenericFakeChatModel):
    """Returns the given AIMessages in order; bind_tools is a no-op."""
    def bind_tools(self, tools, **kwargs):
        return self


def student(user_id, student_id=AMY_ID):
    return Principal(user_id=user_id, role="student", name="Amy", student_id=student_id)


def run(user_text, replies, user_id, student_id=AMY_ID):
    agent = graph.build_agent(student(user_id, student_id), llm=ScriptedModel(messages=iter(replies)))
    out = agent.invoke({"messages": [HumanMessage(content=user_text)]},
                       config={"configurable": {"thread_id": f"t-{user_id}"}, "recursion_limit": 16})
    return out["messages"]


def call(name, args, call_id="c1"):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": call_id}])


def add_call(section_id):
    return call("add_course", {"section_id": section_id})


def credits(user_id, student_id=AMY_ID):
    return svc.get_enrollments(student(user_id, student_id))["total_credits"]


# ---------------------------------------------------------------- the ID check (verify)
def test_invented_ids_are_sent_back_once():
    msgs = run("Which courses have 4 credits?", [
        AIMessage(content="CS161A009 Calculus and ET999A001 Physics."),        # invented
        AIMessage(content="CS161A001 Calculus (I) and ET161A001 Calculus (I)."),  # corrected
    ], user_id=901)
    assert msgs[-1].content.startswith("CS161A001")
    checks = [m for m in msgs if isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME]
    assert len(checks) == 1 and "CS161A009" in checks[0].content and "ET999A001" in checks[0].content


def test_second_failure_gives_fixed_no_change_reply():
    msgs = run("hi", [AIMessage(content="Try XX9999301"), AIMessage(content="Try XX9999302")], user_id=902)
    assert msgs[-1].content == graph.NO_CHANGE_REPLY  # never shows a wrong answer, no endless loop


def test_claimed_add_without_tool_call_is_sent_back():
    """The bug seen with Llama 3.2 3B: 'You have added ...' with no add_course call."""
    msgs = run("Please put Semiconductor Devices on my schedule", [
        AIMessage(content="You have added Semiconductor Devices (ET4209701) to your course schedule."),
        add_call("ET4209701"),                                 # after the check, the model calls the tool
    ], user_id=906)
    assert msgs[-1].content.startswith("Registration confirmed: ET4209701 Semiconductor Devices")
    assert any(isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME and "NOTHING changed" in m.content
               for m in msgs)


def test_repeated_false_claim_is_replaced():
    lie = "Semiconductor Devices has been added to your schedule."
    msgs = run("Please put Semiconductor Devices on my schedule", [AIMessage(content=lie), AIMessage(content=lie)],
               user_id=907)
    assert msgs[-1].content == graph.NO_CHANGE_REPLY


def test_claim_detection():
    assert graph.CLAIM_RE.search("You have added Operating Systems (CS3009301)")
    assert graph.CLAIM_RE.search("CS3009301 has been dropped.")
    assert graph.CLAIM_RE.search("I added CS3009301 to your schedule")
    assert not graph.CLAIM_RE.search("Which section would you like to add?")
    assert not graph.CLAIM_RE.search("You are enrolled in CS3009301 and CS3026701.")


def test_unknown_ids():
    assert graph.unknown_ids("Take CS3009301 or CS3009305 (course CS3009), room TR-313") == ["CS3009305"]
    assert graph.unknown_ids("Calculus is ET161A, not ET161B") == ["ET161B"]


# ---------------------------------------------------------------- write replies come from the database
def test_guessed_section_is_blocked_and_user_is_asked():
    msgs = run("Add Operating Systems", [add_call("CS3009301")], user_id=903)   # model guesses a section
    assert "NEED_USER_CHOICE" in msgs[-2].content                                # guardrail blocked it
    assert msgs[-1].content == (
        "This course has several sections you can take:\n"
        "(1) CS3009301 Operating Systems - Shin-Ming Cheng - M6,M7 (TR-313); T8 (TR-409-2) (seats 1/55)\n"
        "(2) CS3009302 Operating Systems - Jen-Wei Hsieh - M6,M7,T8 (TR-409-1) (seats 0/53)\n"
        "Which one would you like? Type just the number (1 or 2), the instructor's name, "
        "or the course code, e.g. CS3009301.")


def test_add_by_course_name_needs_no_model():
    """Seen with Llama 3.2 3B on the real catalog: 'Add Operating Systems' -> search_courses (a list, no question)
    or add_course(section_id="search_courses"). Now the numbered question comes without any model reply."""
    msgs = run("Add Operating Systems", [], user_id=918)                    # no scripted model reply
    assert msgs[-1].content.startswith("This course has several sections you can take:\n(1) CS3009301")
    assert run("2", [], user_id=918)[-1].content.startswith("Registration confirmed: CS3009302 Operating Systems")
    msgs = run("add semiconductor devices please", [], user_id=918)        # one section: straight to add_course
    assert msgs[-1].content == ("Registration rejected: it overlaps with CS3009302 Operating Systems "
                                "(both meet in T8).")


def test_add_by_code_needs_no_model():
    assert run("Add ET161A002", [], user_id=919)[-1].content.startswith("Registration confirmed: ET161A002")
    assert run("Add CS3009", [], user_id=919)[-1].content.startswith("This course has several sections")


def test_add_of_an_ambiguous_name_goes_to_the_model():
    """'Calculus (I)' is the title of three different courses (CS, ET, MI): the model searches first."""
    msgs = run("Add Calculus (I)", [call("search_courses", {"keyword": "Calculus (I)"}, "s1")], user_id=926)
    assert msgs[-1].content.startswith("Here is what I found:") and "ET161A002" in msgs[-1].content


def test_add_reply_comes_from_the_database_result():
    msgs = run("Add CS3009301", [add_call("CS3009301")], user_id=904)      # only ONE model reply needed
    assert msgs[-1].content.startswith("Registration confirmed: CS3009301 Operating Systems. You now have 3 credits")
    msgs = run("Add ET4209701", [add_call("ET4209701")], user_id=904)
    assert msgs[-1].content == ("Registration rejected: it overlaps with CS3009301 Operating Systems "
                                "(both meet in T8).")


def test_rejection_reasons_for_student_id_rules():
    msgs = run("Add ET161A001", [add_call("ET161A001")], user_id=905)
    assert msgs[-1].content == ("Registration rejected: this section is only for students whose student ID "
                                "ends in an odd number.")
    msgs = run("Add CS5017701", [add_call("CS5017701")], user_id=905)
    assert msgs[-1].content == ("Registration rejected: this is a graduate course; during add/drop it is open only "
                                "to fourth-year and older undergraduates of the CS department.")
    msgs = run("Add MI1002301", [add_call("MI1002301")], user_id=905)
    assert msgs[-1].content == "Registration rejected: only students of MI may take this section."
    msgs = run("Add CS3009301", [add_call("CS3009301")], user_id=909, student_id="M11402005")
    assert msgs[-1].content == ("Registration rejected: master students can only take graduate courses, "
                                "and this is an undergraduate course.")


# ---------------------------------------------------------------- what the model sees (_context)
def tool_result(name, content, call_id="c1"):
    from langchain_core.messages import ToolMessage
    return ToolMessage(content=content, name=name, tool_call_id=call_id)


def test_context_keeps_question_and_final_answer_of_earlier_turns():
    from langchain_core.messages import ToolMessage
    check = HumanMessage(content="Check failed: ...", name=graph.CHECK_NAME)
    search = call("search_courses", {"keyword": "web"}, "s1")
    history = [
        HumanMessage(content="Find web courses"), search, tool_result("search_courses", "[...]", "s1"),
        AIMessage(content="MI9999701 Web"), check, AIMessage(content="MI2105701 Webpages Development"),  # retried
        HumanMessage(content="Add MI2105701"), add_call("MI2105701"), tool_result("add_course", '{"ok": true}'),
    ]
    ctx = graph._context(history)
    assert [m.content for m in ctx[:2]] == ["Find web courses", "MI2105701 Webpages Development"]   # final answer
    assert ctx[2:] == history[6:]                                    # current turn complete, in order
    assert not any(isinstance(m, ToolMessage) for m in ctx[:2]) and check not in ctx


def test_context_tool_calls_stay_paired_and_history_is_limited():
    from langchain_core.messages import ToolMessage
    history = []
    for i in range(graph.HISTORY_TURNS + 3):
        history += [HumanMessage(content=f"q{i}"), add_call("CS3009301"),
                    tool_result("add_course", "{}"), AIMessage(content=f"a{i}")]
    history += [HumanMessage(content="now"), add_call("CS3009301"), tool_result("add_course", "{}")]
    ctx = graph._context(history)
    assert len(ctx) == 2 * graph.HISTORY_TURNS + 3
    assert ctx[0].content == f"q{3}"                                 # oldest turns dropped
    for i, m in enumerate(ctx):                                      # every tool call has its result next
        if isinstance(m, AIMessage) and m.tool_calls:
            assert isinstance(ctx[i + 1], ToolMessage) and ctx[i + 1].tool_call_id == m.tool_calls[0]["id"]


SEEN = []


class RecordingModel(ScriptedModel):
    """Also records the messages each model call receives."""
    def invoke(self, input, *args, **kwargs):
        SEEN.append(list(input))
        return super().invoke(input, *args, **kwargs)


def test_model_does_not_see_old_tool_results():
    from langchain_core.messages import ToolMessage
    principal = student(908)
    cfg = {"configurable": {"thread_id": "t-908"}, "recursion_limit": 16}
    graph.build_agent(principal, llm=RecordingModel(messages=iter([add_call("CS3009301")]))).invoke(
        {"messages": [HumanMessage(content="Add CS3009301")]}, config=cfg)
    SEEN.clear()
    out = graph.build_agent(principal, llm=RecordingModel(messages=iter([AIMessage(content="You have CS3009301.")]))
                            ).invoke({"messages": [HumanMessage(content="Do I have class on Monday?")]}, config=cfg)
    seen = SEEN[0]
    assert not any(isinstance(m, ToolMessage) for m in seen)
    assert any(m.content.startswith("Registration confirmed: CS3009301") for m in seen)   # earlier answer kept
    assert any(isinstance(m, ToolMessage) for m in out["messages"])                       # full state stored


# ---------------------------------------------------------------- invented times / seats
def catalog_call(sql):
    return call("query_catalog", {"sql": sql}, "q1")


FOUR_CREDITS = "SELECT section_id, title, credits FROM course_catalog WHERE credits = 4"


def test_unsupported_facts():
    from langchain_core.messages import ToolMessage
    msgs = [HumanMessage(content="when?"),
            ToolMessage(content='{"sections": [{"section_id": "CS3009301", "time": "M6,M7 (TR-313); T8 (TR-409-2)", '
                                '"seats": "0/55"}]}', name="search_courses", tool_call_id="x")]
    assert graph.unsupported_facts("CS3009301 meets M6,M7 and T8 (seats 0/55).", msgs) == []
    assert graph.unsupported_facts("CS3009301 meets R6, R7 at 13:00, 1/30 seats", msgs) == ["13:00", "R6", "R7",
                                                                                            "1/30"]
    assert graph.unsupported_facts("You have 3 / 18 credits.", msgs) == []          # not a seat count


def test_read_results_are_answered_by_code_with_one_model_call():
    """The model only picks the tool; a second scripted reply would be needed if it phrased the answer."""
    msgs = run("Which courses have 4 credits?", [catalog_call(FOUR_CREDITS)], user_id=910)
    assert msgs[-1].content == ("Here is what I found:\n• CS161A001 Calculus (I) (4 credits)\n"
                                "• ET161A001 Calculus (I) (4 credits)\n• ET161A002 Calculus (I) (4 credits)\n"
                                "To add one, tell me its course code (for example CS161A001).")


def test_search_results_are_never_called_your_schedule():
    """Seen with Llama 3.2 3B: 'You are enrolled in: ...' for a search result."""
    answer = run("Find courses about webpages", [call("search_courses", {"keyword": "webpages"}, "s1")],
                 user_id=914)[-1].content
    assert answer.startswith("Here is what I found:\n• MI2105701 Webpages Development: F2,F3,F4 (RB-510)")
    assert "enrolled" not in answer.lower()


def test_long_search_results_are_cut_with_a_hint():
    answer = run("Find design courses", [call("search_courses", {"keyword": "design"}, "s1")],
                 user_id=917)[-1].content
    assert answer.count("\n• ") == 10 and "more. Add a word to narrow the search." in answer


def test_invented_times_without_a_usable_result_retry_then_unsure():
    invented = AIMessage(content="On Friday: CS3016701 at 08:00-10:00.")
    msgs = run("What is taught on Friday?", [catalog_call("What is taught on Friday?"), invented, invented],
               user_id=913)                                    # the tool rejected the "SQL": nothing to show
    checks = [m for m in msgs if isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME]
    assert len(checks) == 1 and "08:00" in checks[0].content
    assert "get_section_schedule" not in checks[0].content     # do not send the model to unrelated tools
    assert msgs[-1].content == graph.UNSURE_REPLY


def test_times_from_earlier_tool_results_are_allowed():
    """Turn 1: schedule from the tool (fixed reply). Turn 2: the model repeats a period without a tool."""
    first = run("When is CS3009301?", [call("get_section_schedule", {"section_id": "CS3009301"}, "g1")],
                user_id=912)[-1].content
    assert "M6,M7 (TR-313); T8 (TR-409-2)" in first
    again = run("Which day is it?", [AIMessage(content="CS3009301 meets M6 and M7, and T8.")], user_id=912)
    assert again[-1].content == "CS3009301 meets M6 and M7, and T8."    # periods came from a tool: not flagged


def test_failed_read_tool_goes_back_to_the_model():
    fixed_sql = "SELECT section_id, title, slot, room FROM course_catalog WHERE day = 'F' AND department = 'MI'"
    msgs = run("What is taught on Friday?", [catalog_call("What is taught on Friday?"),      # rejected
                                             catalog_call(fixed_sql)], user_id=915)          # model retries
    assert msgs[-1].content.startswith("Here is what I found:\n")       # the SQL has no ORDER BY: any row order
    assert "• MI2105701 Webpages Development: F2,F3,F4 (RB-510)" in msgs[-1].content
    assert "• MI5319701 Management of Information Security: F6,F7,F8 (MA-316)" in msgs[-1].content


def test_instructor_read_reply_has_no_add_hint():
    principal = Principal(user_id=916, role="instructor", name="Yu-Chi Lai", instructor_id="T0192")
    roster = call("list_roster", {"section_id": "CS3026701"}, "r1")
    out = graph.build_agent(principal, llm=ScriptedModel(messages=iter([roster]))).invoke(
        {"messages": [HumanMessage(content="Show the roster of CS3026701")]},
        config={"configurable": {"thread_id": "t-916"}, "recursion_limit": 16})
    text = out["messages"][-1].content
    assert text == ("Students in CS3026701 Introduction to Computer Graphics:\n"
                    "• B11315027 Ben Lee (grade: not set)")


# ---------------------------------------------------------------- fixed read replies (replies.describe_read)
def test_read_reply_formats():
    from app.agent.replies import describe_read
    brief = {"section_id": "CS3009301", "title": "Operating Systems", "credits": 3, "instructor": "Shin-Ming Cheng",
             "time": "M6,M7 (TR-313); T8 (TR-409-2)", "seats": "1/55"}
    line = "• CS3009301 Operating Systems: M6,M7 (TR-313); T8 (TR-409-2) (3 credits, seats 1/55, Shin-Ming Cheng)"
    assert describe_read("search_courses", {"sections": [brief], "total": 1}) == "Here is what I found:\n" + line
    assert describe_read("get_section_schedule", brief) == "Here is what I found:\n" + line
    assert describe_read("list_my_sections", []) == "You teach no sections this term."
    assert describe_read("list_my_enrollments", {"total_credits": 3, "max_credits": 18, "sections": [brief]}) == (
        "You are enrolled in:\n" + line + "\nTotal: 3 / 18 credits.")
    assert describe_read("list_roster", {"section_id": "CS3009301", "title": "Operating Systems",
                                         "students": [{"student_id": BEN_ID, "name": "Ben Lee", "grade": None}]}) == (
        "Students in CS3009301 Operating Systems:\n• B11315027 Ben Lee (grade: not set)")
    rows = [{"section_id": "CS3004301", "title": "Introduction to Computer Networks", "slot": "M1", "room": "TR-410"},
            {"section_id": "CS3004301", "title": "Introduction to Computer Networks", "slot": "M2", "room": "TR-410"},
            {"section_id": "CS3004301", "title": "Introduction to Computer Networks", "slot": "W3", "room": "TR-212"}]
    assert describe_read("query_catalog", {"ok": True, "rows": rows}) == (
        "Here is what I found:\n• CS3004301 Introduction to Computer Networks: M1,M2 (TR-410); W3 (TR-212)")
    assert describe_read("query_catalog", {"ok": True, "rows": [{"section_id": "CS3004301", "day": "M", "period": "1"}]}
                         ) == "Here is what I found:\n• CS3004301: M1"
    assert describe_read("query_catalog", {"ok": True, "rows": []}).startswith("No course")
    assert describe_read("query_catalog", {"ok": False, "code": "REJECTED_SQL"}) is None
    assert describe_read("search_courses", {"ok": False, "code": "NO_MATCH"}) is None


def test_read_reply_uses_only_returned_columns():
    from app.agent.replies import describe_read
    text = describe_read("query_catalog", {"ok": True, "rows": [
        {"section_id": "DTG008301", "title": "Animation Appreciation Analysis and Script Design", "credits": 2}]})
    assert text == "Here is what I found:\n• DTG008301 Animation Appreciation Analysis and Script Design (2 credits)"


# ---------------------------------------------------------------- numbered choice, guards, suggestions (whole graph)
def test_number_after_the_question_adds_without_the_model():
    """'Add Operating Systems' -> which one? -> '2': the second turn needs no model reply at all."""
    run("Add Operating Systems", [add_call("CS3009301")], user_id=920)       # model guesses -> question
    msgs = run("2", [], user_id=920)                                         # no scripted reply available
    assert msgs[-1].content.startswith("Registration confirmed: CS3009302 Operating Systems")


def test_instructor_name_after_the_question_adds_without_the_model():
    run("Add Operating Systems", [add_call("CS3009301")], user_id=921)
    msgs = run("the one with Prof. Cheng", [], user_id=921)
    assert msgs[-1].content.startswith("Registration confirmed: CS3009301 Operating Systems")


def test_other_replies_to_the_question_go_to_the_model():
    run("Add Operating Systems", [add_call("CS3009301")], user_id=922)
    msgs = run("What room is 2 in?", [AIMessage(content="CS3009302 meets M6,M7,T8 in TR-409-1.")], user_id=922)
    assert msgs[-1].content == "CS3009302 meets M6,M7,T8 in TR-409-1."      # periods came from the options


def test_auto_select_changes_nothing():
    """Seen with Llama 3.2 3B: add_course + drop_course for 'auto select course to 18 credits'."""
    both = AIMessage(content="", tool_calls=[
        {"name": "add_course", "args": {"section_id": "CS3008701"}, "id": "a1"},
        {"name": "drop_course", "args": {"section_id": "CS3009301"}, "id": "d1"}])
    reply = run("auto select course to 18 credits", [both], user_id=923, student_id=BEN_ID)[-1].content
    assert "I did not add anything" in reply and "I did not drop anything" in reply
    assert "Registration confirmed" not in reply and "Dropped" not in reply
    assert credits(923, BEN_ID) == 16


def test_suggestions_are_shown_when_a_guessed_add_is_blocked():
    step = AIMessage(content="", tool_calls=[
        {"name": "suggest_courses", "args": {}, "id": "s1"},
        {"name": "add_course", "args": {"section_id": "DTG008301"}, "id": "a1"}])
    reply = run("Pick courses for me until I have 18 credits", [step], user_id=924, student_id=BEN_ID)[-1].content
    assert reply.startswith("You have 16 / 18 credits, so 2 credits are left.")
    assert "DTG008301" in reply and "Registration confirmed" not in reply


def test_general_education_search_keeps_the_users_filter():
    """The model drops the filter or puts it into the keyword: the user's words decide."""
    msgs = run("Find general education courses about music", [call("search_courses", {"keyword": "music"}, "s1")],
               user_id=927)
    text = msgs[-1].content
    assert text.startswith("Here is what I found (general education):") and "general education area" in text
    msgs = run("Show area C courses", [call("search_courses", {"keyword": "area C courses"}, "s1")], user_id=928)
    assert msgs[-1].content.startswith("Here is what I found (general education, area C):")
    assert msgs[-1].content.count("general education area C") >= 9
    msgs = run("Show CS courses", [call("search_courses", {"keyword": "CS"}, "s1")], user_id=929)
    lines = [ln for ln in msgs[-1].content.splitlines() if ln.startswith("• ")]
    assert msgs[-1].content.startswith("Here is what I found (CS department):") and all(
        ln.startswith("• CS") for ln in lines)


def test_suggest_courses_reply():
    reply = run("What can I still take?", [call("suggest_courses", {}, "s1")], user_id=925)[-1].content
    assert "These sections fit your current schedule" in reply and "I will not add any of them" in reply
    assert reply.count("\n• ") == 10 and "more." in reply                     # top 10 of many


# ---------------------------------------------------------------- plan_courses -> "yes"
def plan_call(interests=("any",)):
    return call("plan_courses", {"interests": list(interests)} if interests else {}, "p1")


def test_auto_select_proposes_a_plan_and_adds_nothing():
    reply = run("auto select course to 18 credits", [plan_call()], user_id=930)[-1].content
    assert reply.startswith("You have 0 / 18 credits. I can add 18 credits with these 6 sections")
    assert 'Reply "yes" to add all of them' in reply and "Total after adding: 18 / 18" in reply
    assert credits(930) == 0


def test_yes_adds_the_whole_plan_without_the_model():
    run("auto select course to 18 credits", [plan_call()], user_id=931)
    reply = run("yes", [], user_id=931)[-1].content                  # no scripted model reply: model not used
    assert reply.count("Registration confirmed:") == 6 and reply.endswith(
        "You now have 18 credits. A confirmation email will be sent for each course.")
    assert credits(931) == 18


def test_anything_but_yes_does_not_add_the_plan():
    run("auto select course to 18 credits", [plan_call()], user_id=932)
    msgs = run("swap ET4209701 for something else", [AIMessage(content="Which course would you like instead?")],
               user_id=932)
    assert msgs[-1].content == "Which course would you like instead?"
    assert credits(932) == 0


def test_yes_later_does_not_reuse_an_old_plan():
    run("auto select course to 18 credits", [plan_call()], user_id=933)
    run("Show my schedule", [call("list_my_enrollments", {}, "l1")], user_id=933)
    msgs = run("yes", [AIMessage(content="What would you like to do?")], user_id=933)   # plan expired
    assert msgs[-1].content == "What would you like to do?"


def test_plan_part_failure_is_reported():
    """A seat taken between the plan and "yes": that one is rejected, the rest is added."""
    reply = run("auto select course to 18 credits", [plan_call()], user_id=934)[-1].content
    assert "ET4209701 Semiconductor Devices" in reply
    import psycopg
    from tests.conftest import TEST_DB
    with psycopg.connect(TEST_DB, autocommit=True) as conn:        # fill ET4209701 (in the plan) to capacity
        conn.execute("UPDATE sections SET capacity = 1 WHERE section_id = 'ET4209701'")
        conn.execute(f"INSERT INTO enrollments (student_id, section_id) VALUES ('{BEN_ID}', 'ET4209701')")
    reply = run("yes", [], user_id=934)[-1].content
    assert "Registration rejected for ET4209701: this section is full." in reply
    assert reply.count("Registration confirmed:") == 5 and "You now have 15 credits" in reply


# ---------------------------------------------------------------- auto select by interests
def test_auto_select_asks_what_to_focus_on_first():
    reply = run("auto select course to 18 credits", [plan_call(interests=None)], user_id=940)[-1].content
    assert reply.startswith("You have 0 / 18 credits, so 18 credits are left. What would you like to focus on?")
    assert "hardware" in reply and '"anything"' in reply
    assert credits(940) == 0


def test_interest_answer_picks_matching_courses_then_yes_adds_them():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=941)
    reply = run("I want to strengthen my hardware skills", [plan_call(interests=["hardware"])],
                user_id=941)[-1].content
    assert reply.startswith("Focus: hardware. You have 0 / 18 credits. I can add 18 credits")
    n = reply.count("- matches: hardware")
    assert n >= 6 and "Total after adding: 18 / 18" in reply
    done = run("yes", [], user_id=941)[-1].content
    assert done.count("Registration confirmed:") == n and "You now have 18 credits" in done
    topics = svc.course_topics()
    assert all("hardware" in topics[s["course_id"]] for s in svc.get_enrollments(student(941))["sections"])


def test_interest_in_chinese_works_even_if_the_model_does_not_call_the_tool():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=942)
    reply = run("我想加強硬體實力", [AIMessage(content="Sure!")], user_id=942)[-1].content   # model: no tool call
    assert reply.startswith("Focus: hardware.") and "- matches: hardware" in reply


def test_model_words_are_mapped_to_topics():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=943)
    reply = run("I like operating system stuff", [plan_call(interests=["operating system"])], user_id=943)[-1].content
    assert reply.startswith("Focus: systems.")


def test_unknown_interest_is_reported():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=944)
    reply = run("astronomy please", [plan_call(interests=["astronomy"])], user_id=944)[-1].content
    assert "No course is tagged astronomy" in reply and 'Reply "yes"' in reply


def test_unrelated_answer_goes_back_to_the_normal_assistant():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=945)
    msgs = run("Who teaches CS3009301?", [AIMessage(content="Not sure."),                 # interest node
                                          AIMessage(content="Shin-Ming Cheng teaches CS3009301.")], user_id=945)
    assert msgs[-1].content == "Shin-Ming Cheng teaches CS3009301."


def test_interest_given_in_the_first_message_skips_the_question():
    reply = run("auto select AI courses to 18 credits", [plan_call(interests=["ai"])], user_id=946)[-1].content
    assert reply.startswith("Focus: ai.") and "CS3008701 Introduction to Artificial Intelligence" in reply


def test_plan_keeps_existing_credits_and_fills_only_the_rest():
    """Ben already has 16 credits: only a 2-credit course can be added."""
    reply = run("auto select course to 18 credits", [plan_call()], user_id=947, student_id=BEN_ID)[-1].content
    assert reply.startswith("You have 16 / 18 credits. I can add 2 credits with these 1 section")
    assert "general education area" in reply                         # a 2-credit general education course


def test_show_my_schedule_needs_no_model():
    """Seen with Llama 3.2 3B: get_section_schedule(section_id="list_my_enrollments") -> "no courses"."""
    reply = run("Show my schedule", [], user_id=951, student_id=BEN_ID)[-1].content    # no scripted reply
    assert reply.startswith("You are enrolled in:\n• CS3003301 Discrete Mathematics")
    assert reply.endswith("Total: 16 / 18 credits.")


def test_show_my_schedule_works_even_with_the_wrong_tool_call():
    bad = call("get_section_schedule", {"section_id": "list_my_enrollments"}, "g1")
    reply = run("Can you tell me which classes I have?", [bad], user_id=950, student_id=BEN_ID)[-1].content
    assert reply.startswith("You are enrolled in:\n• CS3003301 Discrete Mathematics")
    assert reply.endswith("Total: 16 / 18 credits.")


# ---------------------------------------------------------------- instructor conversation (no model needed)
def teacher_run(text, replies, user_id):
    principal = Principal(user_id=user_id, role="instructor", name="Yu-Chi Lai", instructor_id="T0192")
    agent = graph.build_agent(principal, llm=ScriptedModel(messages=iter(replies)))
    out = agent.invoke({"messages": [HumanMessage(content=text)]},
                       config={"configurable": {"thread_id": f"t-{user_id}"}, "recursion_limit": 16})
    return out["messages"][-1].content


def test_instructor_requests_need_no_model():
    """Seen with Llama 3.2 3B: grade "A+" for "an A", tool calls printed as text, an invented reason for a refusal."""
    assert teacher_run("List my sections", [], 960).startswith("Here is what I found:\n• CS3026701")
    assert teacher_run("Show the roster of CS3026701", [], 960) == (
        "Students in CS3026701 Introduction to Computer Graphics:\n• B11315027 Ben Lee (grade: not set)")
    assert teacher_run("Show the roster of CS3009301", [], 960).startswith(
        "You can only see the students of sections you teach.")
    assert teacher_run("Give B11315027 an A in CS3026701", [], 960) == (
        "Saved: the grade of B11315027 in CS3026701 is set to A.")
    assert teacher_run("Change B11315027's grade in CS3026701 to B+", [], 960) == (
        "Saved: the grade of B11315027 in CS3026701 is set to B+.")
    assert teacher_run("Who is enrolled in CS3026701?", [], 960).endswith("B11315027 Ben Lee (grade: B+)")


def test_tool_call_printed_as_text_is_run_with_its_checks():
    as_text = AIMessage(content='{"name":"set_grade","parameters{"section_id":"CS3026701",'
                                '"student_id":"B11315027","grade":"A"}}')
    reply = teacher_run("Give everyone an A", [as_text], 961)
    assert reply.startswith("I did not change any grade.")            # ran, and the guard refused it
    as_text = AIMessage(content='{"name":"list_roster","parameters":{"section_id":"CS3901701"}}')
    assert teacher_run("Can you tell me about the lab class?", [as_text], 962).startswith(
        "Students in CS3901701")


# ---------------------------------------------------------------- drop by weekday / title (student, no model)
# Ben's Monday courses: CS3004301 (M1,M2), CS3009301 (M6,M7), CS3901701 (M9,M10). Tuesday: CS3009301 only.
def test_drop_by_weekday_lists_that_days_courses_and_drops_nothing():
    """Seen with Llama 3.2 3B: 'drop the course which on monday' -> a query_catalog call printed as JSON."""
    reply = run("drop the course which on monday", [], user_id=970, student_id=BEN_ID)[-1].content
    assert reply.startswith("Your courses on Monday:\n(1) CS3004301")
    assert "(2) CS3009301 Operating Systems" in reply and "(3) CS3901701" in reply
    assert "Which one do you want to drop?" in reply
    assert credits(970, BEN_ID) == 16                                   # nothing dropped yet
    reply = run("2", [], user_id=970, student_id=BEN_ID)[-1].content
    assert reply == "Dropped CS3009301. You now have 13 credits."


def test_drop_by_weekday_with_one_course_still_asks_first():
    reply = run("Drop my Tuesday class", [], user_id=971, student_id=BEN_ID)[-1].content
    assert reply.startswith("Your courses on Tuesday:\n(1) CS3009301 Operating Systems")
    assert "Type 1 or yes" in reply and credits(971, BEN_ID) == 16
    assert run("no", [], user_id=971, student_id=BEN_ID)[-1].content == "OK, I did not drop anything."
    assert credits(971, BEN_ID) == 16
    run("Drop my Tuesday class", [], user_id=971, student_id=BEN_ID)
    assert run("yes", [], user_id=971, student_id=BEN_ID)[-1].content.startswith("Dropped CS3009301.")


def test_drop_on_a_day_without_courses():
    reply = run("drop the course on friday", [], user_id=972, student_id=BEN_ID)[-1].content
    assert reply.startswith("You have no course on Friday, so nothing was dropped.")


def test_drop_by_title_or_code_needs_no_model():
    assert run("Drop Operating Systems", [], user_id=973, student_id=BEN_ID)[-1].content.startswith(
        "Dropped CS3009301.")
    assert run("drop cs3026701", [], user_id=973, student_id=BEN_ID)[-1].content.startswith("Dropped CS3026701.")
    assert run("Drop CS3008701", [], user_id=973, student_id=BEN_ID)[-1].content.startswith(
        "You are not enrolled in CS3008701")


def test_old_drop_list_is_not_reused_later():
    run("drop the course on monday", [], user_id=974, student_id=BEN_ID)
    run("Show my schedule", [], user_id=974, student_id=BEN_ID)
    reply = run("2", [AIMessage(content="What would you like to do with 2?")], user_id=974,
                student_id=BEN_ID)[-1].content
    assert reply == "What would you like to do with 2?" and credits(974, BEN_ID) == 16


def test_tool_call_with_arguments_next_to_the_name_is_run():
    """Seen with Llama 3.2 3B: {"name":"query_catalog","sql":"..."} (no "parameters") shown to the user as JSON."""
    as_text = AIMessage(content='{"name":"query_catalog","sql":"SELECT section_id, title, day, period '
                                "FROM course_catalog WHERE section_id = 'CS3009301'\"}")
    reply = run("When does Operating Systems section 1 meet?", [as_text], user_id=975)[-1].content
    assert reply.startswith("Here is what I found") and "CS3009301" in reply and '"name"' not in reply


def test_tool_call_text_that_cannot_run_is_never_shown():
    as_text = AIMessage(content='```json\n{"name":"cancel_everything","args":{}}\n```')
    reply = run("hmm", [as_text], user_id=976)[-1].content
    assert reply == graph.NOT_UNDERSTOOD_REPLY


# ---------------------------------------------------------------- the conversation tested on 2026-12-12
def test_conversation_with_two_interests_topic_search_and_no_general_courses():
    """Every turn after the focus answer is handled without the model (no scripted replies)."""
    uid = 960
    run("Auto select courses to 18 credits", [plan_call(interests=None)], user_id=uid)
    plan = run("hardware、deep learning", [AIMessage(content="Sure!")], user_id=uid)[-1].content
    assert plan.startswith("Focus: hardware, ai.") and "Total after adding: 18 / 18" in plan
    assert "- matches: ai" in plan and "- matches: hardware" in plan          # both interests in the plan

    again = run("there are no courses include deep learning or ai in your suggestion", [], user_id=uid)[-1].content
    assert again.startswith("Focus: ai, hardware.") and "- matches: ai" in again

    found = run("no, find some courses which are related to ai", [], user_id=uid)[-1].content
    assert found.startswith("Here is what I found (topic: ai):") and "CS3008701 Introduction to Artificial" in found
    assert "ADG026301" not in found                                            # not the whole catalog

    ai = run("i want Artificial Intelligence", [], user_id=uid)[-1].content
    assert ai.startswith("Here is what I found (topic: ai):\n• CS3008701 Introduction to Artificial Intelligence")

    net = run("which courses are related to network", [], user_id=uid)[-1].content
    assert net.startswith("Here is what I found (topic: networking):") and "CS3004301" in net

    for text in ("i want to change topic", "another topic"):
        ask = run(text, [], user_id=uid)[-1].content
        assert "What would you like to focus on?" in ask, text

    no_ge = run("don't suggest general courses to me", [], user_id=uid)[-1].content
    assert no_ge.startswith("Focus: ai, hardware.") and "General education courses are left out" in no_ge
    assert "general education area" not in no_ge.split("General education courses are left out")[0]
    ai_again = run("find courses related to ai", [], user_id=uid)[-1].content
    assert "general education left out" in ai_again and "TCG123301" not in ai_again

    topics = run("tell me the topics which are included in my department", [], user_id=uid)[-1].content
    assert topics.startswith("Course topics of Electronic and Computer Engineering (ET) this term:\n• hardware:")
    assert credits(uid) == 0                                                   # nothing was added


def test_general_preference_without_a_plan_gets_a_fixed_reply():
    assert run("please do not show general education courses", [], user_id=961)[-1].content == \
        graph.GENERAL_EXCLUDED_REPLY
    assert run("include general courses again", [], user_id=961)[-1].content == graph.GENERAL_INCLUDED_REPLY


def test_a_course_title_is_still_searched_by_title():
    msgs = run("search operating systems", [call("search_courses", {"keyword": "operating systems"}, "s1")],
               user_id=962)
    assert msgs[-1].content.startswith("Here is what I found:\n• CS3009301 Operating Systems")
    assert "topic" not in msgs[-1].content.splitlines()[0]
