"""Mechanical text checks used by backend.verification.

Design rules:
- "quote not found" is a mechanical result. It is never labeled "contradicted".
- A fuzzy match only proves the quote exists. Numbers must also match exactly as
  normalized (value, unit) pairs, so "12%" vs "21%" fails even at a high fuzzy score.
- Negation-count differences are FLAGS for the semantic check, not hard failures.
- Spelled-out numbers ("twelve") are not parsed; flag those cases for review.
"""
import math
import re
from dataclasses import dataclass, field
from typing import NamedTuple, Optional

from rapidfuzz import fuzz

_SMART = str.maketrans({
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u2212": "-", "\u00a0": " ",
})


def _basic(text: str) -> str:
    t = text.translate(_SMART).lower()
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)  # markdown links -> anchor text
    return re.sub(r"\s+", " ", t).strip()


def normalize(text: str) -> str:
    """For fuzzy matching: lowercase, smart quotes, links, punctuation and whitespace removed.
    '%' becomes 'percent' so '23%' and '23 percent' match; decimal points, thousands commas,
    and leading minus signs before numbers/currency are kept."""
    t = _basic(text)
    t = t.replace("%", " percent ").replace("per cent", "percent")
    t = re.sub(r"[.,]+(?!\d)", " ", t)            # sentence punctuation, not 1.2 or 1,200
    t = re.sub(r"(?<![\w.])-(?=[$€₹£]?\d)", "\x00", t)  # preserve leading minus signs
    t = re.sub(r"[^\w\s$€₹£.,\x00]", " ", t)
    t = t.replace("\x00", "-")
    return re.sub(r"\s+", " ", t).strip()


# ---------------- numbers ----------------
class NumToken(NamedTuple):
    value: float
    unit: Optional[str]  # "percent" | "pp" | "USD" | "EUR" | "INR" | "GBP" | None
    raw: str  # mantissa as written, e.g. "12.4" or "42,300"


# Longer alternatives first: "percentage points" must precede "percent".
_NUM_RE = re.compile(
    r"(?<![\w.])(?P<sign>-)?(?:(?P<cur>[$€₹£])|(?:(?P<curp>usd|eur|inr|gbp)\s+))?(?P<num>\d[\d,]*(?:\.\d+)?)"
    r"(?:(?P<sym>%|[mbk]\b)"
    r"|\s?(?P<word>percentage points?|percent|per cent|trillion|billion|million|thousand"
    r"|terawatts?|gigawatts?|megawatts?|kilowatts?|bn|pp|tw|gw|mw|kw)\b)?"
    r"(?:\s(?P<curw>dollars?|usd|euros?|eur|rupees?|inr|pounds?|gbp)\b)?"
)
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "bn": 1e9,
          "billion": 1e9, "trillion": 1e12}
_POWER = {"terawatt": 1e12, "tw": 1e12, "gigawatt": 1e9, "gw": 1e9, "megawatt": 1e6, "mw": 1e6,
          "kilowatt": 1e3, "kw": 1e3}  # all normalised to watts, so GW vs TW stays distinct
_CUR_SYM = {"$": "USD", "€": "EUR", "₹": "INR", "£": "GBP"}
_CUR_WORD = {"dollar": "USD", "usd": "USD", "euro": "EUR", "eur": "EUR",
             "rupee": "INR", "inr": "INR", "pound": "GBP", "gbp": "GBP"}


def number_tokens(text: str) -> list[NumToken]:
    out: list[NumToken] = []
    for m in _NUM_RE.finditer(_basic(text)):
        raw = m.group("num").rstrip(",")
        try:
            value = float(raw.replace(",", ""))
        except ValueError:
            continue
        unit: Optional[str] = None
        tag = (m.group("sym") or m.group("word") or "")
        if tag in ("%", "percent", "per cent"):
            unit = "percent"
        elif tag.startswith("percentage point") or tag == "pp":
            unit = "pp"
        elif tag in _SCALE:
            value *= _SCALE[tag]
        elif tag.rstrip("s") in _POWER:
            value *= _POWER[tag.rstrip("s")]
            unit = "W"
        if m.group("sign"):
            value = -value
        cur = m.group("cur")
        curp = m.group("curp")
        curw = (m.group("curw") or "").rstrip("s")
        if cur:
            unit = unit or _CUR_SYM[cur]
        elif curp:
            unit = unit or _CUR_WORD.get(curp)
        elif curw:
            unit = unit or _CUR_WORD.get(curw)
        out.append(NumToken(value, unit, raw))
    return out


def _same(a: NumToken, b: NumToken) -> bool:
    return a.unit == b.unit and math.isclose(a.value, b.value, rel_tol=1e-9, abs_tol=1e-9)


