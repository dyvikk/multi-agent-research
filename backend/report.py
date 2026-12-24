"""Report assembly. The LLM writes the prose; code builds the evidence/source sections so every
citation maps to a real claim, quote and URL, and problems are surfaced instead of hidden."""
import re

from backend.research.sanitize import clean_attr
from backend.schemas import EvidenceSummary, ResearchState, Stance, VerificationStatus as VS

_CITE = re.compile(r"\[(C\d+(?:\s*[,;]\s*C\d+)*)\]")


def _n(cid: str) -> int:
    return int(cid[1:])


def cited_claim_ids(md: str) -> list[str]:
    ids: list[str] = []
    for m in _CITE.finditer(md or ""):
        ids += [x.strip() for x in re.split(r"[,;]", m.group(1))]
    return ids


_APPENDIX_HEADS = ("\n## Evidence cited", "\n## Excluded claims", "\n## Appendix", "\n## Sources",
                   "\n## Citation problems")


def report_body(md: str) -> str:
    """The model-written prose only: everything above the code-generated appendix sections.
    Citations must be judged here, because the appendix deliberately lists excluded claims too."""
    md = md or ""
    cut = min((i for h in _APPENDIX_HEADS if (i := md.find(h)) != -1), default=len(md))
    return md[:cut]


def _q(text: str, n: int = 220) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def evidence_block(state: ResearchState, nonce: str) -> str:
    """Verified claims only, grouped by stance as untrusted-data-delimited items for the judge."""
    by_src = {s.id: s for s in state.sources}
    groups: dict[Stance, list[str]] = {Stance.supports: [], Stance.opposes: [], Stance.neutral: []}
    for c in state.claims:
        if c.verification_status != VS.supported:
            continue
        s = by_src.get(c.source_id)
        groups[c.stance].append(
            f'<claim_{nonce} id="{c.id}" stance="{c.stance.value}" type="{c.claim_type.value}" '
            f'quality="{s.quality.value if s else "unknown"}" weight="{c.weight}" cluster="{c.cluster_id}" '
            f'date="{clean_attr((s.published_date if s else "") or "unknown", 30)}" '
            f'secondhand="{str(c.is_secondhand).lower()}">{c.text}</claim_{nonce}>')
    if not any(groups.values()):
        return "(no verified claims)"
    labels = [
        (Stance.supports, "Supports (may be cited in ## Evidence for)"),
        (Stance.opposes, "Opposes (may be cited in ## Evidence against)"),
        (Stance.neutral, "Context / neutral (may be cited in ## Context ONLY, never in Evidence for/against)"),
    ]
    sections = []
    for stance, label in labels:
        items = "\n".join(groups[stance]) or "(none)"
        sections.append(f"### {label}\n{items}")
    return "\n\n".join(sections)


def _extract_section(md: str, heading: str) -> str:
    m = re.search(rf"(?im)^##\s+{re.escape(heading)}\s*$", md or "")
    if not m:
        return ""
    rest = (md or "")[m.end():]
    nxt = re.search(r"(?m)^##\s+", rest)
    return rest[:nxt.start()] if nxt else rest


def neutral_stance_violations(state: ResearchState, body: str) -> list[str]:
    """Flag neutral claims placed inside ## Evidence for or ## Evidence against."""
    by_id = {c.id: c for c in state.claims}
    issues: list[str] = []
    for heading in ("Evidence for", "Evidence against"):
        section = _extract_section(body, heading)
        if not section:
            continue
        bad = sorted({i for i in cited_claim_ids(section)
                      if i in by_id and by_id[i].stance == Stance.neutral}, key=_n)
        if bad:
            issues.append(f"cites neutral claim(s) in ## {heading}: {', '.join(bad)}")
    return issues


def summary_text(ev: EvidenceSummary) -> str:
    return (f"supporting weight {ev.pro_weight} from {ev.pro_clusters} independent cluster(s); "
            f"opposing weight {ev.con_weight} from {ev.con_clusters}; "
            f"evidence_sufficient={str(ev.evidence_sufficient).lower()}; "
            f"notes: {'; '.join(ev.notes) or 'none'}")


