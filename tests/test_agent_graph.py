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
