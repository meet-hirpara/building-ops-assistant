"""All settings in one place, read from environment variables."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
DB_PATH = Path(os.getenv("DB_PATH", ROOT / "state" / "ops.db"))

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "600"))

# Context window we ask Ollama for, and how we split it (see README "Context strategy").
NUM_CTX = int(os.getenv("NUM_CTX", "8192"))
ANSWER_RESERVE_TOKENS = 512        # room left for the model's reply
HISTORY_TOKEN_BUDGET = 1500        # earlier turns of the conversation
TOOL_RESULT_MAX_CHARS = 3000       # one tool result, about 800 tokens

# Agent loop limits.
MAX_STEPS = int(os.getenv("MAX_STEPS", "6"))   # model calls per user message
MAX_REPEATS = 2                                # identical tool calls before we force an answer
