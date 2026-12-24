from dataclasses import dataclass
from functools import lru_cache

from backend.config import Settings, load_settings
from backend.pipeline import RunConfig, new_state
from backend.providers.gemini import GeminiProvider
from backend.research.web_search import TavilySearcher
from backend.schemas import Budget, ResearchState
from backend.storage import Store


@dataclass
class Runtime:
    settings: Settings
    store: Store
    llm: GeminiProvider
    searcher: TavilySearcher

    @property
    def cfg(self) -> RunConfig:
        s = self.settings
        return RunConfig(excerpt_chars=s.excerpt_chars, daily_llm_cap=s.daily_llm_cap,
                         daily_search_cap=s.daily_search_cap)

    def new_state(self, question: str, mode: str | None = None) -> ResearchState:
        s = self.settings
        return new_state(question, Budget(max_llm_calls=s.max_llm_calls, max_searches=s.max_searches,
                                          max_sources=s.max_sources), mode or s.mode)


@lru_cache(maxsize=1)
def get_runtime() -> Runtime:
    s = load_settings()
    store = Store(s.db_path)
    return Runtime(s, store, GeminiProvider(s.gemini_api_key, s.gemini_model),
                   TavilySearcher(s.tavily_api_key, store))
