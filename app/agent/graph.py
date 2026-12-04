"""LangGraph ReAct agent (Lecture 01 pattern: assistant node + ToolNode + tools_condition)
plus one deterministic check node:

    START -> assistant --tool calls--> tools --write tools--------> confirm -> END  (fixed reply, no LLM)
                                             --read tools, all ok---> answer  -> END  (fixed reply, no LLM)
                                             --a read tool failed---> assistant       (sees the error, may retry)
    START -> direct_choice -> tools -> confirm   when the user answers our numbered "which one?" with "2" or "Yao"
    START -> direct_plan   -> tools -> confirm   when the user answers "yes" to the plan from plan_courses
    START -> interest -> tools -> answer         answer to "what would you like to focus on?" (plan_courses only)
    START -> direct_add -> tools -> confirm      "Add Operating Systems" / "Add CS3009301": one course named
                                                  (several sections -> the numbered question)
    START -> direct_schedule -> tools -> answer  "Show my schedule" (list_my_enrollments, no model)
                       --final answer--> verify --problem (first time)--> assistant
                                                --problem again---------> fixed "no change" reply -> END
                                                --OK--------------------> END

verify catches the lies a 3B model tells most often:
  1. invented IDs ("CS3009305" for CS3009301): every ID is checked against the database;
  2. "You have added CS3009301" when add_course was never called this turn;
  3. invented times / seats ("R6,R7 or 14:00-17:00, 1/30 seats" that no tool returned): sent back once,
     then a fixed "could not confirm" reply. (Read-tool results never reach the model now, so this
     only matters for answers written without a tool or after a failed tool call.)
After add/drop/grade, `confirm` states the database result in fixed words (replies.py), and after
search / catalog / schedule / roster tools `answer` lists the tool result in fixed words: in bench runs
the 3B model invented times and seats, or called search results "your schedule", when it phrased
those answers itself. The model still reads the question and chooses the tool and its arguments.
"""
import json
import re

import httpx
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from ollama import ResponseError

from app import registration_service as svc
from app.agent.guards import (add_request_target, is_schedule_request, pending_choice, pending_interest_question,
                               plan_confirmed, recent_user_texts, resolve_choice, sections_named)
from app.agent.interests import ANY, extract_interests, normalize
from app.agent.prompts import system_prompt
from app.agent.replies import WRITE_TOOLS, read_reply, reply_for
from app.agent.tools import make_tools
from app.auth import Principal
from app.config import OLLAMA_BASE_URL, OLLAMA_KEEP_ALIVE, OLLAMA_MODEL, OLLAMA_NUM_PREDICT

# Conversation memory per user (thread_id = user). In-memory: lost on server restart.
_checkpointer = InMemorySaver()
HISTORY_TURNS = 6          # how many earlier turns (question + final answer) the model sees
ID_RE = re.compile(r"\b[A-Z]{2}[0-9G]\d{2}[0-9A-Z](?:[0357]\d{2})?\b")   # course CS3009, section CS3009301
CHECK_NAME = "id_check"   # marks the correction message so it is sent at most once per turn
# "You have added ...", "has been dropped", "successfully enrolled", "added ... to your schedule"
CLAIM_RE = re.compile(
    r"\b(have|has|'ve|been|successfully|now)\s+(been\s+)?(added|enrolled|registered|dropped|removed|withdrawn)\b"
    r"|\b(added|dropped|removed)\b[^.\n]*\b(to|from) your\b"
    r"|\bgrade\b[^.\n]*\b(saved|updated|set to|changed)\b",
    re.IGNORECASE,
)
NO_CHANGE_REPLY = ("Sorry, I did not make any change. Tell me the course code (for example CS3009301) "
                   "and I will try again, or use the Add / Drop buttons.")
# Times ("9:00", "14:00") and seat counts ("1/30 seats", "seats 1/40") in an answer must come
# from a tool result: Llama 3.2 3B was seen inventing "Thu 14:00-17:00, 1/30 seats" for SE230-A.
TIME_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
SLOT_RE = re.compile(r"\b[MTWRFSU](?:10|[0-9])\b")     # NTUST class periods: W6, R10 (A-D: too many English words)
SEATS_RE = re.compile(r"\b(\d+)\s*/\s*(\d+)(?=\s*(?:seats?|places?)\b)|\bseats?\W{0,3}(\d+)\s*/\s*(\d+)",
                      re.IGNORECASE)
UNSURE_REPLY = ("Sorry, I could not confirm those details. Ask me about one course code "
                "(for example CS3009301), or use the course search on this page.")


class AssistantUnavailable(RuntimeError):
    pass


def _is_user_turn_start(m) -> bool:
    return isinstance(m, HumanMessage) and m.name != CHECK_NAME


