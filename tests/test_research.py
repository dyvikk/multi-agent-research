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


def test_excerpts_split_long_paragraph_e1_s8_without_mid_word_cuts():
    abstract = (
        "Intermittent fasting may be an effective strategy for managing obesity and the associated dysfunction. "
        "It involves punctuating typical patterns of nutritional intake with scheduled periods of abstinence from "
        "all energy-providing nutrients. The few prior studies of this approach have yielded promising insights; "
        "yet there remains a dearth of knowledge regarding how intermittent fasting affects energy metabolism and "
        "health in humans, which this research sought to address. Initially, diurnal variations in subjective "
        "appetite ratings were established as a robust foundation upon which to design temporal nutritional "
        "interventions (Chapter 4). Specifically, appetite increased throughout the day to a peak in the evening, "
        "despite the apparent inversion of the accompanying rhythm in key regulatory peptides. This led to the "
        "development of a novel intermittent fasting intervention in which a complete fast was applied in "
        "alternating 24-hour periods for 20 days, with transitions from fasting to feeding occurring at 15:00 "
        "each day. In separate lean and overweight/obese cohorts, the impact of this diet, both eucaloric (i.e. "
        "complete refeeding in fed periods) and with a 25% calorie restriction (i.e. 50% refeeding during fed "
        "periods), was contrasted against a standard 25% calorie restriction. The experiments featured measures of "
        "postprandial metabolic responses and free-living physical activity (combined heart rate/accelerometry). "
        "In lean adults (Chapter 5), combining intermittent fasting with calorie restriction decreased physical "
        "activity thermogenesis relative to intermittent fasting or calorie restriction in isolation, largely due "
        "to reduced spontaneous activity during fasting. However, there were no improvements in metabolic health, "
        "whilst intermittent fasting also resulted in smaller declines in fat mass than daily calorie restriction. "
        "A similar pattern was seen for body composition in overweight/obese individuals (Chapter 6) but none of "
        "the interventions caused adaptive changes in energy expenditure. Instead, combining intermittent fasting "
        "with calorie restriction reduced postprandial insulinaemia and improved fasted and postprandial plasma "
        "lipid concentrations. Collectively, this suggests that the amount and timing of energy intake exert "
        "interactive effects on metabolism and health, with baseline adiposity being an important determinant of "
        "responses."
    )
    text = f"### Abstract\n\n{abstract}"
    terms = query_terms(
        "Does intermittent fasting improve long-term health outcomes compared with standard calorie restriction?",
        ["What do long-term clinical trials show regarding cardiovascular health and longevity?"],
        ["intermittent fasting vs continuous calorie restriction long term health outcomes",
         "intermittent fasting no superior to calorie restriction weight loss health trials"],
    )
    ex = select_excerpts(text, terms, max_chars=2500, max_para_chars=800)
    joined = " ".join(ex)
    assert sum(len(c) for c in ex) <= 2500
    assert "no improvements in metabolic health" in joined
    assert "smaller declines in fat mass" in joined
    assert all(chunk.endswith((".", "!", "?")) for chunk in ex)
    assert all(chunk in abstract for chunk in ex)


def test_excerpts_filter_non_english_script_leaks():
    text = "\n\n".join([
        "A randomized double-blind trial found copper bracelets did not relieve arthritis pain.",
        "这是一项关于铜手链治疗关节炎疼痛效果的随机双盲临床试验研究结果。",
        "Copper study: 这是一段嵌入的中文临床试验结果说明文字，没有显著差异。",
        "Müller and José reported ₹500 savings in the 2024 follow-up survey on joint health.",
    ])
    ex = select_excerpts(text, query_terms("copper bracelets arthritis pain trial joint health", [], []), max_chars=2500)
    assert len(ex) == 2
    assert any("randomized double-blind trial" in c for c in ex)
    assert any("Müller and José" in c for c in ex)
    assert all("临床试验" not in c for c in ex)


def test_excerpts_keep_english_paragraph_with_single_non_latin_word():
    samples = [
        "A randomized clinical trial studied the term 人工智能 in English-speaking hospitals across Europe.",
        "The economist analyzed the concept перестройка in a 2024 English-language peer-reviewed paper on reforms.",
        "Historians examined the legal term شريعة in a comprehensive English-language survey of comparative law.",
    ]
    for text in samples:
        ex = select_excerpts(text, query_terms("trial paper legal", [], []), max_chars=2500)
        assert ex == [text]


def test_excerpts_pure_non_english_returns_empty():
    text = "这是一项关于铜手链治疗关节炎疼痛效果的随机双盲临床试验研究结果，样本量超过七百名患者。"
    assert select_excerpts(text, query_terms("copper bracelets", [], []), max_chars=2500) == []