def _appendix(state: ResearchState, cited: set[str]) -> list[str]:
    by_src = {s.id: s for s in state.sources}
    out: list[str] = []
    shown = [c for c in state.claims if c.id in cited and c.verification_status == VS.supported]
    if shown:
        out += ["", "## Evidence cited", ""]
        for c in sorted(shown, key=lambda c: _n(c.id)):
            s = by_src.get(c.source_id)
            flags = f" ⚠ {', '.join(c.check_flags)}" if c.check_flags else ""
            out.append(f"- **[{c.id}]** ({c.stance.value} · {c.claim_type.value} · weight {c.weight} · "
                       f"cluster {c.cluster_id}) {c.text}{flags}")
            if s:
                out.append(f"  - Source [{s.id}] {s.title or s.domain} ({s.quality.value}): {s.url}")
            out.append(f"  - Quote (match {c.match_score}%): \"{_q(c.quote or '')}\"")
    excluded = [c for c in state.claims if c.verification_status != VS.supported]
    if excluded:
        out += ["", "## Excluded claims (not verified, not used as evidence)", ""]
        for c in sorted(excluded, key=lambda c: _n(c.id)):
            why = c.semantic_reason or ", ".join(c.check_flags) or "-"
            out.append(f"- [{c.id}] {c.verification_status.value}: {_q(c.text, 140)} ({why})")
    if state.pro_case or state.con_case:
        out += ["", "## Appendix: the two cases", ""]
        for title, case in (("Case for (answer: yes)", state.pro_case), ("Case against (answer: no)", state.con_case)):
            if case:
                out += [f"### {title}", "", case.argument.strip(), ""]
                if case.admitted_weaknesses:
                    out += ["Admitted weaknesses: " + "; ".join(case.admitted_weaknesses), ""]
    out += ["", "## Sources", ""]
    for s in state.sources:
        extra = f"; {len(s.injection_flags)} suspicious line(s) removed" if s.injection_flags else ""
        out.append(f"- [{s.id}] {s.title or s.domain}: {s.url} ({s.quality.value}; weight {s.weight}; "
                   f"{'full text' if s.has_full_text else 'snippet only'}; cluster {s.cluster_id}{extra})")
    if state.evidence:
        out += ["", f"> Evidence summary: {summary_text(state.evidence)}."]
    out += [">", "> Weights are heuristics (source type, recency, independence), not probabilities. Claims are "
            "checked by quote matching plus an LLM entailment check from the same model family; neither guarantees truth."]
    return out


def build_report(state: ResearchState, body: str) -> str:
    by_id = {c.id: c for c in state.claims}
    cited = cited_claim_ids(body)
    unknown = sorted({i for i in cited if i not in by_id}, key=_n)
    unverified = sorted({i for i in cited if i in by_id and by_id[i].verification_status != VS.supported}, key=_n)
    problems = []
    if unknown:
        problems.append(f"cites unknown claim IDs: {', '.join(unknown)}")
    if unverified:
        problems.append(f"cites claims that were not verified: {', '.join(unverified)}")
    if not cited:
        problems.append("contains no inline citations")
    problems += neutral_stance_violations(state, body)
    state.notes += [f"report {p}" for p in problems]
    out = [body.rstrip()]
    if state.evidence and any(n.startswith("weak_sources:") for n in state.evidence.notes):
        reason = next(n for n in state.evidence.notes if n.startswith("weak_sources:"))
        out = [f"> **Warning: weak sources.** ({reason}) Treat any conclusions as tentative.", ""] + out
    out += _appendix(state, set(cited))
    if problems:
        out += ["", "## Citation problems", ""] + [f"- The report {p}." for p in problems]
    return "\n".join(out)


def insufficient_report(state: ResearchState) -> str:
    counts: dict[str, int] = {}
    for c in state.claims:
        counts[c.verification_status.value] = counts.get(c.verification_status.value, 0) + 1
    detail = ", ".join(f"{k}: {v}" for k, v in sorted(counts.items())) or "no claims were extracted"
    body = ("## Summary\n\nNo claim could be verified against the retrieved sources, so this report offers no "
            f"conclusion. Claim outcomes: {detail}. This usually means the sources were thin, paywalled or "
            "off-topic, or that extracted quotes did not match the page text. Try rephrasing the question or "
            "rerunning with more sources.")
    return "\n".join([body] + _appendix(state, set()))
