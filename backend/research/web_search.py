"""Tavily search with SQLite caching, URL canonicalization, dedupe and balanced selection."""
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from backend.providers.base import BudgetExceeded, ProviderUnavailable, QuotaExceeded
from backend.storage import Store

_TRACKING = {"fbclid", "gclid", "ref", "mc_cid", "mc_eid", "igshid", "yclid", "_hsenc", "_hsmi"}
_LIMIT_KEYWORDS = ("limit", "quota", "credit", "plan", "pay-as-you-go", "billing")


def clean_url(url: str) -> str:
    cleaned = (url or "").strip().rstrip("]")
    p = urlparse(cleaned)
    if p.scheme.lower() in ("http", "https") and "@" in p.netloc:
        netloc = p.netloc.rsplit("@", 1)[1]
        return urlunparse((p.scheme, netloc, p.path, p.params, p.query, p.fragment))
    return cleaned


def canonicalize_url(url: str) -> str:
    p = urlparse(clean_url(url))
    host = (p.hostname or "").lower()
    host = host[4:] if host.startswith("www.") else host
    q = sorted((k, v) for k, v in parse_qsl(p.query)
               if not k.lower().startswith("utm_") and k.lower() not in _TRACKING)
    path = p.path.rstrip("/") or "/"
    return urlunparse((p.scheme.lower() or "https", host, path, "", urlencode(q), ""))


def select_results(results_per_query: list[list[dict]], max_sources: int) -> list[dict]:
    """Round-robin across queries (so supporting AND opposing queries both get slots),
    best-scored first within each query, deduplicated by canonical URL, hard-capped."""
    queues = [sorted((r for r in rs if r.get("url")), key=lambda r: r.get("score") or 0, reverse=True)
              for rs in results_per_query]
    seen: set[str] = set()
    chosen: list[dict] = []
    while len(chosen) < max_sources and any(queues):
        progressed = False
        for q in queues:
            while q:
                item = q.pop(0)
                url = clean_url(item["url"])
                key = canonicalize_url(url)
                if key in seen:
                    continue
                seen.add(key)
                chosen.append({**item, "url": url} if url != item["url"] else item)
                progressed = True
                break
            if len(chosen) >= max_sources:
                break
        if not progressed:
            break
    return chosen


class TavilySearcher:
    def __init__(self, api_key: str, store: Store, max_results: int = 5):
        from tavily import TavilyClient
        self.client = TavilyClient(api_key=api_key)
        self.store, self.max_results = store, max_results

    def search(self, query: str, live_allowed: bool = True, blocked_reason: str = "") -> tuple[list[dict], bool]:
        """Returns (results, from_cache). The cache is checked FIRST: cache hits cost no Tavily
        credits and are never blocked by the search budget. Only a live call needs live_allowed."""
        key = self.store.cache_key(query, self.max_results)
        cached = self.store.cache_get(key)
        if cached is not None:
            return cached, True
        if not live_allowed:
            raise BudgetExceeded(blocked_reason or "live search not allowed")
        import requests
        from tavily.errors import ForbiddenError, TimeoutError as TavilyTimeoutError, UsageLimitExceededError
        try:
            resp = self.client.search(query=query, max_results=self.max_results,
                                      search_depth="basic", include_raw_content=True)
        except UsageLimitExceededError as e:
            raise QuotaExceeded(f"Tavily usage limit: {e}") from e
        except ForbiddenError as e:
            # Tavily maps HTTP 432 (plan limit) and 433 (pay-as-you-go limit) to ForbiddenError
            # alongside genuine 403 permission errors without preserving the status code.
            msg = str(e).lower()
            if any(k in msg for k in _LIMIT_KEYWORDS):
                raise QuotaExceeded(f"Tavily plan/usage limit: {e}") from e
            raise
        except (TavilyTimeoutError, requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            raise ProviderUnavailable(f"Tavily network/timeout error: {e}") from e
        except requests.exceptions.HTTPError as e:
            status = getattr(e.response, "status_code", None)
            if status in (500, 502, 503, 504):
                raise ProviderUnavailable(f"Tavily temporarily unavailable (HTTP {status}): {e}") from e
            raise
        results = [{"url": clean_url(r.get("url")), "title": r.get("title", ""), "content": r.get("content", ""),
                    "raw_content": r.get("raw_content") or "", "score": r.get("score"),
                    "published_date": r.get("published_date")} for r in resp.get("results", [])]
        self.store.cache_put(key, results)
        return results, False