def test_excerpts_strip_embedded_chinese_leak_t1_s4():
    text = (
        "Many copper bracelet wearers genuinely report feeling better after starting use, "
        "but research attributes these improvements to the **placebo effect** rather than "
        "physiological mechanisms.心理学家 estimate that placebo responses account for 30-40% "
        "of perceived治疗效果 in pain management studies. When people invest money and effort "
        "into a treatment, their brains often generate subjective improvements regardless of "
        "the treatment's actual efficacy."
    )
    terms = query_terms(
        "Does wearing copper bracelets relieve arthritis pain?",
        [],
        ["copper bracelets placebo effect arthritis pain"],
    )
    ex = select_excerpts(text, terms, max_chars=2500)
    assert len(ex) == 1
    out = ex[0]
    assert "心理学家" not in out
    assert "治疗效果" not in out
    assert "**placebo effect** rather than physiological mechanisms." in out
    assert "When people invest money and effort into a treatment" in out


def test_excerpts_parent_scoring_preserves_e1_s6_and_s8_findings():
    e1_terms = query_terms(
        "Does intermittent fasting improve long-term health outcomes compared with standard calorie restriction?",
        [
            "What are the primary physiological differences between intermittent fasting and continuous calorie restriction?",
            "How do adherence rates and long-term sustainability compare between intermittent fasting and standard calorie restriction?",
            "What do long-term clinical trials show regarding cardiovascular health, metabolic health, and longevity?",
        ],
        [
            "intermittent fasting vs continuous calorie restriction long term health outcomes",
            "intermittent fasting no superior to calorie restriction weight loss health trials",
            "historical dietary restriction clinical trials long term efficacy base rate",
            "metabolic adaptations intermittent fasting versus calorie restriction",
        ],
    )
    # Real e1 S6 (3383200126d1) paragraphs including the BMJ network meta-analysis (C11).
    s6_text = "\n\n".join([
        (
            "**Bottom line:** current evidence does **not** suggest that intermittent fasting is **likely to "
            "improve long-term cardiometabolic health for most adults more than standard continuous calorie "
            "restriction**. The best comparative evidence points to **rough parity overall**, with **some "
            "regimen-specific advantages**—especially for alternate-day fasting or 4:3 fasting in some "
            "studies—but not a class-wide superiority signal. That conclusion is strongest if “long-term” means "
            "**about 12 months or more** and especially if it means **durable cardiometabolic benefit beyond "
            "weight loss**, rather than short-term biomarker changes. It is even firmer if “long-term "
            "cardiometabolic health” means **hard clinical outcomes** such as incident type 2 diabetes, "
            "myocardial infarction, stroke, cardiovascular death, or all-cause mortality, because trials "
            "powered for those endpoints are still largely absent."
        ),
        (
            "The strongest recent synthesis is a 2025 \\*BMJ* network meta-analysis of **99 randomized "
            "trials** including **6,582 adults**, which compared alternate-day fasting, time-restricted "
            "eating, whole-day fasting, continuous energy restriction, and ad-libitum diets on **intermediate "
            "cardiometabolic outcomes**. It found that all structured dieting approaches beat ad-libitum eating "
            "for weight loss, but **alternate-day fasting was the only intermittent fasting strategy that "
            "showed a benefit over continuous energy restriction for body weight**, and that advantage was "
            "**small** at about **1.29 kg** on average. The same review found **no differences** between "
            "intermittent fasting, continuous energy restriction, and ad-libitum diets for **HbA1c** or **HDL "
            "cholesterol**, and its overall conclusion was that intermittent fasting diets have **similar "
            "benefits** to continuous energy restriction for weight loss and cardiometabolic risk factors, with "
            "longer-duration trials still needed."
        ),
        (
            "That broad-parity conclusion is reinforced by two other 2025 syntheses. A meta-analysis in "
            "\\*Obesity Reviews* restricted to trials lasting **at least 6 months** found that, compared with "
            "continuous calorie restriction, intermittent fasting modestly reduced **fat mass**, **body-fat "
            "percentage**, and **diastolic blood pressure**, and slightly increased **HDL**, but showed **no "
            "other significant advantages**; the authors concluded the two strategies are **comparably "
            "effective** for body weight, adiposity, and cardiometabolic health markers."
        ),
        (
            "Another useful trial is the 2023 \\*Nature Medicine* study in adults at increased risk of type 2 "
            "diabetes, which tested a hybrid regimen: intermittent fasting plus **early time-restricted "
            "eating** versus calorie restriction and standard care. At **6 months**, the early-timed fasting "
            "approach improved **postprandial glucose tolerance** more than calorie restriction, but the "
            "between-group differences were **lost by month 18**."
        ),
    ])
    s6_ex = select_excerpts(s6_text, e1_terms, max_chars=2500)
    assert sum(len(c) for c in s6_ex) <= 2500
    assert "no differences** between intermittent fasting" in " ".join(s6_ex)

    # Real e1 S8 (3383200126d1) paragraphs including Background, Methods, Results (C13/C14), Conclusion.
    s8_text = "\n\n".join([
        (
            "**Background:** Intermittent fasting has gained increasing attention as an alternative to "
            "continuous calorie restriction for adults with overweight or obesity. Although short-term weight "
            "loss has been widely reported, its long-term effectiveness and ability to maintain weight "
            "reduction remain uncertain. This systematic review and meta-analysis evaluated whether "
            "intermittent fasting produces sustained weight loss over approximately 12 months or longer and "
            "whether it offers an advantage over conventional energy-restriction strategies."
        ),
        (
            "**Methods:** The review followed PRISMA 2020 principles. Twelve bibliographic databases, "
            "multidisciplinary platforms, and trial registries were searched from inception through 28 August "
            "2026 without publication-year restriction. Randomized controlled trials and eligible prospective "
            "long-term follow-up studies involving adults aged 18 years or older with overweight or obesity were "
            "included. Interventions comprised alternate-day fasting, intermittent energy restriction, 5:2 and "
            "4:3 regimens, and time-restricted eating. The primary outcome was change in body weight at "
            "approximately 12 months. Random-effects meta-analysis was used, with active calorie-restriction "
            "comparators analyzed separately from usual-care and passive controls."
        ),
        (
            "**Results:** Fifteen studies published between 2012 and 2026 were included, representing diverse "
            "fasting strategies, populations, and follow-up periods. Six randomized comparisons contributed "
            "directly to the primary comparator-restricted meta-analysis. Intermittent fasting produced a small "
            "but statistically significant additional reduction in body weight compared with active calorie "
            "restriction, with a pooled mean difference of −1.17 kg (95% CI −2.24 to −0.10; I²=0%). Most "
            "individual trials showed no statistically significant superiority of intermittent fasting, while the "
            "4:3 regimen produced the clearest advantage, with approximately 2.9 kg greater weight loss at 12 "
            "months. Long-term maintenance studies suggested that weight loss could persist after active "
            "intervention, although attrition and adherence were important limitations. Overall methodological "
            "quality was characterized mainly by some concerns, particularly missing outcome data and "
            "deviations from intended dietary regimens."
        ),
        (
            "**Conclusion:** Intermittent fasting is a valid long-term dietary option for adults with "
            "overweight or obesity and may provide a modest additional weight-loss benefit compared with "
            "continuous calorie restriction. However, current evidence does not support universal superiority. "
            "Its clinical value likely depends on fasting strategy, adherence, intervention intensity, patient "
            "preference, and long-term sustainability in routine clinical practice settings."
        ),
    ])
    s8_ex = select_excerpts(s8_text, e1_terms, max_chars=2500)
    s8_joined = " ".join(s8_ex)
    assert sum(len(c) for c in s8_ex) <= 2500
    assert "small but statistically significant additional reduction in body weight" in s8_joined
    assert "4:3 regimen produced the clearest advantage" in s8_joined


