from backend.research.excerpts import query_terms, select_excerpts
from backend.research.source_quality import classify_domain
from backend.research.web_search import canonicalize_url, select_results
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
    assert classify_domain("https://random-blog.io/p") == Q.unknown


def test_search_cache_roundtrip(tmp_path):
    st = Store(tmp_path / "t.db")
    k = st.cache_key("Query ", 5)
    assert st.cache_get(k) is None
    st.cache_put(k, [{"url": "https://x.com"}])
    assert st.cache_get(st.cache_key("query", 5)) == [{"url": "https://x.com"}]
