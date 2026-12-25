from backend.schemas import (Claim, ClaimExtraction, ExtractedClaim, ClaimType, ResearchState, SemanticChecks,
                             SemanticVerdict, Source, Stance, Verdict, VerificationStatus as VS)
from backend.verification import apply_semantic, ingest_extraction, mechanical_check, pending_claims

SRC = Source(id="S1", url="https://a.com", canonical_url="a.com", text=(
    "The trial found the drug did not reduce mortality. Hospitalisation fell by 12 percentage points "
    "in the treated group, and the study enrolled 4,300 patients."))


def claim(text, quote):
    c = Claim(id="C1", text=text, quote=quote, source_id="S1")
    mechanical_check(c, SRC)
    return c


def test_found_and_passes():
    c = claim("The study enrolled 4,300 patients.", "the study enrolled 4,300 patients.")
    assert c.verification_status == VS.unchecked and c.match_score >= 88 and not c.check_flags


def test_quote_not_found_is_not_contradicted():
    c = claim("The drug halved mortality.", "the drug cut mortality by half in all patients overall")
    assert c.verification_status == VS.quote_not_found and "not_found" in c.check_flags


def test_short_quote_rejected():
    assert claim("x", "drug").check_flags == ["quote_too_short"]


def test_quote_with_wrong_number_rejected():
    c = claim("The study enrolled 4,300 patients.", "the study enrolled 4,800 patients.")
    assert c.verification_status == VS.quote_not_found and "token_mismatch" in c.check_flags


def test_claim_number_missing_from_quote():
    c = claim("Hospitalisation fell by 21 percentage points.", "Hospitalisation fell by 12 percentage points")
    assert c.verification_status == VS.insufficient
    assert any(f.startswith("claim_number_not_in_quote") for f in c.check_flags)


def test_unit_confusion_percent_vs_points_rejected():
    c = claim("Hospitalisation fell by 12 percent.", "Hospitalisation fell by 12 percentage points")
    assert c.verification_status == VS.insufficient


def test_negation_mismatch_is_flag_not_failure():
    c = claim("The drug reduced mortality.", "the drug did not reduce mortality")
    assert c.verification_status == VS.unchecked and "claim_quote_negation_mismatch" in c.check_flags


def test_semantic_applies_only_to_pending_and_missing_verdict_is_insufficient():
    s = ResearchState(question="q", sources=[SRC])
    a = claim("The study enrolled 4,300 patients.", "the study enrolled 4,300 patients.")
    a.id = "C1"
    b = claim("The drug halved mortality.", "the drug cut mortality by half in all patients overall")
    b.id = "C2"
    c3 = claim("The study enrolled 4,300 patients and more.", "the study enrolled 4,300 patients.")
    c3.id = "C3"
    s.claims = [a, b, c3]
    assert [c.id for c in pending_claims(s)] == ["C1", "C3"]
    apply_semantic(s, SemanticChecks(verdicts=[SemanticVerdict(claim_id="C1", verdict=Verdict.supports, reason="ok"),
                                               SemanticVerdict(claim_id="C2", verdict=Verdict.supports, reason="llm lies")]))
    st = {c.id: c.verification_status for c in s.claims}
    assert st == {"C1": VS.supported, "C2": VS.quote_not_found, "C3": VS.insufficient}   # LLM cannot rescue C2


def test_ingest_dedupes_caps_and_drops_unknown_sources():
    s = ResearchState(question="q", sources=[SRC])
    e = lambda q, sid="S1": ExtractedClaim(source_id=sid, claim="c", quote=q, stance=Stance.neutral,  # noqa: E731
                                           claim_type=ClaimType.fact, origin_name="")
    ingest_extraction(s, ClaimExtraction(claims=[e("quote one here"), e("QUOTE  one here"), e("q2"), e("q3"),
                                                 e("q4"), e("q5"), e("zz", "S7")]), max_claims=24)
    assert len(s.claims) == 4 and [c.id for c in s.claims] == ["C1", "C2", "C3", "C4"]   # dedupe + 4/source cap
    assert any("S7" in n for n in s.notes)


def test_verify_prompt_enforces_strict_intra_source_checking():
    from backend.pipeline import load_prompt
    prompt = load_prompt("verify", nonce="abcd1234", items="<item_abcd1234 id=\"C1\">x</item_abcd1234>")
    low = prompt.lower()
    assert "strictly intra-source" in low
    assert "pretraining knowledge" in low
    assert "fact-check" in low


def test_t1_s2_c2_and_s4_c4_pass_mechanical_and_accept_intra_source_support():
    s2 = Source(
        id="S2",
        url="https://example.com/s2",
        canonical_url="example.com/s2",
        text=(
            "A landmark 2013 randomized controlled trial published in *PLOS ONE* involving 700 arthritis "
            "patients found zero clinically significant difference between copper bracelets, magnetic "
            "wristbands, and placebo devices."
        ),
    )
    s4 = Source(
        id="S4",
        url="https://example.com/s4",
        canonical_url="example.com/s4",
        text=(
            "A landmark 2013 randomized controlled trial published in *PLOS ONE* involving 70 osteoarthritis "
            "patients found **zero statistically significant difference** between copper bracelets, magnetic "
            "bracelets, and placebo devices."
        ),
    )
    c2 = Claim(
        id="C2",
        source_id="S2",
        text="A landmark 2013 randomized controlled trial published in PLOS ONE with 700 arthritis patients found zero clinically significant difference between copper bracelets, magnetic wristbands, and placebo devices.",
        quote=s2.text,
    )
    c4 = Claim(
        id="C4",
        source_id="S4",
        text="A 2013 randomized controlled trial published in PLOS ONE involving 70 osteoarthritis patients found zero statistically significant difference between copper bracelets, magnetic bracelets, and placebo devices.",
        quote=s4.text,
    )
    mechanical_check(c2, s2)
    mechanical_check(c4, s4)
    assert c2.verification_status == VS.unchecked and not c2.check_flags
    assert c4.verification_status == VS.unchecked and not c4.check_flags
    st = ResearchState(question="Does wearing copper bracelets relieve arthritis pain?", sources=[s2, s4], claims=[c2, c4])
    apply_semantic(
        st,
        SemanticChecks(verdicts=[
            SemanticVerdict(claim_id="C2", verdict=Verdict.supports, reason="matches quote text verbatim"),
            SemanticVerdict(claim_id="C4", verdict=Verdict.supports, reason="matches quote text verbatim"),
        ]),
    )
    assert c2.verification_status == VS.supported
    assert c4.verification_status == VS.supported
