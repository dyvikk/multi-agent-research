"""Fact-checking: mechanical quote verification (textcheck) + batched semantic check (one LLM call).

Rules:
- A claim can only become 'supported' if (1) its quote is found in the source text, (2) the quote's
  numbers match the source, (3) the claim's numbers appear in the quote, AND (4) the semantic check
  says the quote supports the claim. Any mechanical failure is final; the LLM cannot override it.
- 'quote_not_found' is a mechanical result and is never reported as 'contradicted'.
- The semantic check is the same model family that extracted the claims, so its errors are
  correlated with the extractor's. It narrows the risk; it does not remove it.
"""
from backend.research.sanitize import clean_attr
from backend.schemas import (Claim, ClaimExtraction, ResearchState, SemanticChecks, Source, Stance, Verdict,
                             VerificationStatus as VS)
from backend.textcheck import check_claim_against_quote, find_quote, fmt_token, number_tokens

MIN_QUOTE_CHARS = 20
MAX_PER_SOURCE = 4


def ingest_extraction(state: ResearchState, ex: ClaimExtraction, max_claims: int) -> None:
    valid = {s.id for s in state.sources}
    per_source: dict[str, int] = {}
    seen: set[str] = set()
    state.claims = []
    for e in ex.claims:
        key = " ".join(e.quote.lower().split())
        if e.source_id not in valid:
            state.notes.append(f"dropped claim citing unknown source {e.source_id!r}")
        elif key in seen or not e.claim.strip():
            continue
        elif per_source.get(e.source_id, 0) >= MAX_PER_SOURCE or len(state.claims) >= max_claims:
            continue
        else:
            seen.add(key)
            per_source[e.source_id] = per_source.get(e.source_id, 0) + 1
            state.claims.append(Claim(
                id=f"C{len(state.claims) + 1}", text=e.claim.strip(), claim_type=e.claim_type, stance=e.stance,
                source_id=e.source_id, origin_name=e.origin_name.strip(), quote=e.quote.strip()))


def mechanical_check(claim: Claim, source: Source | None) -> None:
    claim.claim_tokens = [fmt_token(t) for t in number_tokens(claim.text)]
    claim.quote_tokens = [fmt_token(t) for t in number_tokens(claim.quote or "")]
    claim.check_flags = []
    claim.verification_status = VS.unchecked
    q = (claim.quote or "").strip()
    if source is None:
        claim.verification_status, claim.check_flags = VS.quote_not_found, ["unknown_source"]
        return
    if len(q) < MIN_QUOTE_CHARS:
        claim.verification_status, claim.check_flags = VS.quote_not_found, ["quote_too_short"]
        return
    m = find_quote(q, source.text)
    claim.match_score = round(m.score, 1)
    claim.matched_snippet = m.snippet[:500]
    claim.check_flags = list(m.flags)
    if m.status != "found":  # not_found, or found-but-numbers-differ-from-source
        claim.verification_status = VS.quote_not_found
        claim.check_flags.append(m.status)
        return
    tc = check_claim_against_quote(claim.text, q)
    if not tc.numbers_ok:
        claim.verification_status = VS.insufficient
        claim.check_flags += [f"claim_number_not_in_quote:{x}" for x in tc.missing_numbers]
        return
    if tc.negation_mismatch:
        claim.check_flags.append("claim_quote_negation_mismatch")


def run_mechanical(state: ResearchState) -> None:
    by_id = {s.id: s for s in state.sources}
    for c in state.claims:
        mechanical_check(c, by_id.get(c.source_id))


def pending_claims(state: ResearchState) -> list[Claim]:
    return [c for c in state.claims if c.verification_status == VS.unchecked]


def semantic_items(claims: list[Claim], nonce: str) -> str:
    out = []
    for c in claims:
        flags = clean_attr(",".join(c.check_flags))
        out.append(f'<item_{nonce} id="{c.id}" flags="{flags}">\nCLAIM: {c.text}\nQUOTE: {c.quote}\n</item_{nonce}>')
    return "\n\n".join(out)


_MAP = {Verdict.supports: VS.supported, Verdict.contradicts: VS.contradicted, Verdict.insufficient: VS.insufficient}


def apply_semantic(state: ResearchState, checks: SemanticChecks) -> None:
    got = {v.claim_id: v for v in checks.verdicts}
    for c in pending_claims(state):
        v = got.get(c.id)
        if v is None:
            c.verification_status, c.semantic_reason = VS.insufficient, "no verdict returned"
        else:
            c.verification_status, c.semantic_reason = _MAP[v.verdict], v.reason[:200]
