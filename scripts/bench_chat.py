"""Time the chat agent step by step, without the browser.

Run from the project root (Ollama must be running):

    python scripts/bench_chat.py --out bench_before.json
    ... change the code ...
    python scripts/bench_chat.py --out bench_after.json
    python scripts/bench_chat.py --compare bench_before.json bench_after.json

    python scripts/bench_chat.py --repeat 3 --out x.json   # run the conversation 3 times, use medians

What it does
  1. Connection check: opens a fresh connection to Ollama and PostgreSQL with
     "localhost" and with "127.0.0.1" (Windows may try IPv6 first and wait).
  2. Shows whether the model runs on GPU or CPU (Ollama /api/ps).
  3. Sends a fixed list of English messages as student1, in ONE conversation
     (so the history grows like in real use), and records for every message:
     total time, time per graph node (assistant / tools / verify / confirm),
     which tools the model called, number of LLM calls, and the prompt /
     output tokens Ollama reports.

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
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

# One conversation, in this order. Covers: search, Text-to-SQL, schedule,
# the "which section?" guardrail, add, drop, and growing history.
PROMPTS = [
    "Find courses about data",
    "Which courses have 2 credits?",
    "Show my schedule",
    "Add Database Systems",
    "DB101-A",
    "What is taught on Friday?",
    "Drop DB101-A",
    "Find courses about web",
]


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
def run_prompt(graph, principal, text: str, config: dict) -> dict:
    from langchain_core.messages import AIMessage, HumanMessage
    from langgraph.errors import GraphRecursionError

    t0 = time.perf_counter()
    # Same path as graph.chat(): use the cached agent if the code has one, else build it.
    get_agent = getattr(graph, "get_agent", None) or graph.build_agent
    agent = get_agent(principal)
    build_s = time.perf_counter() - t0

    steps, calls, tools_called, answer = [], [], [], ""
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
                        if m.content and not m.tool_calls:
                            answer = m.content
            last = now
    except GraphRecursionError:
        answer = "(recursion limit reached)"
    total = time.perf_counter() - t0
    return {
        "prompt": text,
        "total_s": round(total, 3),
        "build_agent_s": round(build_s, 3),
        "steps": steps,
        "path": "-".join(n for n, _ in steps),
        "tools_called": tools_called,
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
        print("     tools: " + (", ".join(r.get("tools_called") or []) or "(none)"))
        if len(r.get("all_totals", [])) > 1:
            same = len(set(r["all_paths"])) == 1
            print("     runs : " + ", ".join(f"{t:.1f}s" for t in r["all_totals"])
                  + ("" if same else "   (path differed between runs!)"))
        print("     reply: " + r["answer"].replace("\n", " | ")[:110])
    total, rest = _totals(runs)
    print(f"\nTOTAL {total:.1f}s for {len(runs)} messages, average {total / len(runs):.1f}s per message"
          f"  (messages 2-{len(runs)}: {rest:.1f}s)")


def compare(before_path: str, after_path: str) -> None:
    b = json.loads(Path(before_path).read_text(encoding="utf-8"))
    a = json.loads(Path(after_path).read_text(encoding="utf-8"))
    print(f"{'message':<30} {'before':>8} {'after':>8} {'change':>7}  {'path':<5} prompt tokens")
    diff = False
    for rb, ra in zip(b["runs"], a["runs"]):
        ch = (ra["total_s"] - rb["total_s"]) / rb["total_s"] * 100 if rb["total_s"] else 0
        pb = set(rb.get("all_paths") or [_path(rb)])
        pa = set(ra.get("all_paths") or [_path(ra)])
        # compare graph paths only (old files have no tool names)
        same = {x.split(" [")[0] for x in pb} == {x.split(" [")[0] for x in pa}
        diff |= not same
        print(f"{rb['prompt'][:30]:<30} {rb['total_s']:>7.1f}s {ra['total_s']:>7.1f}s {ch:>+6.0f}%  "
              f"{'same' if same else 'DIFF':<5} {rb['prompt_tokens']} -> {ra['prompt_tokens']}")
    (tb, rb2), (ta, ra2) = _totals(b["runs"]), _totals(a["runs"])
    pct = lambda x, y: (y - x) / x * 100 if x else 0  # noqa: E731
    print(f"{'TOTAL':<30} {tb:>7.1f}s {ta:>7.1f}s {pct(tb, ta):>+6.0f}%")
    print(f"{'TOTAL without message 1':<30} {rb2:>7.1f}s {ra2:>7.1f}s {pct(rb2, ra2):>+6.0f}%")
    if diff:
        print("DIFF = the model took a different path (other tools / extra retries); "
              "its time change is not caused by the code change alone.")
    for key in ("warmup_s", "gpu", "ollama_url"):
        print(f"{key}: {b.get(key)}  ->  {a.get(key)}")


# ---------------------------------------------------------------- main
def main() -> int:
    p = argparse.ArgumentParser(description="Time the chat agent.")
    p.add_argument("--out", help="save results to this JSON file")
    p.add_argument("--repeat", type=int, default=1, help="run the whole conversation N times (medians)")
    p.add_argument("--main", action="store_true", help="use DATABASE_URL (course_reg) instead of the test DB")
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

    print(f"== Model {config.OLLAMA_MODEL} at {config.OLLAMA_BASE_URL}")
    reps = []
    pool.open(wait=True, timeout=10)
    try:
        for rep in range(args.repeat):
            if not args.main:
                reseed(dsn)                   # same starting data for every run
            principal = check_login("student1", "demo")
            if principal is None:
                print("student1 / demo not found: run db/seed.sql first.")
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
            runs = []
            for text in PROMPTS:
                print(f"   ... {text}", flush=True)
                runs.append(run_prompt(graph, principal, text, cfg))
            reps.append(runs)
    finally:
        pool.close()

    runs = summarise(reps)
    print_runs(runs)
    if args.out:
        Path(args.out).write_text(json.dumps({
            "when": time.strftime("%Y-%m-%d %H:%M:%S"), "model": config.OLLAMA_MODEL,
            "ollama_url": config.OLLAMA_BASE_URL, "connections": conn, "gpu": gpu,
            "warmup_s": warmup_s, "warmup_load_s": load, "repeat": args.repeat,
            "runs": runs, "reps": reps,
        }, indent=2, ensure_ascii=True), encoding="utf-8")
        print(f"Saved {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
