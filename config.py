import os
from pathlib import Path
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LLM_BASE_URL = os.getenv("LLM_BASE_URL", "http://127.0.0.1:8000/v1")
LLM_API_KEY = os.getenv("LLM_API_KEY", "classroom-internal")
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "120"))
PRIMARY_MODEL = os.getenv("LLM_MODEL", "qwen3-14b")
FALLBACK_MODEL = "qwen2.5:7b"
DEFAULT_SCHEDULE_CONFIG = {
    "start_time": "19:00",
    "avg_song_minutes": 4.0,
    "default_min_gap": 4,
    "intermission_after_index": 27,
    "transition_minutes": 0.0,
    "intermission_minutes": 10.0,
    "days": 1,
}
