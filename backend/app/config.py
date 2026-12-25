"""Settings read from the .env file in the project root."""
import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]          # ved-ai/
load_dotenv(ROOT / ".env")

DATA_DIR = Path(os.getenv("VED_DATA_DIR", ROOT / "data"))
CUSTOMER_DIR = DATA_DIR / "customers"
CACHE_FILE = DATA_DIR / "answer_cache.json"
FRONTEND_DIST = ROOT / "frontend" / "dist"

API_KEY = os.getenv("ANTHROPIC_API_KEY", "").strip()
if API_KEY.lower() in ("", "your-key-here", "sk-ant-your-key-here"):
    API_KEY = ""
MODEL = os.getenv("VED_MODEL", "claude-sonnet-5-5").strip()
EFFORT = os.getenv("VED_EFFORT", "medium").strip()   # low | medium | high
# Open what-if questions (scenario planning) run on their own model with reasoning
WHATIF_MODEL = os.getenv("VED_WHATIF_MODEL", "claude-opus-5-5").strip()
WHATIF_EFFORT = os.getenv("VED_WHATIF_EFFORT", "medium").strip()
MAX_AGENT_TURNS = int(os.getenv("VED_MAX_AGENT_TURNS", "6"))
USE_ANSWER_CACHE = False                 # answers are always written afresh by Claude

# MongoDB: customers and chats live in MONGO_DB (collections "customers" and "chats").
# VED_STORAGE=files keeps the old behaviour (JSON files in data/); it is the default when MONGO_HOST is not set.
MONGO_HOST = os.getenv("MONGO_HOST", "").strip()
MONGO_USER = os.getenv("MONGO_USER", "").strip()
MONGO_PASSWORD = os.getenv("MONGO_PASSWORD", "")
MONGO_AUTH_SOURCE = os.getenv("MONGO_AUTH_SOURCE", "admin").strip()
MONGO_DB = os.getenv("MONGO_DB", "eosDB").strip()
STORAGE = os.getenv("VED_STORAGE", "mongo" if MONGO_HOST else "files").strip().lower()

# Browser origins allowed to call the API (comma separated), e.g. the Vercel site: https://api.example.com
CORS_ORIGINS = ["http://localhost:5173", "http://127.0.0.1:5173"] + [o.strip().rstrip("/") for o in os.getenv("VED_CORS_ORIGINS", "").split(",") if o.strip()]
