"""Cheap, LLM-free excerpt selection: keep only paragraphs relevant to the question."""
import re

_STOP = set("the and for are was were that this with from have has had not but can will its their "
            "they them what when where which who how why does did into than then about over more "
            "most some any all out our your you may might would could should been being also".split())


_MD_IMAGE_LINK_RE = re.compile(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)")
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_URL_RE = re.compile(r"https?://\S+")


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


def select_excerpts(text: str, query_terms: set[str], max_chars: int = 2500,
                    max_para_chars: int = 800) -> list[str]:
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if len(p.strip()) >= 40]
    paras = [p for p in raw_paras if not _is_boilerplate(p)] or raw_paras
    if not paras:
        return [text[:max_chars]] if text.strip() else []
    scored = [(len(_terms(p) & query_terms), i, p[:max_para_chars]) for i, p in enumerate(paras)]
    ranked = sorted(scored, key=lambda t: (-t[0], t[1]))
    if ranked[0][0] == 0:  # nothing overlaps: fall back to the opening of the page
        ranked = sorted(scored, key=lambda t: t[1])
    picked, used = [], 0
    for score, i, p in ranked:
        if used + len(p) > max_chars:
            continue
        picked.append((i, p))
        used += len(p)
    return [p for _, p in sorted(picked)]


def query_terms(question: str, subquestions: list[str], queries: list[str]) -> set[str]:
    return _terms(" ".join([question, *subquestions, *queries]))
