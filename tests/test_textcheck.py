import pytest

from backend.textcheck import (check_claim_against_quote, find_quote, fmt_token, is_specific_number,
                               negation_count, normalize, number_tokens, shared_specific_numbers)


def nums(s):
    return [fmt_token(t) for t in number_tokens(s)]


def test_percent_vs_percentage_points_stay_distinct():
    assert nums("rose 12%") == ["12|percent"]
    assert nums("rose 12 percent") == ["12|percent"]
    assert nums("rose 12 per cent") == ["12|percent"]
    assert nums("rose 12 percentage points") == ["12|pp"]   # regex-ordering bug regression


@pytest.mark.parametrize("a,b", [("$1.2B", "1.2 billion dollars"), ("1,200", "1200"),
                                 ("₹5 million", "5m INR")])
def test_equivalent_forms_match(a, b):
    assert nums(a) == nums(b)


def test_negation():
    assert negation_count("not only faster but cheaper") == 0
    assert negation_count("it isn't growing") == 1
    assert negation_count("it can't scale") == 1
    assert negation_count("they failed to deliver") == 1
    assert negation_count("never, without, hardly") == 3


def test_normalize_smart_quotes_and_links():
    a = normalize("Analysts\u2019 jobs \u201cgrew\u201d [per the BLS](https://bls.gov/x) in 2024.")
    b = normalize("analysts' jobs \"grew\" per the bls in 2024")
    assert a == b


SOURCE = ("Intro text here. According to the report, employment of data analysts is projected to "
          "grow 23 percent from 2023 to 2033, much faster than the average for all occupations. "
          "More text follows about other topics entirely.")


def test_quote_found_despite_formatting():
    q = "employment of data analysts is projected to grow 23% from 2023 to 2033"
    m = find_quote(q, SOURCE)
    assert m.status == "found" and m.score >= 88


def test_quote_not_found_is_not_contradicted():
    m = find_quote("analyst employment will collapse by half within five years", SOURCE)
    assert m.status == "not_found"


@pytest.mark.parametrize("bad", [
    "employment of data analysts is projected to grow 32 percent from 2023 to 2033",   # digit swap
    "employment of data analysts is projected to grow 23 percent from 2023 to 2043",   # year change
    "employment of data analysts is projected to grow 23 percentage points from 2023 to 2033",  # unit
])
def test_high_fuzzy_score_but_wrong_numbers_fails(bad):
    m = find_quote(bad, SOURCE)
    assert m.status == "token_mismatch", (m.status, m.score)


def test_dropped_not_is_flagged():
    src = "The study found that the treatment did not reduce mortality in the trial group."
    m = find_quote("the treatment did reduce mortality in the trial group", src)
    assert m.status in ("found", "token_mismatch") and "negation_mismatch" in m.flags


def test_claim_vs_quote():
    quote = "employment is projected to grow 21 percent"
    assert not check_claim_against_quote("analyst jobs rose 12%", quote).numbers_ok
    assert check_claim_against_quote("analyst jobs will grow 21%", quote).numbers_ok


def test_specific_number_rule_for_clustering():
    tok = lambda s: number_tokens(s)[0]  # noqa: E731
    assert is_specific_number(tok("12.4%"))
    assert is_specific_number(tok("$1.2B"))
    assert is_specific_number(tok("42,300"))
    assert not is_specific_number(tok("2030"))
    assert not is_specific_number(tok("50%"))
    assert not is_specific_number(tok("10%"))
    assert not is_specific_number(tok("100"))
    assert shared_specific_numbers("rose 12.4% in 2030", "up 12.4%; target 50% by 2030")[0].value == 12.4
    assert shared_specific_numbers("by 2030, 50%", "by 2030, 50%") == []


def test_negative_numbers_and_prefix_currency():
    assert nums("-5%") == ["-5|percent"]
    assert nums("-$5M") == ["-5e+06|USD"]
    assert nums("10-15%") == ["10|-", "15|percent"]  # range hyphen is not a minus sign
    assert nums("USD 500") == ["500|USD"]


def test_unicode_minus_matches_ascii_minus_and_keeps_sign_strict():
    assert nums("\u22121.17 kg") == nums("-1.17 kg") == ["-1.17|-"]
    assert nums("95% CI \u22122.24 to \u22120.10") == nums("95% CI -2.24 to -0.10")
    assert check_claim_against_quote(
        "pooled mean difference of -1.17 kg (95% CI -2.24 to -0.10)",
        "pooled mean difference of \u22121.17 kg (95% CI \u22122.24 to \u22120.10)",
    ).numbers_ok
    src = "mean difference of \u22121.17 kg (95% CI \u22122.24 to \u22120.10)"
    assert find_quote("mean difference of -1.17 kg (95% CI -2.24 to -0.10)", src).status == "found"
    src_pct = "weight loss was -7.6% body weight versus -5.0% for control."
    assert find_quote("weight loss was -7.6% body weight versus -5.0%", src_pct).status == "found"
    assert find_quote("weight loss was 7.6% body weight versus 5.0%", src_pct).status == "token_mismatch"
    # Sign must stay strict: -5 must NOT match 5.
    assert not check_claim_against_quote("changed by -5%", "changed by 5%").numbers_ok
    assert not check_claim_against_quote("changed by \u22125%", "changed by 5%").numbers_ok
    assert nums("-5") != nums("5")


def test_adjacent_negation_in_margin_does_not_flag_quote():
    src = "Analysts did not expect a drop. Employment grew 23 percent from 2023 to 2033."
    m = find_quote("Employment grew 23 percent from 2023 to 2033", src)
    assert m.status == "found" and "negation_mismatch" not in m.flags


def test_contraction_negation_survives_normalization_in_find_quote():
    src = "The trial found that the treatment didn't reduce mortality in the study group."
    # Exact contraction quote must NOT false-positive.
    same = find_quote("the treatment didn't reduce mortality in the study group", src)
    assert same.status == "found" and "negation_mismatch" not in same.flags
    # Quote expanded to "did not" must match "didn't".
    expanded = find_quote("the treatment did not reduce mortality in the study group", src)
    assert expanded.status == "found" and "negation_mismatch" not in expanded.flags
    # Quote dropping the contracted negation MUST be flagged.
    dropped = find_quote("the treatment did reduce mortality in the study group", src)
    assert dropped.status == "found" and "negation_mismatch" in dropped.flags
    assert negation_count("it isn t growing") == 1
    assert negation_count("they ca n t scale") == 0  # sanity: only standard contraction tokens
    assert negation_count("they can t scale") == 1
