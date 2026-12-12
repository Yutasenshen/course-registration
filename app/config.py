"""Settings, read from environment variables (or a .env file in the project root)."""
import os

from dotenv import load_dotenv

# 讀取專案根目錄的 .env 設定
load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/course_reg")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-change-me")
HTTPS_ONLY = os.environ.get("HTTPS_ONLY", "false").lower() == "true"   # set true when deployed with HTTPS

# NTUST term code: academic year (ROC calendar) + semester, 1151 = year 115, fall semester.
CURRENT_TERM = os.environ.get("CURRENT_TERM", "1151")
if not (len(CURRENT_TERM) == 4 and CURRENT_TERM.isdigit()):
    raise ValueError(f"CURRENT_TERM={CURRENT_TERM!r} in .env: use an NTUST term code such as 1151 "
                     "(the old 2026-Fall no longer matches db/seed.sql)")
# 學期代碼前 3 碼是學年，用來計算學生的年級
ACADEMIC_YEAR = int(CURRENT_TERM[:3])     # B112xxxxx is in year 115 - 112 + 1 = 4
# 每學期學分上限（作業規定 18 學分）
MAX_CREDITS = 18                          # spec: same limit for bachelor and master students

# 使用的語言模型：Llama 3.2 3B，透過 Ollama 在本機執行
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
# 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 (::1) first, Ollama only listens
# on IPv4, and every new connection waits ~2 s before falling back (measured with scripts/bench_chat.py).
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://127.0.0.1:11434")
# Keep the model in memory between chats (Ollama's default unloads it after 5 idle minutes,
# and reloading takes several seconds, longer on old laptops).
OLLAMA_KEEP_ALIVE = os.environ.get("OLLAMA_KEEP_ALIVE", "30m")
# Upper limit for one model reply, in tokens (normal replies use 15-110). Stops runaway answers.
OLLAMA_NUM_PREDICT = int(os.environ.get("OLLAMA_NUM_PREDICT", "512"))
