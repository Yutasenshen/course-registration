"""The agent graph with a scripted fake model (no Ollama): routing and the ID check."""
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from app.agent import graph
from app.auth import Principal


class ScriptedModel(GenericFakeChatModel):
    """Returns the given AIMessages in order; bind_tools is a no-op."""
    def bind_tools(self, tools, **kwargs):
        return self


def run(user_text, replies, user_id):
    principal = Principal(user_id=user_id, role="student", name="Amy", student_id="S001")
    agent = graph.build_agent(principal, llm=ScriptedModel(messages=iter(replies)))
    out = agent.invoke({"messages": [HumanMessage(content=user_text)]},
                       config={"configurable": {"thread_id": f"t-{user_id}"}, "recursion_limit": 16})
    return out["messages"]


def test_invented_ids_are_sent_back_once():
    msgs = run("Which courses have 2 credits?", [
        AIMessage(content="SE201-A Software Engineering and STAT201-B Statistics."),   # invented
        AIMessage(content="SE230-A Software Engineering and ST150-A Statistics."),     # corrected
    ], user_id=901)
    assert msgs[-1].content.startswith("SE230-A")
    checks = [m for m in msgs if isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME]
    assert len(checks) == 1 and "SE201-A" in checks[0].content and "STAT201-B" in checks[0].content


def test_second_failure_gives_fixed_no_change_reply():
    msgs = run("hi", [AIMessage(content="Try XX999-A"), AIMessage(content="Try XX999-B")], user_id=902)
    assert msgs[-1].content == graph.NO_CHANGE_REPLY  # never shows a wrong answer, no endless loop


def test_claimed_add_without_tool_call_is_sent_back():
    """The bug seen with Llama 3.2 3B: 'You have added Web Programming' with no add_course call."""
    msgs = run("Add Web Programming", [
        AIMessage(content="You have added Web Programming (WEB110-A) to your course schedule."),
        add_call("WEB110-A"),                                  # after the check, the model calls the tool
    ], user_id=906)
    assert msgs[-1].content.startswith("Registration confirmed: WEB110-A Web Programming")
    assert any(isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME and "NOTHING changed" in m.content
               for m in msgs)


def test_repeated_false_claim_is_replaced():
    lie = "Web Programming has been added to your schedule."
    msgs = run("Add Web Programming", [AIMessage(content=lie), AIMessage(content=lie)], user_id=907)
    assert msgs[-1].content == graph.NO_CHANGE_REPLY


def test_claim_detection():
    assert graph.CLAIM_RE.search("You have added Web Programming (WEB110-A)")
    assert graph.CLAIM_RE.search("DB101-A has been dropped.")
    assert graph.CLAIM_RE.search("I added DB101-A to your schedule")
    assert not graph.CLAIM_RE.search("Which section would you like to add?")
    assert not graph.CLAIM_RE.search("You are enrolled in DB101-A and NLP301-A.")


def add_call(section_id):
    return AIMessage(content="", tool_calls=[{"name": "add_course", "args": {"section_id": section_id}, "id": "c1"}])


def test_guessed_section_is_blocked_and_user_is_asked():
    msgs = run("Add Database Systems", [add_call("DB101-A")], user_id=903)   # model guesses a section
    assert "NEED_USER_CHOICE" in msgs[-2].content                           # guardrail blocked it
    assert "DB101-A" in msgs[-1].content and "DB101-B" in msgs[-1].content  # fixed question, no LLM
    assert "Which one" in msgs[-1].content


def test_add_reply_comes_from_the_database_result():
    msgs = run("Add DB101-A", [add_call("DB101-A")], user_id=904)          # only ONE model reply needed
    assert msgs[-1].content.startswith("Registration confirmed: DB101-A Database Systems. You now have 6 credits")
    msgs = run("Add AI201-A", [add_call("AI201-A")], user_id=905)
    assert msgs[-1].content == "Registration rejected: it overlaps with DB101-A (Database Systems)."


