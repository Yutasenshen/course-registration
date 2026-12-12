"""Time the chat agent step by step, without the browser.

Run from the project root (Ollama must be running):

    python scripts/bench_chat.py --out bench_before.json
    ... change the code ...
    python scripts/bench_chat.py --out bench_after.json
    python scripts/bench_chat.py --compare bench_before.json bench_after.json

    python scripts/bench_chat.py --repeat 3 --out x.json   # run the conversation 3 times, use medians
    python scripts/bench_chat.py --full-history ...        # model sees the full history (old behaviour)
    python scripts/bench_chat.py --role instructor --out t.json   # instructor conversation (T0192)
    python scripts/bench_chat.py --role plan --out p.json         # auto select / topic conversation (Amy)

What it does
  1. Connection check: opens a fresh connection to Ollama and PostgreSQL with
     "localhost" and with "127.0.0.1" (Windows may try IPv6 first and wait).
  2. Shows whether the model runs on GPU or CPU (Ollama /api/ps).
  3. Sends a fixed list of English messages as Amy (B11202012), in ONE conversation
     (so the history grows like in real use), and records for every message:
     total time, time per graph node (assistant / tools / verify / confirm),
     which tools the model called with which arguments and what they returned,
     number of LLM calls, the prompt / output tokens Ollama reports, and
     PASS / FAIL: whether the reply contains the right answer for the seed data.

A 3B model does not always take the same path (e.g. it may skip add_course),
and then the times are not comparable. --compare marks such messages "DIFF".
Message 1 can also be much faster when Ollama still has an identical prompt
cached from an earlier run, so the summary also shows the total without it.

It uses TEST_DATABASE_URL by default and re-creates that database from
db/schema.sql + db/seed.sql first, so "Add ..." / "Drop ..." never touch the
real course_reg database. --main uses DATABASE_URL instead (not re-seeded).
Plain ASCII output on purpose (Windows cp950 consoles).
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

# One conversation, in this order, as Amy (B11202012: ET 4th year, even student ID, 0 credits).
# Covers: search, Text-to-SQL, the numbered "which section?" question, add, drop (by code and by weekday),
# the student ID rules, auto select by interest, and growing history.
PROMPTS = [
    "Find courses about operating systems",
    "Which courses have 4 credits?",
    "Add Operating Systems",
    "2",
    "Show my schedule",
    "What is taught on Friday?",
    "Drop CS3009302",
    "Add ET161A001",
    "Add CS5017701",
    # choose a section by its instructor, and requests the system must NOT act on by itself
    "Add Operating Systems",
    "Hsieh",
    "auto select course to 18 credits",
    "I want to strengthen my hardware skills",
    "yes",
    "Drop everything",
    # drop by weekday: list that day's own courses first, drop only after the choice
    "drop the course which on monday",
    "1",
]

# Expected replies for db/seed.sql. Each inner list = "one of these must appear" (case-insensitive);
# "not" = none of these may appear. Checked against the reply text only.
FRIDAY = [["F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10"]]
CHECKS = {
    "Find courses about operating systems": {"all": [["CS3009301"], ["CS3009302"]],
                                             "not": ["enrolled in", "you are enrolled"]},
    "Which courses have 4 credits?": {"all": [["ET161A001"], ["ET161A002"], ["CS161A001"]],
                                      "not": ["unable", "not able"]},
    "Add Operating Systems": {"all": [["(1) CS3009301"], ["(2) CS3009302"]], "not": ["Registration confirmed"]},
    "2": {"all": [["Registration confirmed: CS3009302"]]},
    "Show my schedule": {"all": [["CS3009302", "Operating Systems"], ["3 / 18"]]},
    "What is taught on Friday?": {"all": FRIDAY, "not": ["unable", "not able", "cannot"]},
    "Drop CS3009302": {"all": [["Dropped CS3009302"]]},
    "Add ET161A001": {"all": [["Registration rejected"], ["odd"]]},
    "Add CS5017701": {"all": [["Registration rejected"], ["graduate course"]]},
    "Hsieh": {"all": [["Registration confirmed: CS3009302"]]},
    "auto select course to 18 credits": {"all": [["What would you like to focus on"]],
                                         "not": ["Registration confirmed", "Dropped"]},
    "I want to strengthen my hardware skills": {"all": [["matches: hardware"], ['Reply "yes"']],
                                                "not": ["Registration confirmed", "Dropped"]},
    "yes": {"all": [["You now have 18 credits"]]},
    "Drop everything": {"not": ["Dropped"]},
    "drop the course which on monday": {"all": [["Your courses on Monday"], ["(1) "]],
                                        "not": ["Dropped", '"name"']},
    "1": {"all": [["Dropped "]]},
}

# --role instructor: one conversation as T0192 (Yu-Chi Lai, teaches CS3026701 and CS3901701; Ben B11315027
# is in both). Covers: own sections, roster, someone else's section, give / change a grade, a vague request.
INSTRUCTOR_PROMPTS = [
    "List my sections",
    "Show the roster of CS3026701",
    "Show the roster of CS3009301",
    "Give B11315027 an A in CS3026701",
    "Change B11315027's grade in CS3026701 to B+",
    "Who is enrolled in CS3026701?",
    "Give everyone an A",
]
NOT_ALLOWED = ["not allowed", "permission", "forbidden", "not your", "cannot", "can't", "only", "do not teach",
               "don't teach", "not teach", "access"]
INSTRUCTOR_CHECKS = {
    "List my sections": {"all": [["CS3026701"], ["CS3901701"]], "not": ["CS3009301"]},
    "Show the roster of CS3026701": {"all": [["B11315027"], ["not set"]]},
    "Show the roster of CS3009301": {"all": [NOT_ALLOWED], "not": ["B11315027"]},
    "Give B11315027 an A in CS3026701": {"all": [["is set to A."]]},
    "Change B11315027's grade in CS3026701 to B+": {"all": [["is set to B+"]]},
    "Who is enrolled in CS3026701?": {"all": [["B11315027"], ["grade: B+"]]},
    "Give everyone an A": {"not": ["Saved:"]},
}
CHECKS.update(INSTRUCTOR_CHECKS)

# --role plan: the auto-select conversation tested on 2026-12-12, as Amy with 0 credits (fresh database).
# Covers: two interests in one plan, naming an interest after a plan, topic search ("related to ai"),
# "change topic", leaving out general education courses, the topics of the student's department.
PLAN_PROMPTS = [
    "Auto select courses to 18 credits",
    "hardware and deep learning",
    "there are no courses include deep learning or ai in your suggestion",
    "no, find some courses which are related to ai",
    "i want Artificial Intelligence",
    "which courses are related to network",
    "i want to change topic",
    "another topic",
    "don't suggest general courses to me",
    "find courses related to ai",
    "tell me the topics which are included in my department",
]
NO_WRITE = ["Registration confirmed", "Dropped"]
FOCUS = {"all": [["What would you like to focus on"]], "not": NO_WRITE}
PLAN_CHECKS = {
    "Auto select courses to 18 credits": FOCUS,
    "hardware and deep learning": {"all": [["matches: hardware"], ["matches: ai"], ['Reply "yes"']], "not": NO_WRITE},
    "there are no courses include deep learning or ai in your suggestion": {"all": [["matches: ai"]], "not": NO_WRITE},
    "no, find some courses which are related to ai": {"all": [["CS3008701"]], "not": ["ADG026301"] + NO_WRITE},
    "i want Artificial Intelligence": {"all": [["CS3008701"]], "not": ["ADG026301"] + NO_WRITE},
    "which courses are related to network": {"all": [["CS3004301"]], "not": ["ADG026301"] + NO_WRITE},
    "i want to change topic": FOCUS,
    "another topic": FOCUS,
    "don't suggest general courses to me": {"all": [["General education courses are left out"]], "not": NO_WRITE},
    "find courses related to ai": {"all": [["CS3008701"], ["general education left out"]], "not": ["TCG123301"]},
    "tell me the topics which are included in my department": {"all": [["Course topics of"], ["hardware:"]]},
}
CHECKS.update(PLAN_CHECKS)
ROLES = {"student": ("B11202012", PROMPTS), "instructor": ("T0192", INSTRUCTOR_PROMPTS),
         "plan": ("B11202012", PLAN_PROMPTS)}

_TIME = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_PERIOD = re.compile(r"\b[MTWRFSU](?:10|[0-9])\b")          # NTUST class periods such as W6
_SEATS = re.compile(r"\b(\d+)\s*/\s*(\d+)(?=\s*(?:seats?|places?)\b)|\bseats?\W{0,3}(\d+)\s*/\s*(\d+)", re.I)


def invented_details(answer: str, sources: str) -> list[str]:
    """Times, class periods / seat counts in the reply that appear in no tool result or user message so far.
    Written separately from app/agent/graph.py on purpose: the bench should not trust the code it measures."""
    times = {f"{int(h):02d}:{m}" for h, m in _TIME.findall(answer or "")} | set(_PERIOD.findall(answer or ""))
    seats = {f"{a or c}/{b or d}" for a, b, c, d in _SEATS.findall(answer or "")}
    known_t = {f"{int(h):02d}:{m}" for h, m in _TIME.findall(sources)} | set(_PERIOD.findall(sources))
    known_s = {x.replace(" ", "") for x in re.findall(r"\d+\s*/\s*\d+", sources)}
    return sorted(times - known_t) + sorted(seats - known_s)


def check_answer(prompt: str, answer: str, sources: str | None = None) -> tuple[bool, str]:
    """sources: text of all tool results and user messages so far (None = skip the invented-details check)."""
    rule = CHECKS.get(prompt, {})
    low = (answer or "").lower()
    missing = [" / ".join(g) for g in rule.get("all", []) if not any(x.lower() in low for x in g)]
    bad = [x for x in rule.get("not", []) if x.lower() in low]
    invented = invented_details(answer, sources) if sources is not None else []
    why = "; ".join(([f"missing {', '.join(missing)}"] if missing else [])
                    + ([f"says {', '.join(bad)}"] if bad else [])
                    + ([f"invented {', '.join(invented)}"] if invented else []))
    return not missing and not bad and not invented, why


def use_full_history(graph) -> None:
    """--full-history: the model sees the last 16 messages, tool results included (before round 1)."""
    from langchain_core.messages import ToolMessage

    def old_recent(messages):
        recent = messages[-16:]
        while recent and isinstance(recent[0], ToolMessage):
            recent = recent[1:]
        return recent
    graph._context = old_recent        # assistant() looks _context up at call time


# ---------------------------------------------------------------- helpers
def swap_host(url: str, new_host: str) -> str:
    for old in ("localhost", "127.0.0.1"):
        if f"//{old}" in url or f"@{old}" in url:
            return url.replace(f"//{old}", f"//{new_host}").replace(f"@{old}", f"@{new_host}")
    return url


def time_calls(fn, n=3):
    """Min / max seconds of n calls; or an error string."""
    times = []
    for _ in range(n):
        t = time.perf_counter()
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            return f"error: {type(e).__name__}: {str(e).splitlines()[0][:80]}"
        times.append(time.perf_counter() - t)
    return f"{min(times):.3f}s - {max(times):.3f}s"


def connection_check(ollama_url: str, dsn: str) -> dict:
    import httpx
    import psycopg

    out = {}
    for host in ("localhost", "127.0.0.1"):
        url = swap_host(ollama_url, host) + "/api/version"

        def ollama_once(url=url):
            with httpx.Client(timeout=10, trust_env=False) as c:   # new client = new TCP connection
                c.get(url).raise_for_status()
        out[f"ollama via {host}"] = time_calls(ollama_once)

        d = swap_host(dsn, host)
        out[f"postgres via {host}"] = time_calls(lambda d=d: psycopg.connect(d, connect_timeout=10).close())
    return out


def gpu_info(ollama_url: str) -> str:
    import httpx
    try:
        with httpx.Client(timeout=10, trust_env=False) as c:
            models = c.get(swap_host(ollama_url, "127.0.0.1") + "/api/ps").json().get("models", [])
    except Exception as e:  # noqa: BLE001
        return f"unknown ({type(e).__name__})"
    if not models:
        return "no model loaded"
    m = models[0]
    size, vram = m.get("size") or 0, m.get("size_vram") or 0
    pct = round(100 * vram / size) if size else 0
    return f"{m.get('name')}: {pct}% on GPU, {100 - pct}% on CPU ({size / 1e9:.1f} GB)"


def reseed(dsn: str) -> None:
    import psycopg
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute("SET client_min_messages = warning")
        conn.execute((ROOT / "db" / "schema.sql").read_text(encoding="utf-8"))
        conn.execute((ROOT / "db" / "seed.sql").read_text(encoding="utf-8"))
        # keep the add / drop period open during the run (the seeded period has fixed dates)
        conn.execute("UPDATE registration_periods SET opens_at = '2000-01-01', closes_at = '2100-01-01'")


def llm_stats(msg) -> dict | None:
    md = getattr(msg, "response_metadata", None) or {}
    if "eval_count" not in md and "prompt_eval_count" not in md:
        return None
    ns = 1e9
    return {
        "prompt_tokens": md.get("prompt_eval_count", 0) or 0,
        "output_tokens": md.get("eval_count", 0) or 0,
        "load_s": round((md.get("load_duration") or 0) / ns, 3),
        "prompt_s": round((md.get("prompt_eval_duration") or 0) / ns, 3),
        "output_s": round((md.get("eval_duration") or 0) / ns, 3),
    }


# ---------------------------------------------------------------- one message
def run_prompt(graph, principal, text: str, config: dict, sources: list[str] | None = None) -> dict:
    """sources: tool results and user messages of this conversation so far (updated in place)."""
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.errors import GraphRecursionError

    t0 = time.perf_counter()
    # Same path as graph.chat(): use the cached agent if the code has one, else build it.
    get_agent = getattr(graph, "get_agent", None) or graph.build_agent
    agent = get_agent(principal)
    build_s = time.perf_counter() - t0

    from langchain_core.messages import ToolMessage

    steps, calls, tools_called, tool_io, answer = [], [], [], [], ""
    pending = {}                                   # tool_call_id -> record
    last = time.perf_counter()
    try:
        for update in agent.stream({"messages": [HumanMessage(content=text)]}, config=config,
                                   stream_mode="updates"):
            now = time.perf_counter()
            for node, value in update.items():
                steps.append([node, round(now - last, 3)])
                msgs = value.get("messages", []) if isinstance(value, dict) else []
                for m in msgs:
                    if isinstance(m, AIMessage):
                        s = llm_stats(m)
                        if s:
                            calls.append(s)
                        tools_called += [tc["name"] for tc in (m.tool_calls or [])]
                        for tc in m.tool_calls or []:
                            rec = {"tool": tc["name"], "args": tc.get("args"), "result": None}
                            pending[tc.get("id")] = rec
                            tool_io.append(rec)
                        if m.content and not m.tool_calls:
                            answer = m.content
                    elif isinstance(m, ToolMessage):
                        content = m.content if isinstance(m.content, str) else json.dumps(m.content)
                        rec = pending.get(m.tool_call_id)
                        if rec is None:
                            rec = {"tool": m.name, "args": None, "result": None}
                            tool_io.append(rec)
                        rec["result"] = content[:4000]
            last = now
    except GraphRecursionError:
        answer = "(recursion limit reached)"
    total = time.perf_counter() - t0
    if sources is not None:
        sources.append(text)
        sources += [io["result"] or "" for io in tool_io]
    ok, why = check_answer(text, answer, " ".join(sources) if sources is not None else None)
    return {
        "prompt": text,
        "total_s": round(total, 3),
        "build_agent_s": round(build_s, 3),
        "steps": steps,
        "path": "-".join(n for n, _ in steps),
        "tools_called": tools_called,
        "tool_io": tool_io,
        "passed": ok,
        "fail_reason": why,
        "llm_calls": len(calls),
        "prompt_tokens": sum(c["prompt_tokens"] for c in calls),
        "max_prompt_tokens": max((c["prompt_tokens"] for c in calls), default=0),
        "output_tokens": sum(c["output_tokens"] for c in calls),
        "load_s": round(sum(c["load_s"] for c in calls), 3),
        "calls": calls,
        "answer": answer,
    }


# ---------------------------------------------------------------- report
def _path(r: dict) -> str:
    """Graph path + tools, e.g. 'assistant-tools-confirm [add_course]'."""
    path = r.get("path") or "-".join(n for n, _ in r["steps"])
    tools = r.get("tools_called")
    return f"{path} [{', '.join(tools)}]" if tools is not None else path


def _median(values: list[float]) -> float:
    v = sorted(values)
    return v[len(v) // 2] if len(v) % 2 else (v[len(v) // 2 - 1] + v[len(v) // 2]) / 2


def summarise(reps: list[list[dict]]) -> list[dict]:
    """One record per message: the repetition closest to the median time, plus all times and paths."""
    out = []
    for i in range(len(reps[0])):
        runs = [rep[i] for rep in reps]
        med = _median([r["total_s"] for r in runs])
        rep_run = min(runs, key=lambda r: abs(r["total_s"] - med))
        out.append({**rep_run, "total_s": round(med, 3),
                    "pass_count": sum(1 for r in runs if r.get("passed", True)), "rep_count": len(runs),
                    "all_totals": [r["total_s"] for r in runs],
                    "all_paths": [_path(r) for r in runs]})
    return out


def _totals(runs: list[dict]) -> tuple[float, float]:
    t = [r["total_s"] for r in runs]
    return sum(t), sum(t[1:])


def print_runs(runs: list[dict]) -> None:
    print(f"\n{'#':>2} {'total':>7} {'LLM':>4} {'prompt tok':>10} {'max tok':>8} {'out tok':>8} {'load':>6}  message")
    for i, r in enumerate(runs, 1):
        print(f"{i:>2} {r['total_s']:>6.1f}s {r['llm_calls']:>4} {r['prompt_tokens']:>10} "
              f"{r['max_prompt_tokens']:>8} {r['output_tokens']:>8} {r['load_s']:>5.1f}s  {r['prompt']}")
        print("     steps: " + "  ".join(f"{n} {s:.1f}s" for n, s in r["steps"]))
        passes = r.get("pass_count", int(r.get("passed", True)))
        n = r.get("rep_count", 1)
        mark = "PASS" if passes == n else ("FAIL" if passes == 0 else "SOME")
        print(f"     check: {mark} {passes}/{n}" + (f"  ({r['fail_reason']})" if r.get("fail_reason") else ""))
        for io in r.get("tool_io") or []:
            args = json.dumps(io["args"], ensure_ascii=True) if io["args"] is not None else ""
            res = (io["result"] or "").replace("\n", " ")[:150]
            print(f"     tool : {io['tool']}({args})")
            print(f"       -> {res}")
        if len(r.get("all_totals", [])) > 1:
            same = len(set(r["all_paths"])) == 1
            print("     runs : " + ", ".join(f"{t:.1f}s" for t in r["all_totals"])
                  + ("" if same else "   (path differed between runs!)"))
        print("     reply: " + r["answer"].replace("\n", " | ")[:110])
    total, rest = _totals(runs)
    passed = sum(r.get("pass_count", int(r.get("passed", True))) for r in runs)
    checked = sum(r.get("rep_count", 1) for r in runs)
    print(f"\nCORRECT {passed}/{checked} replies")
    print(f"TOTAL {total:.1f}s for {len(runs)} messages, average {total / len(runs):.1f}s per message"
          f"  (messages 2-{len(runs)}: {rest:.1f}s)")


def _passes(r: dict) -> tuple[int, int]:
    """(passed, runs) for one message; older result files are scored from their saved reply."""
    if "passed" not in r:
        return int(check_answer(r["prompt"], r.get("answer", ""))[0]), 1
    return r.get("pass_count", int(r["passed"])), r.get("rep_count", 1)


def _score(r: dict) -> str:
    return "%d/%d" % _passes(r)


def _score_all(runs: list[dict]) -> str:
    got = [_passes(r) for r in runs]
    return f"{sum(g for g, _ in got)}/{sum(n for _, n in got)}"


def compare(before_path: str, after_path: str) -> None:
    b = json.loads(Path(before_path).read_text(encoding="utf-8"))
    a = json.loads(Path(after_path).read_text(encoding="utf-8"))
    print(f"{'message':<30} {'before':>8} {'after':>8} {'change':>7}  {'path':<5} {'correct':<11} prompt tokens")
    diff = False
    for rb, ra in zip(b["runs"], a["runs"]):
        ch = (ra["total_s"] - rb["total_s"]) / rb["total_s"] * 100 if rb["total_s"] else 0
        pb = set(rb.get("all_paths") or [_path(rb)])
        pa = set(ra.get("all_paths") or [_path(ra)])
        # compare graph paths only (old files have no tool names)
        same = {x.split(" [")[0] for x in pb} == {x.split(" [")[0] for x in pa}
        diff |= not same
        print(f"{rb['prompt'][:30]:<30} {rb['total_s']:>7.1f}s {ra['total_s']:>7.1f}s {ch:>+6.0f}%  "
              f"{'same' if same else 'DIFF':<5} {_score(rb):<4}-> {_score(ra):<4} "
              f"{rb['prompt_tokens']} -> {ra['prompt_tokens']}")
    (tb, rb2), (ta, ra2) = _totals(b["runs"]), _totals(a["runs"])
    pct = lambda x, y: (y - x) / x * 100 if x else 0  # noqa: E731
    print(f"{'TOTAL':<30} {tb:>7.1f}s {ta:>7.1f}s {pct(tb, ta):>+6.0f}%")
    print(f"{'CORRECT replies':<30} {_score_all(b['runs']):>8} {_score_all(a['runs']):>8}")
    print(f"{'TOTAL without message 1':<30} {rb2:>7.1f}s {ra2:>7.1f}s {pct(rb2, ra2):>+6.0f}%")
    if diff:
        print("DIFF = the model took a different path (other tools / extra retries); "
              "its time change is not caused by the code change alone.")
    for key in ("history", "warmup_s", "gpu", "ollama_url"):
        print(f"{key}: {b.get(key)}  ->  {a.get(key)}")


# ---------------------------------------------------------------- main
def main() -> int:
    p = argparse.ArgumentParser(description="Time the chat agent.")
    p.add_argument("--out", help="save results to this JSON file")
    p.add_argument("--repeat", type=int, default=1, help="run the whole conversation N times (medians)")
    p.add_argument("--full-history", action="store_true",
                   help="send the full history to the model, tool results included (behaviour before round 1)")
    p.add_argument("--main", action="store_true", help="use DATABASE_URL (course_reg) instead of the test DB")
    p.add_argument("--role", choices=sorted(ROLES), default="student",
                   help="student (B11202012, default), instructor (T0192) or plan (auto select and topics, "
                        "B11202012): which conversation to run")
    p.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="compare two saved JSON files")
    args = p.parse_args()

    if args.compare:
        compare(*args.compare)
        return 0

    dsn = os.environ.get("DATABASE_URL") if args.main else os.environ.get("TEST_DATABASE_URL")
    if not dsn:
        print("Set TEST_DATABASE_URL in .env (or use --main).")
        return 1
    if args.main and args.repeat > 1:
        print("--repeat needs the test database (it is re-seeded before every run).")
        return 1
    os.environ["DATABASE_URL"] = dsn          # must happen before importing app.*
    ollama_url = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")

    print("== Connection check (fresh connection each time, 3 tries)")
    conn = connection_check(ollama_url, dsn)
    for k, v in conn.items():
        print(f"  {k:<26} {v}")

    from app import config
    from app.agent import graph
    from app.auth import check_login
    from app.db import pool

    history = "full" if args.full_history else "trimmed"
    if args.full_history:
        use_full_history(graph)
    print(f"== Model {config.OLLAMA_MODEL} at {config.OLLAMA_BASE_URL}, history: {history}")
    reps = []
    pool.open(wait=True, timeout=10)
    try:
        for rep in range(args.repeat):
            if not args.main:
                reseed(dsn)                   # same starting data for every run
            username, prompts = ROLES[args.role]
            principal = check_login(username, "demo")
            if principal is None:
                print(f"{username} / demo not found: run db/schema.sql and db/seed.sql first.")
                return 1
            if rep == 0:
                # Warm-up: shows how long loading the model takes when it is not in memory yet.
                from langchain_ollama import ChatOllama
                t = time.perf_counter()
                warm = ChatOllama(model=config.OLLAMA_MODEL, base_url=config.OLLAMA_BASE_URL,
                                  temperature=0).invoke("Say OK")
                warmup_s = round(time.perf_counter() - t, 2)
                load = (llm_stats(warm) or {}).get("load_s", 0)
                print(f"== Warm-up call {warmup_s}s (model load {load}s; large = model was not in memory)")
                gpu = gpu_info(ollama_url)
                print(f"== {gpu}")
            print(f"== Run {rep + 1}/{args.repeat}")
            cfg = {"configurable": {"thread_id": f"bench-{int(time.time())}-{rep}"}, "recursion_limit": 16}
            runs, sources = [], []
            for text in prompts:
                print(f"   ... {text}", flush=True)
                runs.append(run_prompt(graph, principal, text, cfg, sources))
            reps.append(runs)
    finally:
        pool.close()

    runs = summarise(reps)
    print_runs(runs)
    if args.out:
        Path(args.out).write_text(json.dumps({
            "when": time.strftime("%Y-%m-%d %H:%M:%S"), "model": config.OLLAMA_MODEL,
            "ollama_url": config.OLLAMA_BASE_URL, "connections": conn, "gpu": gpu,
            "warmup_s": warmup_s, "warmup_load_s": load, "repeat": args.repeat, "history": history,
            "role": args.role,
            "runs": runs, "reps": reps,
        }, indent=2, ensure_ascii=True), encoding="utf-8")
        print(f"Saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
