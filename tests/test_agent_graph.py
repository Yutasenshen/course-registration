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