def _context(messages: list) -> list:
    """What the model sees: earlier turns shortened to "user question + final answer",
    the current turn complete.

    Old tool calls and tool results are dropped: on a CPU they made every turn re-read
    hundreds of tokens (the main cost measured with scripts/bench_chat.py), and the
    3B model sometimes mixed them up with the current request. The guardrails still
    see the full state (InjectedState / verify), only the model's input is shortened.
    """
    starts = [i for i, m in enumerate(messages) if _is_user_turn_start(m)]
    if not starts:
        return list(messages)
    current = messages[starts[-1]:]                     # this turn, unchanged (tool pairs intact)
    earlier = []
    for begin, end in zip(starts[:-1], starts[1:]):
        turn = messages[begin:end]
        answers = [m for m in turn if isinstance(m, AIMessage) and not m.tool_calls and m.content]
        earlier.append(turn[0])                         # the user's question
        if answers:
            earlier.append(AIMessage(content=answers[-1].content))   # only the final reply
    return earlier[-2 * HISTORY_TURNS:] + current


def unknown_ids(text: str) -> list[str]:
    """IDs that look like course/section IDs but do not exist in the database."""
    found = set(ID_RE.findall(text or ""))
    return sorted(found - svc.known_ids()) if found else []


def _times(text: str) -> set[str]:
    """Clock times (14:00) and NTUST class periods (W6) in a text."""
    return {f"{int(h):02d}:{m}" for h, m in TIME_RE.findall(text or "")} | set(SLOT_RE.findall(text or ""))


def _seats(text: str) -> set[str]:
    found = set()
    for a, b, c, d in SEATS_RE.findall(text or ""):
        found.add(f"{a or c}/{b or d}")
    return found


def unsupported_facts(text: str, messages: list) -> list[str]:
    """Times and seat counts in the answer that no tool result (and no user message) contains."""
    times, seats = _times(text), _seats(text)
    if not times and not seats:
        return []
    sources = " ".join(
        m.content for m in messages
        if isinstance(m, (ToolMessage, HumanMessage)) and m.name != CHECK_NAME and isinstance(m.content, str)
    )
    known_seats = {s.replace(" ", "") for s in re.findall(r"\d+\s*/\s*\d+", sources)}
    return sorted(times - _times(sources)) + sorted(seats - known_seats)


def _this_turn(messages: list) -> list:
    """Messages after the user's latest real message."""
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if isinstance(m, HumanMessage) and m.name != CHECK_NAME:
            return messages[i + 1:]
    return messages


def claims_unmade_change(text: str, messages: list) -> bool:
    """The answer says something was added/dropped/graded, but no write tool ran this turn."""
    if not CLAIM_RE.search(text or ""):
        return False
    return not any(isinstance(m, ToolMessage) and m.name in WRITE_TOOLS for m in _this_turn(messages))


def _already_checked(messages: list) -> bool:
    """True if a correction was already sent since the user's latest real message."""
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            if m.name == CHECK_NAME:
                return True
            return False
    return False


def verify(state: MessagesState):
    messages = state["messages"]
    text = messages[-1].content if isinstance(messages[-1].content, str) else ""
    problems = []
    bad = unknown_ids(text)
    if bad:
        problems.append(f"these IDs do not exist: {', '.join(bad)}. Use section IDs exactly as they "
                        "appear in tool results")
    claimed = claims_unmade_change(text, messages)
    if claimed:
        problems.append("you said something was added, dropped or graded, but you did not call "
                        "add_course, drop_course or set_grade in this turn, so NOTHING changed. "
                        "If the user asked for a change, call the tool now (search_courses first if needed)")
    invented = unsupported_facts(text, messages)
    if invented:
        problems.append(f"these times / seat numbers are not in any tool result: {', '.join(invented)}. "
                        "Only state times and seats exactly as a tool returned them; leave out any that "
                        "no tool returned")
    if not problems:
        return {}
    if _already_checked(messages):
        # Second failure in one turn: never show a false answer.
        # Wrong IDs or a false claim -> "nothing changed"; only unconfirmed times/seats -> "could not confirm".
        reply = UNSURE_REPLY if (invented and not bad and not claimed) else NO_CHANGE_REPLY
        return {"messages": [AIMessage(content=reply)]}
    note = "Check failed: " + "; ".join(problems) + ". Do not mention this check to the user."
    return {"messages": [HumanMessage(content=note, name=CHECK_NAME)]}


def _after_verify(state: MessagesState) -> str:
    last = state["messages"][-1]
    return "assistant" if isinstance(last, HumanMessage) and last.name == CHECK_NAME else END


def _last_tool_step(messages: list) -> list:
    """ToolMessages produced by the most recent tools step."""
    step = []
    for m in reversed(messages):
        if not isinstance(m, ToolMessage):
            break
        step.append(m)
    return list(reversed(step))


