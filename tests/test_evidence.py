from datetime import datetime

from backend.evidence import assign_claim_weights, cluster_sources, summarize
from backend.research.source_quality import classify_domain, source_weight
from backend.schemas import (Claim, ClaimType, ResearchState, Source, SourceQuality as Q, Stance,
                             VerificationStatus as VS)


def mk(sources, claims):
    s = ResearchState(question="q")
    for sid, domain, quality in sources:
        s.sources.append(Source(id=sid, url=f"https://{domain}/x", canonical_url=domain, domain=domain,
                                quality=quality, weight=source_weight(quality, None, True)))
    for i, (src, text, stance, origin) in enumerate(claims, 1):
        s.claims.append(Claim(id=f"C{i}", text=text, source_id=src, stance=stance, origin_name=origin,
                              verification_status=VS.supported))
    return s


def run(s):
    cluster_sources(s)
    assign_claim_weights(s)
    s.evidence = summarize(s)
    return s


def clusters(s):
    return {x.id: x.cluster_id for x in s.sources}


def test_independent_sources_get_separate_clusters():
    s = run(mk([("S1", "a.com", Q.news), ("S2", "b.com", Q.news)],
               [("S1", "Jobs rose 12.4% last year.", Stance.supports, ""),
                ("S2", "Hiring fell in some sectors.", Stance.opposes, "")]))
    assert clusters(s)["S1"] != clusters(s)["S2"] and s.evidence.total_clusters == 2


def test_same_domain_same_origin_and_shared_statistic_merge():
    s = run(mk([("S1", "a.com", Q.news), ("S2", "a.com", Q.news)], [("S1", "x", Stance.supports, "")]))
    assert clusters(s)["S1"] == clusters(s)["S2"]                                   # same domain
    s = run(mk([("S1", "a.com", Q.news), ("S2", "b.com", Q.blog)],
               [("S1", "Growth is strong.", Stance.supports, "Bureau of Labor Statistics"),
                ("S2", "Growth is strong too.", Stance.supports, "bureau of labor statistics")]))
    assert clusters(s)["S1"] == clusters(s)["S2"]                                   # same named origin
    s = run(mk([("S1", "a.com", Q.news), ("S2", "b.com", Q.news)],
               [("S1", "Employment rose 12.4% overall.", Stance.supports, ""),
                ("S2", "A 12.4% rise in employment was reported.", Stance.supports, "")]))
    assert clusters(s)["S1"] == clusters(s)["S2"]                                   # same specific statistic


def test_round_numbers_and_generic_origins_do_not_merge():
    s = run(mk([("S1", "a.com", Q.news), ("S2", "b.com", Q.news)],
               [("S1", "About 50% of firms adopted it by 2030.", Stance.supports, "a study"),
                ("S2", "Roughly 50% of firms by 2030 may adopt it.", Stance.opposes, "a study")]))
    assert clusters(s)["S1"] != clusters(s)["S2"]


def test_cluster_counts_once_at_best_weight_and_notes():
    s = run(mk([("S1", "a.com", Q.primary_data), ("S2", "a.com", Q.blog)],
               [("S1", "A.", Stance.supports, ""), ("S2", "B.", Stance.supports, "")]))
    ev = s.evidence
    assert ev.pro_clusters == 1 and ev.pro_weight == max(c.weight for c in s.claims)   # not the sum
    assert not ev.evidence_sufficient and any(n.startswith("insufficient") for n in ev.notes)
    assert any(n.startswith("one_sided") for n in ev.notes)


def test_claim_type_and_secondhand_lower_weight():
    s = run(mk([("S1", "a.com", Q.primary_data)], [("S1", "A.", Stance.supports, ""),
                                                    ("S1", "B.", Stance.supports, "Some Agency")]))
    s.claims[0].claim_type = ClaimType.opinion
    assign_claim_weights(s)
    assert s.claims[1].is_secondhand and s.claims[1].weight < s.sources[0].weight
    assert s.claims[0].weight == round(s.sources[0].weight * 0.6, 3)      # opinion factor
    assert s.claims[1].weight == round(s.sources[0].weight * 0.8, 3)      # secondhand factor


def test_unsupported_claims_never_count():
    s = mk([("S1", "a.com", Q.news)], [("S1", "x", Stance.supports, "")])
    s.claims[0].verification_status = VS.quote_not_found
    s = run(s)
    assert s.evidence.supported_claims == 0 and s.evidence.pro_weight == 0


def test_source_classification_and_weights():
    assert classify_domain("https://medium.com/@x/post") == Q.blog
    assert classify_domain("https://acme.com/pricing") == Q.vendor
    assert classify_domain("https://www.mckinsey.com/insights") == Q.vendor
    assert classify_domain("https://cs.stanford.edu/paper") == Q.institutional
    assert classify_domain("https://www.bls.gov/ooh") == Q.primary_data
    assert classify_domain("https://unknown-site.io/a") == Q.unknown
    now = datetime(2026, 12, 21)
    fresh = source_weight(Q.news, "2026-06-01", True, now=now)
    old = source_weight(Q.news, "2015-06-01", True, now=now)
    assert fresh > old
    assert source_weight(Q.primary_data, None, True) > source_weight(Q.blog, None, True)
    assert source_weight(Q.news, None, False) < source_weight(Q.news, None, True)        # snippet-only penalty
    assert source_weight(Q.news, None, True, 2) < source_weight(Q.news, None, True, 0)   # injection penalty


def test_zero_high_quality_share_always_produces_weak_source_warning():
    from backend.evalmetrics import auto_metrics
    from backend.report import build_report

    # Institutional + preprint sources have weight >= 0.5 (0.63 and 0.54) yet high_quality_share == 0.0.
    s = run(mk([("S1", "bath.ac.uk", Q.institutional), ("S2", "arxiv.org", Q.preprint)],
               [("S1", "Result A.", Stance.supports, ""),
                ("S2", "Result B.", Stance.opposes, "")]))
    assert max(c.weight for c in s.claims) >= 0.5
    assert auto_metrics(s)["high_quality_share"] == 0.0
    assert any(n.startswith("weak_sources:") for n in s.evidence.notes)
    md = build_report(s, "## Summary\n\nSummary [C1][C2].")
    assert md.startswith("> **Warning: weak sources.**")
    assert "high_quality_share is 0.0" in md