def numbers_missing(needed: list[NumToken], available: list[NumToken]) -> list[NumToken]:
    """Tokens in `needed` that have no match in `available` (each available token used once)."""
    pool = list(available)
    missing = []
    for n in needed:
        for i, a in enumerate(pool):
            if _same(n, a):
                pool.pop(i)
                break
        else:
            missing.append(n)
    return missing


def fmt_token(t: NumToken) -> str:
    return f"{t.value:g}|{t.unit or '-'}"


def is_specific_number(t: NumToken) -> bool:
    """True for numbers distinctive enough to suggest two claims share an origin.
    Excludes years, round percentages and small round figures (2030, 50%, 10%, 100)."""
    if t.unit is None and float(t.value).is_integer() and 1900 <= t.value <= 2100 and "," not in t.raw:
        return False
    has_decimal = "." in t.raw
    if t.unit in ("percent", "pp"):
        return has_decimal or (t.value % 5 != 0)
    sig = t.raw.replace(",", "").replace(".", "").strip("0")
    return has_decimal or len(sig) >= 3


def shared_specific_numbers(text_a: str, text_b: str) -> list[NumToken]:
    a = [t for t in number_tokens(text_a) if is_specific_number(t)]
    b = [t for t in number_tokens(text_b) if is_specific_number(t)]
    return [t for t in a if not numbers_missing([t], b)]


# ---------------- negation ----------------
_NEG = {"not", "no", "never", "without", "hardly", "unlikely", "nor", "neither", "cannot", "none"}


_NEG_SPACE_CONTRACTIONS = re.compile(
    r"\b(?:is|are|was|were|do|does|did|has|have|had|could|would|should|must|might|need|ca|wo|sha|ai)n\s+t\b"
)


def negation_count(text: str) -> int:
    t = _basic(text)
    t = t.replace("can't", "cannot").replace("won't", "will not").replace("shan't", "shall not")
    t = re.sub(r"n't\b", " not", t)
    # normalize() strips apostrophes, turning "didn't" into "didn t" inside find_quote() spans.
    t = _NEG_SPACE_CONTRACTIONS.sub(" not", t)
    t = re.sub(r"\bfail(?:s|ed|ing)? to\b", " not ", t)
    t = re.sub(r"\bnot only\b", " ", t)  # "not only X but Y" is not a negation
    return sum(w in _NEG for w in re.findall(r"\b[a-z]+\b", t))


# ---------------- checks ----------------
@dataclass
class TokenCheck:
    missing_numbers: list[str] = field(default_factory=list)
    negation_mismatch: bool = False

    @property
    def numbers_ok(self) -> bool:
        return not self.missing_numbers


def token_check(needed_text: str, against_text: str) -> TokenCheck:
    """Do the numbers in needed_text appear (as normalized pairs) in against_text?
    Negation count differences are flagged, not failed."""
    missing = numbers_missing(number_tokens(needed_text), number_tokens(against_text))
    return TokenCheck([fmt_token(t) for t in missing],
                      negation_count(needed_text) != negation_count(against_text))


@dataclass
class QuoteMatch:
    status: str  # "found" | "not_found" | "token_mismatch"
    score: float
    snippet: str  # matched text, normalized form
    flags: list[str] = field(default_factory=list)


def _word_span(ns: str, start: int, end: int) -> str:
    start = ns.rfind(" ", 0, max(0, start)) + 1 if start > 0 else 0
    sp = ns.find(" ", min(len(ns), end))
    end = len(ns) if sp == -1 else sp
    return ns[start:end]


def find_quote(quote: str, source_text: str, threshold: float = 88.0) -> QuoteMatch:
    """Quote -> source. Fuzzy position match, then exact number check on the matched snippet."""
    nq, ns = normalize(quote), normalize(source_text)
    if not nq or not ns:
        return QuoteMatch("not_found", 0.0, "")
    al = fuzz.partial_ratio_alignment(nq, ns)
    # The alignment window is exactly len(quote) long, so it can clip the end of the match
    # when the source words differ in length ("23%" vs "23 percent"). Widen for number checks,
    # but check negation only on the un-margined word-aligned span to avoid neighboring sentences.
    margin = max(15, len(nq) // 4)
    snippet = _word_span(ns, al.dest_start - margin, al.dest_end + margin)
    if al.score < threshold:
        return QuoteMatch("not_found", al.score, snippet)
    tc = token_check(quote, snippet)
    neg_span = _word_span(ns, al.dest_start, al.dest_end)
    flags = ["negation_mismatch"] if negation_count(quote) != negation_count(neg_span) else []
    if not tc.numbers_ok:
        return QuoteMatch("token_mismatch", al.score, snippet,
                          flags + [f"missing_number:{m}" for m in tc.missing_numbers])
    return QuoteMatch("found", al.score, snippet, flags)


def check_claim_against_quote(claim: str, quote: str) -> TokenCheck:
    """Claim -> quote. Catches 'rose 12%' claimed from a quote that says 'rose 21%'."""
    return token_check(claim, quote)