def _after_tools(state: MessagesState) -> str:
    step = _last_tool_step(state["messages"])
    if any(m.name in WRITE_TOOLS for m in step):
        return "confirm"
    if read_reply(step) is not None:
        return "answer"          # read results are shown in fixed words; no second model call
    return "assistant"           # a tool failed: the model sees the error and may retry


def _blocked(m) -> bool:
    try:
        r = json.loads(m.content) if isinstance(m.content, str) else m.content
    except json.JSONDecodeError:
        return False
    return isinstance(r, dict) and r.get("code") == "NOT_REQUESTED"


def confirm(state: MessagesState):
    step = _last_tool_step(state["messages"])
    writes = [m for m in step if m.name in WRITE_TOOLS]
    reads = [m for m in step if m.name not in WRITE_TOOLS]
    if reads and all(_blocked(m) for m in writes):
        # e.g. "pick courses for me": suggest_courses + an unrequested add_course in one step.
        # Nothing was written, so show the read result rather than "I did not add anything".
        shown = read_reply(reads)
        if shown:
            return {"messages": [AIMessage(content=shown)]}
    return {"messages": [AIMessage(content=reply_for(writes))]}


DIRECT_CALL_ID = "direct-choice"


def _chosen_section(messages: list) -> str | None:
    """After the numbered "which one?", the user's reply "2" / "Yao" / "CS3009302 please" -> 'CS3009302'."""
    texts = recent_user_texts(messages, 1)
    options = pending_choice(messages)
    return resolve_choice(texts[0], options) if texts and options else None


