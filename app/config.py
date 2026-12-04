"""Settings, read from environment variables (or a .env file in the project root)."""
import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/course_reg")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-change-me")
HTTPS_ONLY = os.environ.get("HTTPS_ONLY", "false").lower() == "true"   # set true when deployed with HTTPS

# NTUST term code: academic year (ROC calendar) + semester, 1151 = year 115, fall semester.
CURRENT_TERM = os.environ.get("CURRENT_TERM", "1151")
if not (len(CURRENT_TERM) == 4 and CURRENT_TERM.isdigit()):
    raise ValueError(f"CURRENT_TERM={CURRENT_TERM!r} in .env: use an NTUST term code such as 1151 "
                     "(the old 2026-Fall no longer matches db/seed.sql)")
ACADEMIC_YEAR = int(CURRENT_TERM[:3])     # B112xxxxx is in year 115 - 112 + 1 = 4
MAX_CREDITS = 18                          # spec: same limit for bachelor and master students

OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
# 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 (::1) first, Ollama only listens
# on IPv4, and every new connection waits ~2 s before falling back (measured with scripts/bench_chat.py).
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
# Keep the model in memory between chats (Ollama's default unloads it after 5 idle minutes,
# and reloading takes several seconds, longer on old laptops).
OLLAMA_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "30m")
# Upper limit for one model reply, in tokens (normal replies use 15-110). Stops runaway answers.
OLLAMA_NUM_PREDICT = int(os.environ.get("OLLAMA_NUM_PREDICT", "512"))
