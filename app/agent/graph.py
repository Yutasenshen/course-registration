"""LangGraph ReAct agent (Lecture 01 pattern: assistant node + ToolNode + tools_condition)
plus one deterministic check node:

    START -> assistant --tool calls--> tools --read tools--> assistant
                                             --write tools-> confirm -> END   (fixed reply, no LLM)
                       --final answer--> check_ids --unknown IDs (once)--> assistant
                                                   --all IDs real-------> END

Small models sometimes invent course IDs (e.g. "SE201-A" for SE230-A). check_ids
compares every ID in the answer with the database and sends the answer back once.
After add/drop/grade, `confirm` states the database result in fixed words (replies.py).
"""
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
from app.agent.prompts import system_prompt
from app.agent.replies import WRITE_TOOLS, reply_for
from app.agent.tools import make_tools
from app.auth import Principal
from app.config import OLLAMA_BASE_URL, OLLAMA_MODEL

# Conversation memory per user (thread_id = user). In-memory: lost on server restart.
_checkpointer = InMemorySaver()
HISTORY_MESSAGES = 16      # how many recent messages the model sees
ID_RE = re.compile(r"\b[A-Z]{2,5}\d{3}(?:-[A-Z])?\b")   # DB101, DB101-A, STAT201-B
CHECK_NAME = "id_check"   # marks the correction message so it is sent at most once per turn


class AssistantUnavailable(RuntimeError):
    pass


def _recent(messages: list) -> list:
    """Keep the last messages, without starting on an orphan ToolMessage."""
    recent = messages[-HISTORY_MESSAGES:]
    while recent and isinstance(recent[0], ToolMessage):
        recent = recent[1:]
    return recent


def unknown_ids(text: str) -> list[str]:
    """IDs that look like course/section IDs but do not exist in the database."""
    found = set(ID_RE.findall(text or ""))
    return sorted(found - svc.known_ids()) if found else []


def _already_checked(messages: list) -> bool:
    """True if a correction was already sent since the user's latest real message."""
    for m in reversed(messages):
        if isinstance(m, HumanMessage):
            if m.name == CHECK_NAME:
                return True
            return False
    return False


def check_ids(state: MessagesState):
    answer = state["messages"][-1]
    bad = unknown_ids(answer.content if isinstance(answer.content, str) else "")
    if not bad or _already_checked(state["messages"]):
        return {}
    note = (f"Check failed: these IDs do not exist: {', '.join(bad)}. "
            "Rewrite your answer using section IDs exactly as they appear in the tool results "
            "(call a tool again if you need them). Do not mention this check.")
    return {"messages": [HumanMessage(content=note, name=CHECK_NAME)]}


def _after_check(state: MessagesState) -> str:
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
    return "confirm" if any(m.name in WRITE_TOOLS for m in _last_tool_step(state["messages"])) else "assistant"


def confirm(state: MessagesState):
    writes = [m for m in _last_tool_step(state["messages"]) if m.name in WRITE_TOOLS]
    return {"messages": [AIMessage(content=reply_for(writes))]}


def build_agent(principal: Principal, llm=None):
    """llm: any LangChain chat model; defaults to Ollama. Tests pass a scripted fake model."""
    tools = make_tools(principal)
    llm = llm or ChatOllama(model=OLLAMA_MODEL, base_url=OLLAMA_BASE_URL, temperature=0)
    model = llm.bind_tools(tools)
    system = SystemMessage(content=system_prompt(principal))

    def assistant(state: MessagesState):
        return {"messages": [model.invoke([system] + _recent(state["messages"]))]}

    builder = StateGraph(MessagesState)
    builder.add_node("assistant", assistant)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "assistant")
    builder.add_node("check_ids", check_ids)
    builder.add_node("confirm", confirm)
    builder.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: "check_ids"})
    builder.add_conditional_edges("tools", _after_tools, ["assistant", "confirm"])
    builder.add_edge("confirm", END)
    builder.add_conditional_edges("check_ids", _after_check, ["assistant", END])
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