def build_agent(principal: Principal, llm=None):
    """llm: any LangChain chat model; defaults to Ollama. Tests pass a scripted fake model."""
    tools = make_tools(principal)
    llm = llm or ChatOllama(model=OLLAMA_MODEL, base_url=OLLAMA_BASE_URL, temperature=0,
                            keep_alive=OLLAMA_KEEP_ALIVE, num_predict=OLLAMA_NUM_PREDICT)
    model = llm.bind_tools(tools)
    system = SystemMessage(content=system_prompt(principal))

    def assistant(state: MessagesState):
        return {"messages": [model.invoke([system] + _context(state["messages"]))]}

    def route_start(state: MessagesState) -> str:
        if principal.role == "student" and _chosen_section(state["messages"]):
            return "direct_choice"
        if principal.role == "student" and plan_confirmed(state["messages"]):
            return "direct_plan"
        if principal.role == "student" and pending_interest_question(state["messages"]):
            return "interest"
        if principal.role == "student" and _named_add(state["messages"]):
            return "direct_add"
        texts = recent_user_texts(state["messages"], 1)
        if principal.role == "student" and texts and is_schedule_request(texts[0]):
            return "direct_schedule"
        return "assistant"

    def direct_schedule(state: MessagesState):
        """Seen with Llama 3.2 3B: get_section_schedule(section_id="list_my_enrollments"), then
        "You don't have any enrolled courses" for a student with courses. The schedule needs no model."""
        call = {"name": "list_my_enrollments", "args": {}, "id": "direct-schedule", "type": "tool_call"}
        return {"messages": [AIMessage(content="", tool_calls=[call], name="direct_schedule")]}

    def _named_add(messages: list) -> str | None:
        """'Add <one course>' -> the section to pass to add_course (one the student may take if possible)."""
        texts = recent_user_texts(messages, 1)
        target = add_request_target(texts[0]) if texts else None
        if not target:
            return None
        rows = sections_named(target)
        if not rows:
            return None
        if len(rows) == 1:
            return rows[0]["section_id"]
        allowed = [r for r in rows if svc.can_take(principal, r)]
        return (allowed or rows)[0]["section_id"]

    def direct_add(state: MessagesState):
        """The user named one course: call add_course without the model. add_course still runs every check;
        several sections -> its guard asks the numbered "which one?" question."""
        call = {"name": "add_course", "args": {"section_id": _named_add(state["messages"])},
                "id": "direct-add", "type": "tool_call"}
        return {"messages": [AIMessage(content="", tool_calls=[call], name="direct_add")]}

    plan_tools = [t for t in tools if t.name == "plan_courses"]
    plan_only = llm.bind_tools(plan_tools) if plan_tools else None
    interest_system = SystemMessage(content=system.content + (
        "\nThe user is now answering what they want to focus on for auto-select. Call plan_courses with "
        "their interests as short English topic words (for example [\"hardware\"] or [\"ai\", \"math\"]; "
        "[\"any\"] if they have no preference)."))

    def interest(state: MessagesState):
        """Answer to "what would you like to focus on?": the model turns it into topic words (it may only
        call plan_courses here); the keyword list in interests.py is the safety net. No usable answer
        (e.g. an unrelated question) -> nothing is added and the normal assistant takes over."""
        messages = state["messages"]
        text = recent_user_texts(messages, 1)[0]
        reply, from_model = None, []
        try:
            reply = plan_only.invoke([interest_system] + _context(messages))
            for tc in reply.tool_calls or []:
                if tc["name"] == "plan_courses":
                    from_model = normalize(tc["args"].get("interests"))
        except Exception:                                   # model down / bad tool arguments
            reply = None
        found = normalize(from_model + extract_interests(text))
        if not found:
            return {}
        call = {"name": "plan_courses", "args": {"interests": found}, "id": "interest-plan", "type": "tool_call"}
        meta = getattr(reply, "response_metadata", None) or {}
        return {"messages": [AIMessage(content="", tool_calls=[call], name="interest", response_metadata=meta)]}

    def after_interest(state: MessagesState) -> str:
        last = state["messages"][-1]
        return "tools" if isinstance(last, AIMessage) and last.tool_calls else "assistant"

    def direct_plan(state: MessagesState):
        """The user said "yes" to the plan we proposed last turn: add each section of it, no model.
        Every add_course call still runs all checks (guards + registration_service, one at a time)."""
        calls = [{"name": "add_course", "args": {"section_id": sec}, "id": f"direct-plan-{i}", "type": "tool_call"}
                 for i, sec in enumerate(plan_confirmed(state["messages"]))]
        return {"messages": [AIMessage(content="", tool_calls=calls, name="direct_plan")]}

    def direct_choice(state: MessagesState):
        """The answer to our own "which one?" question is unambiguous: call add_course without the model.
        add_course still runs every check (guards + registration_service), exactly as for the model."""
        sec = _chosen_section(state["messages"])
        call = {"name": "add_course", "args": {"section_id": sec}, "id": DIRECT_CALL_ID, "type": "tool_call"}
        return {"messages": [AIMessage(content="", tool_calls=[call], name="direct_choice")]}

    builder = StateGraph(MessagesState)
    builder.add_node("assistant", assistant)
    builder.add_node("tools", ToolNode(tools))
    builder.add_node("direct_choice", direct_choice)
    builder.add_node("direct_plan", direct_plan)
    builder.add_node("interest", interest)
    builder.add_node("direct_add", direct_add)
    builder.add_node("direct_schedule", direct_schedule)
    builder.add_conditional_edges(START, route_start, ["assistant", "direct_choice", "direct_plan", "interest",
                                                      "direct_add", "direct_schedule"])
    builder.add_edge("direct_add", "tools")
    builder.add_edge("direct_schedule", "tools")
    builder.add_conditional_edges("interest", after_interest, ["tools", "assistant"])
    builder.add_edge("direct_choice", "tools")
    builder.add_edge("direct_plan", "tools")
    builder.add_node("verify", verify)
    builder.add_node("confirm", confirm)

    def answer(state: MessagesState):
        step = _last_tool_step(state["messages"])
        return {"messages": [AIMessage(content=read_reply(step, student=principal.role == "student"))]}

    builder.add_node("answer", answer)
    builder.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: "verify"})
    builder.add_conditional_edges("tools", _after_tools, ["assistant", "confirm", "answer"])
    builder.add_edge("confirm", END)
    builder.add_edge("answer", END)
    builder.add_conditional_edges("verify", _after_verify, ["assistant", END])
    return builder.compile(checkpointer=_checkpointer)


def _thread_id(principal: Principal) -> str:
    return f"user-{principal.user_id}"


def chat(principal: Principal, message: str) -> str:
    agent = build_agent(principal)
    config = {"configurable": {"thread_id": _thread_id(principal)}, "recursion_limit": 16}
    try:
        result = agent.invoke({"messages": [HumanMessage(content=message)]}, config=config)
    except GraphRecursionError:
        return "Sorry, I could not finish that request. Could you say it in a simpler way?"
    except (httpx.ConnectError, httpx.ConnectTimeout, ConnectionError) as e:
        # Checked by type, not message text: Windows prints this error in the local language.
        raise AssistantUnavailable(
            f"The assistant is unavailable: cannot reach Ollama at {OLLAMA_BASE_URL}. Is Ollama running?"
        ) from e
    except ResponseError as e:
        if getattr(e, "status_code", None) == 404:
            raise AssistantUnavailable(
                f"The model {OLLAMA_MODEL} is not installed. Run: ollama pull {OLLAMA_MODEL}"
            ) from e
        raise
    return result["messages"][-1].content or "Done."


def forget(principal: Principal) -> None:
    """Called on logout so the next user of the same account starts fresh."""
    _checkpointer.delete_thread(_thread_id(principal))