def test_unknown_ids():
    assert graph.unknown_ids("Take DB101-A or SE201-A, room R301") == ["SE201-A"]


# ---------------------------------------------------------------- what the model sees (_context)
def tool_result(name, content, call_id="c1"):
    from langchain_core.messages import ToolMessage
    return ToolMessage(content=content, name=name, tool_call_id=call_id)


def test_context_keeps_question_and_final_answer_of_earlier_turns():
    from langchain_core.messages import ToolMessage
    check = HumanMessage(content="Check failed: ...", name=graph.CHECK_NAME)
    search = AIMessage(content="", tool_calls=[{"name": "search_courses", "args": {"keyword": "web"}, "id": "s1"}])
    history = [
        HumanMessage(content="Find web courses"), search, tool_result("search_courses", "[...]", "s1"),
        AIMessage(content="SE999-A Web"), check, AIMessage(content="WEB110-A Web Programming"),   # retried answer
        HumanMessage(content="Add WEB110-A"), add_call("WEB110-A"), tool_result("add_course", '{"ok": true}'),
    ]
    ctx = graph._context(history)
    assert [m.content for m in ctx[:2]] == ["Find web courses", "WEB110-A Web Programming"]   # final answer only
    assert ctx[2:] == history[6:]                                    # current turn complete, in order
    assert not any(isinstance(m, ToolMessage) for m in ctx[:2]) and check not in ctx


def test_context_tool_calls_stay_paired_and_history_is_limited():
    from langchain_core.messages import ToolMessage
    history = []
    for i in range(graph.HISTORY_TURNS + 3):
        history += [HumanMessage(content=f"q{i}"), add_call("DB101-A"),
                    tool_result("add_course", "{}"), AIMessage(content=f"a{i}")]
    history += [HumanMessage(content="now"), add_call("DB101-A"), tool_result("add_course", "{}")]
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
    principal = Principal(user_id=908, role="student", name="Amy", student_id="S001")
    cfg = {"configurable": {"thread_id": "t-908"}, "recursion_limit": 16}
    graph.build_agent(principal, llm=RecordingModel(messages=iter([add_call("DB101-A")]))).invoke(
        {"messages": [HumanMessage(content="Add DB101-A")]}, config=cfg)
    SEEN.clear()
    out = graph.build_agent(principal, llm=RecordingModel(messages=iter([AIMessage(content="You have DB101-A.")]))
                            ).invoke({"messages": [HumanMessage(content="Show my schedule")]}, config=cfg)
    seen = SEEN[0]
    assert not any(isinstance(m, ToolMessage) for m in seen)
    assert any(m.content.startswith("Registration confirmed: DB101-A") for m in seen)   # earlier answer kept
    assert any(isinstance(m, ToolMessage) for m in out["messages"])                     # full state still stored


# ---------------------------------------------------------------- invented times / seats
def catalog_call(sql):
    return AIMessage(content="", tool_calls=[{"name": "query_catalog", "args": {"sql": sql}, "id": "q1"}])


TWO_CREDITS = "SELECT section_id, title, credits FROM course_catalog WHERE credits = 2"


def test_unsupported_facts():
    from langchain_core.messages import ToolMessage
    msgs = [HumanMessage(content="2 credits?"),
            ToolMessage(content='{"rows": [{"section_id": "SE230-A", "time": "Fri 13:00-15:00", "seats": "0/45"}]}',
                        name="search_courses", tool_call_id="x")]
    assert graph.unsupported_facts("SE230-A meets Fri 13:00-15:00 (seats 0/45).", msgs) == []
    assert graph.unsupported_facts("SE230-A meets 1:00-3:00, 1/30 seats", msgs) == ["01:00", "03:00", "1/30"]
    assert graph.unsupported_facts("You have 3 / 18 credits.", msgs) == []          # not a seat count


