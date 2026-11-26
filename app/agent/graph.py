"""LangGraph ReAct agent (Lecture 01 pattern: assistant node + ToolNode + tools_condition)."""
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.errors import GraphRecursionError
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from app.agent.prompts import system_prompt
from app.agent.tools import make_tools
from app.auth import Principal
from app.config import OLLAMA_BASE_URL, OLLAMA_MODEL

# Conversation memory per user (thread_id = user). In-memory: lost on server restart.
_checkpointer = InMemorySaver()
HISTORY_MESSAGES = 16      # how many recent messages the model sees


class AssistantUnavailable(RuntimeError):
    pass


def _recent(messages: list) -> list:
    """Keep the last messages, without starting on an orphan ToolMessage."""
    recent = messages[-HISTORY_MESSAGES:]
    while recent and isinstance(recent[0], ToolMessage):
        recent = recent[1:]
    return recent


def build_agent(principal: Principal):
    tools = make_tools(principal)
    model = ChatOllama(model=OLLAMA_MODEL, base_url=OLLAMA_BASE_URL, temperature=0).bind_tools(tools)
    system = SystemMessage(content=system_prompt(principal))

    def assistant(state: MessagesState):
        return {"messages": [model.invoke([system] + _recent(state["messages"]))]}

    builder = StateGraph(MessagesState)
    builder.add_node("assistant", assistant)
    builder.add_node("tools", ToolNode(tools))
    builder.add_edge(START, "assistant")
    builder.add_conditional_edges("assistant", tools_condition)
    builder.add_edge("tools", "assistant")
    return builder.compile(checkpointer=_checkpointer)


def _thread_id(principal: Principal) -> str:
    return f"user-{principal.user_id}"


def chat(principal: Principal, message: str) -> str:
    agent = build_agent(principal)
    config = {"configurable": {"thread_id": _thread_id(principal)}, "recursion_limit": 12}
    try:
        result = agent.invoke({"messages": [HumanMessage(content=message)]}, config=config)
    except GraphRecursionError:
        return "Sorry, I could not finish that request. Could you say it in a simpler way?"
    except Exception as e:  # Ollama not running, model not pulled, connection refused, ...
        if "connect" in str(e).lower() or "not found" in str(e).lower() or "refused" in str(e).lower():
            raise AssistantUnavailable(
                f"The assistant is unavailable. Is Ollama running with model {OLLAMA_MODEL}?"
            ) from e
        raise
    return result["messages"][-1].content or "Done."


def forget(principal: Principal) -> None:
    """Called on logout so the next user of the same account starts fresh."""
    _checkpointer.delete_thread(_thread_id(principal))