def test_trailing_bracket_url_cleanup():
    dirty = "https://masterofcode.com/blog/generative-ai-for-data-analytics]"
    clean = "https://masterofcode.com/blog/generative-ai-for-data-analytics"
    assert clean_url(dirty) == clean
    assert canonicalize_url(dirty) == canonicalize_url(clean)
    chosen = select_results([[{"url": dirty, "score": 0.9}]], max_sources=2)
    assert chosen[0]["url"] == clean


def test_userinfo_prefix_url_cleanup_preserves_path_at_handle():
    malformed = "https://medium.com@medium.com/data-science-clarity/ai-vs-data-analysts-in-2030-a5379b9343c6"
    expected = "https://medium.com/data-science-clarity/ai-vs-data-analysts-in-2030-a5379b9343c6"
    assert clean_url(malformed) == expected
    assert canonicalize_url(malformed) == canonicalize_url(expected)
    chosen = select_results([[{"url": malformed, "score": 0.8}]], max_sources=2)
    assert chosen[0]["url"] == expected
    # Path @handles (e.g. Medium author URLs) must be preserved.
    author_url = "https://medium.com/@rowan.b.sinclair/you-use-100-of-your-brain-thats-the-problem-213b2ac6dfb8"
    assert clean_url(author_url) == author_url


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


def test_excerpts_skip_zero_hit_tail_filler_when_positive_hits_exist():
    # Two relevant chunks leave ~50 chars in a 250-char budget — enough for a 45-char 0-hit filler line.
    rel1 = "Intermittent fasting trials show similar weight loss outcomes versus calorie restriction."
    rel2 = "Long-term adherence drives metabolic benefits in intermittent fasting study comparisons."
    filler = "Sign up for our weekly newsletter updates now"  # 45 chars, 0 query-term hits
    text = "\n\n".join([rel1, filler, rel2])
    ex = select_excerpts(text, query_terms("intermittent fasting calorie restriction weight loss", [], []),
                         max_chars=len(rel1) + len(rel2) + len(filler))
    assert rel1 in ex
    assert rel2 in ex
    assert filler not in ex


def test_excerpts_all_zero_hit_fallback_keeps_opening_paragraphs():
    p1 = "Cooking pasta takes about ten minutes in heavily salted boiling water on high heat."
    p2 = "Serve immediately with olive oil, freshly grated cheese, and cracked black pepper."
    ex = select_excerpts(f"{p1}\n\n{p2}", query_terms("quantum cryptography lattice", [], []), max_chars=250)
    assert ex == [p1, p2]