def test_read_results_are_answered_by_code_with_one_model_call():
    """The model only picks the tool; a second scripted reply would be needed if it phrased the answer."""
    msgs = run("Which courses have 2 credits?", [catalog_call(TWO_CREDITS)], user_id=910)
    assert msgs[-1].content == ("Here is what I found:\n• SE230-A Software Engineering (2 credits)\n"
                                "• ST150-A Statistics (2 credits)\n"
                                "To add one, tell me its section ID (for example SE230-A).")


def test_search_results_are_never_called_your_schedule():
    """Seen with Llama 3.2 3B: 'You are enrolled in: Web Programming (WEB110-A)' for a search result."""
    search = AIMessage(content="", tool_calls=[{"name": "search_courses", "args": {"keyword": "web"}, "id": "s1"}])
    answer = run("Find courses about web", [search], user_id=914)[-1].content
    assert answer.startswith("Here is what I found:\n• WEB110-A Web Programming: Mon 12:00-15:00")
    assert "enrolled" not in answer.lower()


def test_invented_times_without_a_usable_result_retry_then_unsure():
    invented = AIMessage(content="On Friday: CN220-A at 08:00-10:00.")
    msgs = run("What is taught on Friday?", [catalog_call("What is taught on Friday?"), invented, invented],
               user_id=913)                                    # the tool rejected the "SQL": nothing to show
    checks = [m for m in msgs if isinstance(m, HumanMessage) and m.name == graph.CHECK_NAME]
    assert len(checks) == 1 and "08:00" in checks[0].content
    assert "get_section_schedule" not in checks[0].content     # do not send the model to unrelated tools
    assert msgs[-1].content == graph.UNSURE_REPLY


def test_times_from_earlier_tool_results_are_allowed():
    """Turn 1: schedule from the tool (fixed reply). Turn 2: the model repeats a time without a tool."""
    sched = AIMessage(content="", tool_calls=[{"name": "get_section_schedule", "args": {"section_id": "DB101-A"},
                                               "id": "g1"}])
    first = run("When is DB101-A?", [sched], user_id=912)[-1].content
    assert "Mon 09:00-12:00" in first
    again = run("When does it start?", [AIMessage(content="DB101-A starts at 09:00.")], user_id=912)
    assert again[-1].content == "DB101-A starts at 09:00."          # 09:00 came from a tool: not flagged


def test_failed_read_tool_goes_back_to_the_model():
    fixed_sql = "SELECT DISTINCT section_id, title, day_of_week, start_time, end_time FROM course_catalog WHERE day_of_week = 5"
    msgs = run("What is taught on Friday?", [catalog_call("What is taught on Friday?"),      # rejected
                                             catalog_call(fixed_sql)], user_id=915)          # model retries
    assert msgs[-1].content.startswith("Here is what I found:\n• CN220-A Computer Networks: Fri 09:00-12:00")
    assert "SE230-A Software Engineering: Fri 13:00-15:00" in msgs[-1].content


def test_instructor_read_reply_has_no_add_hint():
    principal = Principal(user_id=916, role="instructor", name="Dr. Lin", instructor_id="T001")
    roster = AIMessage(content="", tool_calls=[{"name": "list_roster", "args": {"section_id": "DB101-A"}, "id": "r1"}])
    out = graph.build_agent(principal, llm=ScriptedModel(messages=iter([roster]))).invoke(
        {"messages": [HumanMessage(content="Show the roster of DB101-A")]},
        config={"configurable": {"thread_id": "t-916"}, "recursion_limit": 16})
    text = out["messages"][-1].content
    assert text.startswith("Students in DB101-A Database Systems:") and "To add one" not in text


