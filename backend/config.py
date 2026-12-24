"""Settings loaded from environment / .env. Keys are never stored in the DB."""
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str
    gemini_model: str
    tavily_api_key: str
    db_path: Path
    max_sources: int
    max_llm_calls: int
    max_searches: int
    excerpt_chars: int
    mode: str
    daily_llm_cap: int
    daily_search_cap: int


def load_settings() -> Settings:
    required = ["GEMINI_API_KEY", "GEMINI_MODEL", "TAVILY_API_KEY"]
    missing = [k for k in required if not os.getenv(k)]
    if missing:
        raise RuntimeError(
            f"Missing env vars: {', '.join(missing)}. Copy .env.example to .env and fill them in."
        )
    db = Path(os.getenv("DB_PATH", "data/research.db"))
    return Settings(
        gemini_api_key=os.environ["GEMINI_API_KEY"],
        gemini_model=os.environ["GEMINI_MODEL"],
        tavily_api_key=os.environ["TAVILY_API_KEY"],
        db_path=db if db.is_absolute() else ROOT / db,
        max_sources=int(os.getenv("MAX_SOURCES", "10")),
        max_llm_calls=int(os.getenv("MAX_LLM_CALLS", "10")),
        max_searches=int(os.getenv("MAX_SEARCHES", "6")),
        excerpt_chars=int(os.getenv("EXCERPT_CHARS", "2500")),
        mode=os.getenv("MODE", "verified"),
        daily_llm_cap=int(os.getenv("DAILY_LLM_CALLS", "0")),
        daily_search_cap=int(os.getenv("DAILY_SEARCHES", "0")),
    )
