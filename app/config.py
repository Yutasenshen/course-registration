"""Settings, read from environment variables (or a .env file in the project root)."""
import os

from dotenv import load_dotenv

load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/course_reg")
SESSION_SECRET = os.environ.get("SESSION_SECRET", "dev-only-change-me")
HTTPS_ONLY = os.environ.get("HTTPS_ONLY", "false").lower() == "true"   # set true when deployed with HTTPS

CURRENT_TERM = os.environ.get("CURRENT_TERM", "2026-Fall")
MAX_CREDITS = 18

OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "llama3.2:3b")
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434")
