"""Cheap, LLM-free excerpt selection: keep only paragraphs relevant to the question."""
import re

_STOP = set("the and for are was were that this with from have has had not but can will its their "
            "they them what when where which who how why does did into than then about over more "
            "most some any all out our your you may might would could should been being also".split())


_MD_IMAGE_LINK_RE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+")
# CJK, Kana, Hangul, Cyrillic, Arabic, Devanagari, Thai scripts (not Latin accented chars or currency).
_NON_LATIN_CLASS = (r"[\u0400-\u04ff\u0600-\u06ff\u0900-\u097f\u0e00-\u0e7f"
                     r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
_NON_LATIN_RE = re.compile(_NON_LATIN_CLASS)
_NON_LATIN_RUN_RE = re.compile(rf"{_NON_LATIN_CLASS}+")


def _is_non_english_script(p: str) -> bool:
    """True when non-Latin script characters exceed 20% of a line's letters.
    Allows occasional single non-Latin words/terms inside English prose."""
    non_latin = len(_NON_LATIN_RE.findall(p))
    if non_latin == 0:
        return False
    letters = sum(1 for ch in p if ch.isalpha())
    if letters == 0:
        return False
    return (non_latin / letters) > 0.2


def _terms(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in _STOP}


def _is_boilerplate(p: str) -> bool:
    """True for URL-heavy navigation/download boilerplate lines (e.g. ResearchGate links)
    and short markdown heading banners."""
    stripped = _MD_IMAGE_LINK_RE.sub(" ", p)
    stripped = _MD_IMAGE_RE.sub(" ", stripped)
    stripped = _MD_LINK_RE.sub(r" \1 ", stripped)
    stripped = _URL_RE.sub(" ", stripped)
    stripped = re.sub(r"\s+", " ", stripped).strip()
    if len(stripped) < 40:
        return True
    if p.startswith("#") and len(stripped) < 80:
        return True
    # More than half of the line is URL/markdown markup rather than readable prose.
    if len(stripped) < len(p) * 0.5:
        return True
    return False


_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_MIXED_SCRIPT_SPLIT_RE = re.compile(rf"(?<=[.!?])(?:\s+|(?={_NON_LATIN_CLASS}))")


def _strip_non_english_sentences(p: str) -> str:
    """Drop sentences with heavy non-Latin script or multiple embedded non-Latin fragments,
    while preserving surrounding English sentences and single foreign words."""
    if not _NON_LATIN_RE.search(p):
        return p
    if _is_non_english_script(p):
        return ""
    sentences = [s.strip() for s in _MIXED_SCRIPT_SPLIT_RE.split(p) if s.strip()]
    kept = [
        s for s in sentences
        if not _is_non_english_script(s) and len(_NON_LATIN_RUN_RE.findall(s)) < 2
    ]
    return " ".join(kept)


def _split_word_boundary(text: str, max_chars: int) -> list[str]:
    """Last-resort split on whitespace when a single sentence exceeds max_chars."""
    words = text.split()
    chunks: list[str] = []
    cur = ""
    for w in words:
        candidate = f"{cur} {w}" if cur else w
        if cur and len(candidate) > max_chars:
            chunks.append(cur)
            cur = w
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    return chunks


def _split_long_paragraph(p: str, max_para_chars: int) -> list[str]:
    """Split a paragraph longer than max_para_chars at sentence boundaries (no mid-word cuts)."""
    if len(p) <= max_para_chars:
        return [p]
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(p) if s.strip()]
    chunks: list[str] = []
    cur = ""
    for sent in sentences:
        if len(sent) > max_para_chars:
            if cur:
                chunks.append(cur)
                cur = ""
            chunks.extend(_split_word_boundary(sent, max_para_chars))
            continue
        candidate = f"{cur} {sent}" if cur else sent
        if cur and len(candidate) > max_para_chars:
            chunks.append(cur)
            cur = sent
        else:
            cur = candidate
    if cur:
        chunks.append(cur)
    return chunks


def select_excerpts(text: str, query_terms: set[str], max_chars: int = 2500,
                    max_para_chars: int = 800) -> list[str]:
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if len(p.strip()) >= 40]
    english_paras = [
        cleaned for p in raw_paras
        if len(cleaned := _strip_non_english_sentences(p)) >= 40
    ]
    if not english_paras:
        return []
    paras = [p for p in english_paras if not _is_boilerplate(p)] or english_paras
    if not paras:
        return _split_word_boundary(text.strip(), max_chars)[:1] if text.strip() else []
    # Score each paragraph on its full text before splitting so sentence-boundary chunking
    # never penalizes a long relevant paragraph relative to shorter unsplit paragraphs.
    scored: list[tuple[int, int, int, str]] = []
    idx = 0
    for p in paras:
        parent_hits = len(_terms(p) & query_terms)
        for chunk in _split_long_paragraph(p, max_para_chars):
            scored.append((parent_hits, len(_terms(chunk) & query_terms), idx, chunk))
            idx += 1
    ranked = sorted(scored, key=lambda t: (-t[0], -t[1], t[2]))
    has_positive_hits = ranked[0][0] > 0
    if not has_positive_hits:  # nothing overlaps: fall back to the opening of the page
        ranked = sorted(scored, key=lambda t: t[2])
    picked, used = [], 0
    for _, chunk_hits, i, p in ranked:
        if has_positive_hits and chunk_hits == 0:
            continue
        if used + len(p) > max_chars:
            continue
        picked.append((i, p))
        used += len(p)
    return [p for _, p in sorted(picked)]


def query_terms(question: str, subquestions: list[str], queries: list[str]) -> set[str]:
    return _terms(" ".join([question, *subquestions, *queries]))
