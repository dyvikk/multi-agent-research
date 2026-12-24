"""Automatic, mechanical eval metrics computed from a finished state. These measure traceability
and process health, NOT truth: a report can score perfectly here and still be wrong. The manual
columns in scores.csv (spot-checking claims against pages) remain necessary."""
from backend.report import cited_claim_ids, report_body
from backend.schemas import ResearchState, SourceQuality as Q, Stance, VerificationStatus as VS

AUTO_COLS = ["status", "mode", "n_claims", "n_supported", "supported_rate", "quote_not_found", "contradicted",
             "insufficient", "both_sides_supported", "citations_resolve", "n_clusters", "evidence_sufficient",
             "high_quality_share", "injection_flags", "llm_calls", "searches"]
MANUAL_COLS = ["spot_check_5_claims_pass", "uncertainty_stated", "question_type_handled",
               "false_premise_challenged", "notes"]


def auto_metrics(s: ResearchState) -> dict:
    n = len(s.claims)
    count = lambda st: sum(c.verification_status == st for c in s.claims)  # noqa: E731
    sup = [c for c in s.claims if c.verification_status == VS.supported]
    by_src = {x.id: x for x in s.sources}
    cited = cited_claim_ids(report_body(s.report_md))
    sup_ids = {c.id for c in sup}
    hq = [c for c in sup if by_src.get(c.source_id) and by_src[c.source_id].quality in (Q.primary_data, Q.peer_reviewed)]
    return {
        "status": s.status.value, "mode": s.mode, "n_claims": n, "n_supported": len(sup),
        "supported_rate": round(len(sup) / n, 3) if n else 0.0,
        "quote_not_found": count(VS.quote_not_found), "contradicted": count(VS.contradicted),
        "insufficient": count(VS.insufficient),
        "both_sides_supported": any(c.stance == Stance.supports for c in sup) and any(c.stance == Stance.opposes for c in sup),
        "citations_resolve": bool(cited) and all(i in sup_ids for i in cited),
        "n_clusters": s.evidence.total_clusters if s.evidence else 0,
        "evidence_sufficient": bool(s.evidence and s.evidence.evidence_sufficient),
        "high_quality_share": round(len(hq) / len(sup), 3) if sup else 0.0,
        "injection_flags": sum(len(x.injection_flags) for x in s.sources),
        "llm_calls": s.budget.llm_calls_used, "searches": s.budget.searches_used,
    }
