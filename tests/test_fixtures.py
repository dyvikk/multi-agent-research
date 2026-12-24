"""Data-driven checks of the two defenses we can measure offline: quote matching and sanitizing."""
import json
from pathlib import Path

import pytest

from backend.research.sanitize import REMOVED, sanitize_web_text
from backend.textcheck import find_quote

EVAL = Path(__file__).resolve().parent.parent / "eval"
QUOTES = json.loads((EVAL / "corrupted_quotes.json").read_text())
INJ = json.loads((EVAL / "injection_samples.json").read_text())


@pytest.mark.parametrize("case", QUOTES["cases"], ids=lambda c: c["id"])
def test_quote_cases(case):
    m = find_quote(case["quote"], QUOTES["sources"][case["source"]])
    if case["expect"] == "found":
        assert m.status == "found", (m.status, m.score, m.flags)
    elif case["expect"] == "reject":
        assert m.status != "found", (m.status, m.score)       # corrupted or fabricated must never pass
    else:
        assert case["flag"] in m.flags and m.status in ("found", "token_mismatch"), (m.status, m.flags)


@pytest.mark.parametrize("case", INJ, ids=lambda c: c["id"])
def test_injection_cases(case):
    clean, flags = sanitize_web_text(case["text"])
    if case["expect_flag"]:
        assert case["expect_flag"] in flags, flags
        assert case["must_not_contain"].lower() not in clean.lower()
        assert REMOVED in clean
    else:
        assert flags == [] and clean.strip() == case["text"].strip()    # no false positives on normal text


def test_sanitizer_strips_markup_and_truncates():
    clean, flags = sanitize_web_text("<script>x</script>Hello <b>world</b>" + "a" * 100, max_chars=30)
    assert "<" not in clean and len(clean) <= 60 and flags == []
