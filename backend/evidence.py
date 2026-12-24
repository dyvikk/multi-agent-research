"""Claim weighting, independence clustering and the evidence summary handed to the Judge.

Independence: sources are merged into one cluster (and then count once) when they share a domain,
trace to the same named origin, or contain claims with the same specific statistic. Five articles
quoting one BLS dataset are one piece of evidence. These rules are heuristics and will miss some
links and over-merge others.
"""
import re

from backend.schemas import ClaimType, EvidenceSummary, ResearchState, SourceQuality as Q, Stance, VerificationStatus
from backend.textcheck import shared_specific_numbers

TYPE_FACTOR = {ClaimType.fact: 1.0, ClaimType.opinion: 0.6, ClaimType.assumption: 0.5}
SECONDHAND_FACTOR = 0.8
MIN_CLUSTERS_FOR_SUFFICIENCY = 2  # arbitrary starting threshold; tune against the eval set
_GENERIC_ORIGINS = {"study", "a study", "report", "a report", "survey", "a survey", "researchers",
                    "experts", "analysts", "officials", "research", "data"}


def _supported(state: ResearchState):
    return [c for c in state.claims if c.verification_status == VerificationStatus.supported]


def assign_claim_weights(state: ResearchState) -> None:
    by_id = {s.id: s for s in state.sources}
    for c in state.claims:
        base = by_id[c.source_id].weight if c.source_id in by_id else 0.0
        c.is_secondhand = bool(c.origin_name.strip())
        c.weight = round(base * TYPE_FACTOR[c.claim_type] * (SECONDHAND_FACTOR if c.is_secondhand else 1.0), 3)


def _norm_origin(name: str) -> str:
    n = re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()
    return "" if n in _GENERIC_ORIGINS or len(n) < 4 else n


def cluster_sources(state: ResearchState) -> None:
    idx = {s.id: i for i, s in enumerate(state.sources)}
    parent = list(range(len(state.sources)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_domain: dict[str, int] = {}
    for i, s in enumerate(state.sources):
        if s.domain:
            union(i, by_domain.setdefault(s.domain, i))
    sup = [c for c in _supported(state) if c.source_id in idx]
    by_origin: dict[str, int] = {}
    for c in sup:
        o = _norm_origin(c.origin_name)
        if o:
            union(idx[c.source_id], by_origin.setdefault(o, idx[c.source_id]))
    for a in range(len(sup)):
        for b in range(a + 1, len(sup)):
            if sup[a].source_id != sup[b].source_id and shared_specific_numbers(sup[a].text, sup[b].text):
                union(idx[sup[a].source_id], idx[sup[b].source_id])

    labels: dict[int, str] = {}
    for i, s in enumerate(state.sources):
        root = find(i)
        s.cluster_id = labels.setdefault(root, f"K{len(labels) + 1}")
    for c in state.claims:
        c.cluster_id = next((s.cluster_id for s in state.sources if s.id == c.source_id), None)


def summarize(state: ResearchState) -> EvidenceSummary:
    sup = _supported(state)
    ev = EvidenceSummary(supported_claims=len(sup), unverified_claims=len(state.claims) - len(sup))
    for stance, w_attr, n_attr in ((Stance.supports, "pro_weight", "pro_clusters"),
                                   (Stance.opposes, "con_weight", "con_clusters")):
        best: dict[str, float] = {}
        for c in sup:
            if c.stance == stance and c.cluster_id:
                best[c.cluster_id] = max(best.get(c.cluster_id, 0.0), c.weight)
        setattr(ev, w_attr, round(sum(best.values()), 3))  # each cluster counts once, at its best claim
        setattr(ev, n_attr, len(best))
    ev.total_clusters = len({c.cluster_id for c in sup if c.cluster_id})
    ev.evidence_sufficient = ev.total_clusters >= MIN_CLUSTERS_FOR_SUFFICIENCY
    if sup and (ev.pro_clusters == 0 or ev.con_clusters == 0):
        side = "opposes" if ev.con_clusters == 0 else "supports"
        ev.notes.append(f"one_sided: no verified claim {side} the question as phrased")
    if sup and max(c.weight for c in sup) < 0.5:
        ev.notes.append("weak_sources: no verified claim has weight >= 0.5")
    else:
        by_src = {s.id: s for s in state.sources}
        has_hq = any(by_src.get(c.source_id) and by_src[c.source_id].quality in (Q.primary_data, Q.peer_reviewed)
                     for c in sup)
        if sup and not has_hq:
            ev.notes.append("weak_sources: high_quality_share is 0.0 (no primary_data or peer_reviewed source)")
    if not ev.evidence_sufficient:
        ev.notes.append(f"insufficient: {ev.total_clusters} independent evidence cluster(s); "
                        f"need {MIN_CLUSTERS_FOR_SUFFICIENCY}")
    return ev