# ---------------------------------------------------------------- fixed read replies (replies.describe_read)
def test_read_reply_formats():
    from app.agent.replies import describe_read
    brief = {"section_id": "DB101-A", "title": "Database Systems", "credits": 3, "instructor": "Dr. Lin",
             "time": "Mon 09:00-12:00", "seats": "1/40"}
    line = "• DB101-A Database Systems: Mon 09:00-12:00 (3 credits, seats 1/40, Dr. Lin)"
    assert describe_read("search_courses", [brief]) == "Here is what I found:\n" + line
    assert describe_read("get_section_schedule", brief) == "Here is what I found:\n" + line
    assert describe_read("list_my_sections", []) == "I found no matching course sections."
    assert describe_read("list_my_enrollments", {"total_credits": 3, "max_credits": 18, "sections": [brief]}) == (
        "You are enrolled in:\n" + line + "\nTotal: 3 / 18 credits.")
    assert describe_read("list_roster", {"section_id": "DB101-A", "title": "Database Systems",
                                         "students": [{"student_id": "S003", "name": "Cathy", "grade": None}]}) == (
        "Students in DB101-A Database Systems:\n• S003 Cathy (grade: not set)")
    rows = [{"section_id": "AI201-A", "title": "Artificial Intelligence", "day_of_week": 1,
             "start_time": "10:00", "end_time": "12:00"},
            {"section_id": "AI201-A", "title": "Artificial Intelligence", "day_of_week": 4,
             "start_time": "10:00", "end_time": "11:00"}]
    assert describe_read("query_catalog", {"ok": True, "rows": rows}) == (
        "Here is what I found:\n• AI201-A Artificial Intelligence: Mon 10:00-12:00, Thu 10:00-11:00")
    assert describe_read("query_catalog", {"ok": True, "rows": []}).startswith("No course")
    assert describe_read("query_catalog", {"ok": False, "code": "REJECTED_SQL"}) is None
    assert describe_read("search_courses", {"ok": False, "code": "NO_MATCH"}) is None


def test_read_reply_uses_only_returned_columns():
    from app.agent.replies import describe_read
    text = describe_read("query_catalog", {"ok": True, "rows": [
        {"section_id": "SE230-A", "title": "Software Engineering", "credits": 2}]})
    assert text == "Here is what I found:\n• SE230-A Software Engineering (2 credits)"   # no time, no seats


# ---------------------------------------------------------------- letter choice, guards, suggestions (whole graph)
def test_letter_after_the_question_adds_without_the_model():
    """'Add Database Systems' -> which one? -> 'B': the second turn needs no model reply at all."""
    run("Add Database Systems", [add_call("DB101-A")], user_id=920)          # model guesses -> question
    msgs = run("B", [], user_id=920)                                         # no scripted reply available
    assert msgs[-1].content.startswith("Registration confirmed: DB101-B Database Systems")


def test_question_text_mentions_the_letters():
    msgs = run("Add Database Systems", [add_call("DB101-A")], user_id=921)
    assert "just the letter (A or B)" in msgs[-1].content


def test_other_replies_to_the_question_go_to_the_model():
    run("Add Database Systems", [add_call("DB101-A")], user_id=922)
    msgs = run("What time is B?", [AIMessage(content="DB101-B meets Wed 13:00-16:00.")], user_id=922)
    assert msgs[-1].content == "DB101-B meets Wed 13:00-16:00."             # time came from the options


def test_auto_select_changes_nothing():
    """Seen with Llama 3.2 3B: add_course + drop_course for 'auto select course to 18 credits'."""
    both = AIMessage(content="", tool_calls=[
        {"name": "add_course", "args": {"section_id": "WEB110-A"}, "id": "a1"},
        {"name": "drop_course", "args": {"section_id": "NLP301-A"}, "id": "d1"}])
    reply = run("auto select course to 18 credits", [both], user_id=923)[-1].content
    assert "I did not add anything" in reply and "I did not drop anything" in reply
    assert "Registration confirmed" not in reply and "Dropped" not in reply
    from app import registration_service as svc
    amy = Principal(user_id=923, role="student", name="Amy", student_id="S001")
    assert [s["section_id"] for s in svc.get_enrollments(amy)["sections"]] == ["NLP301-A"]


