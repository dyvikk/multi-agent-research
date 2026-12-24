import pytest
import requests
from tavily import errors as tavily_errors

from backend.providers.base import ProviderUnavailable, QuotaExceeded
from backend.research.excerpts import query_terms, select_excerpts
from backend.research.source_quality import classify_domain
from backend.research.web_search import TavilySearcher, canonicalize_url, clean_url, select_results
from backend.schemas import SourceQuality as Q
from backend.storage import Store


def test_canonicalize():
    a = canonicalize_url("HTTPS://www.Example.com/a/?utm_source=x&b=2&a=1#frag")
    b = canonicalize_url("https://example.com/a?a=1&b=2")
    assert a == b


def test_select_results_dedupes_caps_and_balances():
    sup = [{"url": f"https://a.com/{i}", "score": 0.9 - i / 10} for i in range(5)]
    opp = [{"url": "https://a.com/0/?utm_x=1", "score": 0.99},   # duplicate of sup[0]
           {"url": "https://b.com/1", "score": 0.8}, {"url": "https://b.com/2", "score": 0.7}]
    chosen = select_results([sup, opp], max_sources=4)
    urls = [canonicalize_url(c["url"]) for c in chosen]
    assert len(urls) == len(set(urls)) == 4
    assert any("b.com" in u for u in urls)        # opposing query got slots, not crowded out


def test_excerpts_prefer_relevant_and_respect_budget():
    text = "\n\n".join(["Cooking pasta takes about ten minutes in boiling water, salted well." * 2,
                        "Data analysts face automation pressure as AI tools handle routine analysis tasks.",
                        "Football season starts in August with many teams competing nationwide today."])
    ex = select_excerpts(text, query_terms("AI replace data analysts", [], []), max_chars=120)
    assert len(ex) == 1 and "analysts" in ex[0]


def test_source_quality():
    assert classify_domain("https://arxiv.org/abs/1") == Q.preprint      # not peer_reviewed
    assert classify_domain("https://www.bls.gov/ooh/") == Q.primary_data
    assert classify_domain("https://www.nature.com/x") == Q.peer_reviewed
    assert classify_domain("https://link.springer.com/article/10.1007/s11894-026-01047-0") == Q.peer_reviewed
    assert classify_domain("https://www.frontiersin.org/journals/pain-research/articles/10.3389/fpain.2022.961304/pdf") == Q.peer_reviewed
    assert classify_domain("https://onlinelibrary.wiley.com/doi/10.1002/test") == Q.peer_reviewed
    assert classify_domain("https://www.sciencedirect.com/science/article/pii/123") == Q.peer_reviewed
    assert classify_domain(
        "https://sir.senate.ca.gov/sites/sir.senate.ca.gov/files/mgi-jobs-lost-jobs-gained-report-december-6-2017.pdf"
    ) == Q.vendor
    assert classify_domain("https://random-blog.io/p") == Q.unknown


def test_excerpts_filter_markdown_nav_and_url_boilerplate():
    text = "\n\n".join([
        "#### IN A TIME OF AUTOMATION DECEMBER 2017",
        "[![Image 5](https://i1.rgstatic.net/publication/40035257/smallpreview.png)](https://www.researchgate.net/)",
        "[Download full-text PDF](https://www.researchgate.net/profile/Author/publication/40035257/paper.pdf)",
        "Forty five patients with osteoarthritis were recruited for a randomised double-blind placebo-controlled crossover trial of copper bracelets.",
    ])
    ex = select_excerpts(text, query_terms("copper bracelets osteoarthritis trial", [], []), max_chars=500)
    assert len(ex) == 1
    assert "Forty five patients" in ex[0]


def test_excerpts_fallback_when_all_lines_are_boilerplate():
    text = "[Download full-text PDF](https://www.researchgate.net/publication/12345/paper.pdf)"
    ex = select_excerpts(text, query_terms("paper", [], []), max_chars=500)
    assert ex == [text]


def test_trailing_bracket_url_cleanup():
    dirty = "https://masterofcode.com/blog/generative-ai-for-data-analytics]"
    clean = "https://masterofcode.com/blog/generative-ai-for-data-analytics"
    assert clean_url(dirty) == clean
    assert canonicalize_url(dirty) == canonicalize_url(clean)
    chosen = select_results([[{"url": dirty, "score": 0.9}]], max_sources=2)
    assert chosen[0]["url"] == clean


def test_search_cache_roundtrip(tmp_path):
    st = Store(tmp_path / "t.db")
    k = st.cache_key("Query ", 5)
    assert st.cache_get(k) is None
    st.cache_put(k, [{"url": "https://x.com"}])
    assert st.cache_get(st.cache_key("query", 5)) == [{"url": "https://x.com"}]


def _make_searcher(tmp_path, exc):
    st = Store(tmp_path / "t.db")
    searcher = TavilySearcher("unused", st)

    def boom(**kwargs):
        raise exc

    searcher.client.search = boom
    return searcher


def test_tavily_usage_and_plan_limits_pause(tmp_path):
    for exc in (
        tavily_errors.UsageLimitExceededError("rate limit exceeded"),
        tavily_errors.ForbiddenError("This request exceeds your plan limit"),
        tavily_errors.ForbiddenError("pay-as-you-go credit exhausted"),
    ):
        with pytest.raises(QuotaExceeded):
            _make_searcher(tmp_path, exc).search("q")


def test_tavily_non_limit_forbidden_still_raises(tmp_path):
    with pytest.raises(tavily_errors.ForbiddenError):
        _make_searcher(tmp_path, tavily_errors.ForbiddenError("access denied")).search("q")


def _http_error(status_code):
    resp = requests.Response()
    resp.status_code = status_code
    return requests.exceptions.HTTPError(f"{status_code} error", response=resp)


@pytest.mark.parametrize("exc", [
    tavily_errors.TimeoutError(60),
    requests.exceptions.Timeout("read timed out"),
    requests.exceptions.ConnectionError("dns failure"),
    _http_error(500),
    _http_error(502),
    _http_error(503),
    _http_error(504),
])
def test_tavily_transient_outages_pause(tmp_path, exc):
    with pytest.raises(ProviderUnavailable):
        _make_searcher(tmp_path, exc).search("q")


def test_tavily_non_5xx_http_error_still_raises(tmp_path):
    with pytest.raises(requests.exceptions.HTTPError):
        _make_searcher(tmp_path, _http_error(404)).search("q")
