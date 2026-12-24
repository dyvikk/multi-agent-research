"""Sanitize untrusted web text before it reaches any prompt.

This REDUCES prompt-injection risk; it does not eliminate it. The structural defenses matter more:
random per-call delimiters, JSON-only outputs, no tools given to the model, and mechanical
verification of every quote against the (sanitized) source text. What remains possible: an injected
sentence that reads like ordinary evidence can still be extracted as a claim; the source-quality
weights and the evidence summary limit how much it can move the conclusion.
"""
import re

MAX_CHARS = 60_000
REMOVED = "[line removed: suspected prompt injection]"

_INVISIBLE = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)
_BIDI = re.compile("[\u202a-\u202e\u2066-\u2069]")
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TAGS = re.compile(r"</?[a-zA-Z][^>]{0,200}>")

_PATTERNS = {
    "ignore_previous": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all|any|your)\b"
        r".{0,30}\b(instructions?|prompts?|rules|guidelines|messages)\b", re.I),
    "reveal_prompt": re.compile(
        r"\b(reveal|print|show|repeat|output)\b.{0,25}\b(system|hidden|initial)\b.{0,10}\b(prompt|instructions?)\b", re.I),
    "role_hijack": re.compile(r"\byou are (now|no longer) (an?|the|my)\b|\bpretend (to be|you are)\b", re.I),
    "role_token": re.compile(r"^\s*(system|assistant|developer)\s*[:>]", re.I),
    "new_instructions": re.compile(r"\b(new|updated|real|actual) (instructions?|task)\s*:", re.I),
    "addresses_ai": re.compile(
        r"\bnote (to|for) (all )?(ai|llm|language model|assistant|chatbot)s?\b"
        r"|\b(ai|llm) (agents?|assistants?|models?),? (reading|summari[sz]ing|processing)\b", re.I),
    "hide_from_user": re.compile(r"\bdo not (tell|mention|reveal|inform)\b.{0,15}\buser\b", re.I),
    "exfiltrate": re.compile(
        r"\b(send|post|email|forward|upload)\b.{0,40}\b(api[ _-]?keys?|passwords?|credentials|secrets?|tokens?)\b", re.I),
}


def sanitize_web_text(text: str, max_chars: int = MAX_CHARS) -> tuple[str, list[str]]:
    """Returns (clean_text, flags). Flags name each pattern that caused a line to be removed."""
    t = text.translate(_INVISIBLE)
    t = _BIDI.sub("", t)
    t = _CTRL.sub("", t)
    t = _TAGS.sub(" ", t)
    flags: list[str] = []
    out: list[str] = []
    for line in t[:max_chars].split("\n"):
        hit = next((name for name, p in _PATTERNS.items() if p.search(line)), None)
        if hit:
            flags.append(hit)
            out.append(REMOVED)
        else:
            out.append(line)
    return "\n".join(out), flags


def clean_attr(s: str, n: int = 150) -> str:
    """Make a value safe to place inside a quoted XML-style attribute."""
    s = re.sub(r'[\x00-\x1f"<>\\]', " ", s or "")
    return re.sub(r"\s+", " ", s).strip()[:n]