def test_suggestions_are_shown_when_a_guessed_add_is_blocked():
    step = AIMessage(content="", tool_calls=[
        {"name": "suggest_courses", "args": {}, "id": "s1"},
        {"name": "add_course", "args": {"section_id": "WEB110-A"}, "id": "a1"}])
    reply = run("Pick courses for me until I have 18 credits", [step], user_id=924)[-1].content
    assert reply.startswith("You have 3 / 18 credits, so 15 credits are left.")
    assert "WEB110-A" in reply and "Registration confirmed" not in reply


def test_suggest_courses_reply():
    step = AIMessage(content="", tool_calls=[{"name": "suggest_courses", "args": {}, "id": "s1"}])
    reply = run("What can I still take?", [step], user_id=925)[-1].content
    assert "These sections fit your current schedule" in reply and "I will not add any of them" in reply


# ---------------------------------------------------------------- plan_courses -> "yes"
def plan_call(interests=("any",)):
    args = {"interests": list(interests)} if interests else {}
    return AIMessage(content="", tool_calls=[{"name": "plan_courses", "args": args, "id": "p1"}])


def test_auto_select_proposes_a_plan_and_adds_nothing():
    reply = run("auto select course to 18 credits", [plan_call()], user_id=930)[-1].content
    assert reply.startswith("You have 3 / 18 credits. I can add 15 credits with these 5 sections")
    assert 'Reply "yes" to add all of them' in reply and "Total after adding: 18 / 18" in reply
    from app import registration_service as svc
    amy = Principal(user_id=930, role="student", name="Amy", student_id="S001")
    assert svc.get_enrollments(amy)["total_credits"] == 3


def test_yes_adds_the_whole_plan_without_the_model():
    run("auto select course to 18 credits", [plan_call()], user_id=931)
    msgs = run("yes", [], user_id=931)                       # no scripted model reply: model not used
    reply = msgs[-1].content
    assert reply.count("Registration confirmed:") == 5 and reply.endswith(
        "You now have 18 credits. A confirmation email will be sent for each course.")
    from app import registration_service as svc
    amy = Principal(user_id=931, role="student", name="Amy", student_id="S001")
    assert svc.get_enrollments(amy)["total_credits"] == 18


def test_anything_but_yes_does_not_add_the_plan():
    run("auto select course to 18 credits", [plan_call()], user_id=932)
    msgs = run("swap AI201-A for something else", [AIMessage(content="Which course would you like instead?")],
               user_id=932)
    assert msgs[-1].content == "Which course would you like instead?"
    from app import registration_service as svc
    amy = Principal(user_id=932, role="student", name="Amy", student_id="S001")
    assert svc.get_enrollments(amy)["total_credits"] == 3


def test_yes_later_does_not_reuse_an_old_plan():
    run("auto select course to 18 credits", [plan_call()], user_id=933)
    run("Show my schedule", [AIMessage(content="", tool_calls=[{"name": "list_my_enrollments", "args": {},
                                                                "id": "l1"}])], user_id=933)
    msgs = run("yes", [AIMessage(content="What would you like to do?")], user_id=933)   # plan expired
    assert msgs[-1].content == "What would you like to do?"


def test_plan_part_failure_is_reported():
    """A seat taken between the plan and "yes": that one is rejected, the rest is added."""
    run("auto select course to 18 credits", [plan_call()], user_id=934)
    import psycopg
    from tests.conftest import TEST_DB
    with psycopg.connect(TEST_DB, autocommit=True) as conn:        # fill AI201-A (in the plan) to capacity
        conn.execute("UPDATE sections SET capacity = 1 WHERE section_id = 'AI201-A'")
        conn.execute("INSERT INTO enrollments (student_id, section_id) VALUES ('S003', 'AI201-A')")
    reply = run("yes", [], user_id=934)[-1].content
    assert "Registration rejected for AI201-A: this section is full." in reply
    assert reply.count("Registration confirmed:") == 4 and "You now have 15 credits" in reply



# ---------------------------------------------------------------- auto select by interests
def _amy(uid):
    return Principal(user_id=uid, role="student", name="Amy", student_id="S001")


def test_auto_select_asks_what_to_focus_on_first():
    reply = run("auto select course to 18 credits", [plan_call(interests=None)], user_id=940)[-1].content
    assert reply.startswith("You have 3 / 18 credits, so 15 credits are left. What would you like to focus on?")
    assert "hardware" in reply and '"anything"' in reply
    from app import registration_service as svc
    assert svc.get_enrollments(_amy(940))["total_credits"] == 3


def test_interest_answer_picks_matching_courses_then_yes_adds_them():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=941)
    reply = run("I want to strengthen my hardware skills", [plan_call(interests=["hardware"])],
                user_id=941)[-1].content
    assert reply.startswith("Focus: hardware. You have 3 / 18 credits. I can add 15 credits")
    assert "CS210-A Operating Systems" in reply and "CN220-A Computer Networks" in reply
    assert reply.count("- matches: hardware") == 2 and "Total after adding: 18 / 18" in reply
    done = run("yes", [], user_id=941)[-1].content
    assert done.count("Registration confirmed:") == 5 and "You now have 18 credits" in done
    from app import registration_service as svc
    ids = {s["section_id"] for s in svc.get_enrollments(_amy(941))["sections"]}
    assert {"NLP301-A", "CS210-A", "CN220-A"} <= ids                   # kept her course, added hardware ones


def test_interest_in_chinese_works_even_if_the_model_does_not_call_the_tool():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=942)
    reply = run("我想加強硬體實力", [AIMessage(content="Sure!")], user_id=942)[-1].content   # model: no tool call
    assert reply.startswith("Focus: hardware.") and "CS210-A" in reply and "CN220-A" in reply


def test_model_words_are_mapped_to_topics():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=943)
    reply = run("I like operating system stuff", [plan_call(interests=["operating system"])], user_id=943)[-1].content
    assert reply.startswith("Focus: systems.")


def test_unknown_interest_is_reported():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=944)
    reply = run("robotics please", [plan_call(interests=["robotics"])], user_id=944)[-1].content
    assert "No course is tagged robotics" in reply and 'Reply "yes"' in reply


def test_unrelated_answer_goes_back_to_the_normal_assistant():
    run("auto select course to 18 credits", [plan_call(interests=None)], user_id=945)
    msgs = run("Who teaches DB101-A?", [AIMessage(content="Not sure."),                 # interest node
                                         AIMessage(content="Dr. Lin teaches DB101-A.")], user_id=945)
    assert msgs[-1].content == "Dr. Lin teaches DB101-A."


def test_interest_given_in_the_first_message_skips_the_question():
    reply = run("auto select AI courses to 18 credits", [plan_call(interests=["ai"])], user_id=946)[-1].content
    assert reply.startswith("Focus: ai.") and "AI201-A Artificial Intelligence" in reply


def test_plan_keeps_existing_credits_and_fills_only_the_rest():
    """Item 1: Ben already has 16 credits; nothing with 2 credits fits his timetable."""
    ben = Principal(user_id=947, role="student", name="Ben", student_id="S002")
    out = graph.build_agent(ben, llm=ScriptedModel(messages=iter([plan_call(interests=None)]))).invoke(
        {"messages": [HumanMessage(content="auto select course to 18 credits")]},
        config={"configurable": {"thread_id": "t-947"}, "recursion_limit": 16})
    reply = out["messages"][-1].content
    assert reply.startswith("You have 16 / 18 credits. I cannot add anything:")


def test_show_my_schedule_works_even_with_the_wrong_tool_call():
    bad = AIMessage(content="", tool_calls=[{"name": "get_section_schedule", "args": {"section_id": []}, "id": "g1"}])
    reply = run("Show my schedule", [bad], user_id=950)[-1].content       # one model call, no retry
    assert reply.startswith("You are enrolled in:\n• NLP301-A Natural Language Processing")
    assert reply.endswith("Total: 3 / 18 credits.")
