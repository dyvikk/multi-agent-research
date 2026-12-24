"""Pipeline: plan -> research -> excerpts -> extract -> verify -> weigh -> [advocates] -> report.

Two modes (state.mode):
  verified: single pass; the Judge/report step sees verified, weighted evidence only.   (4 LLM calls)
  debate:   adds one supporting and one opposing advocate before the Judge.             (6 LLM calls)
Debate is unproven to help: compare the modes on the eval set before trusting it.

State is saved after every step. Budgets are cumulative per session across resumes.
"""
import re
import secrets
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from backend.evidence import assign_claim_weights, cluster_sources, summarize
from backend.providers.base import LLM, BudgetedLLM, BudgetExceeded, ProviderUnavailable, QuotaExceeded
from backend.report import build_report, evidence_block, insufficient_report, summary_text
from backend.research.excerpts import query_terms, select_excerpts
from backend.research.sanitize import clean_attr, sanitize_web_text
from backend.research.source_quality import classify_domain, domain_of, source_weight
from backend.research.web_search import canonicalize_url, select_results
from backend.schemas import (AdvocateCase, Budget, ClaimExtraction, PlannedQuery, PlannerOutput, QueryPurpose,
                             ResearchState, RunStatus, SemanticChecks, Source)
from backend.storage import Store
from backend.verification import (apply_semantic, ingest_extraction, pending_claims, run_mechanical,
                                  semantic_items)

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
MODES = ("verified", "debate")
MAX_QUERIES = 8


@dataclass
class RunConfig:
    excerpt_chars: int = 2500
    max_claims: int = 24
    daily_llm_cap: int = 0  # 0 = off
    daily_search_cap: int = 0


@dataclass
class Ctx:
    llm: LLM
    searcher: object
    store: Store
    cfg: RunConfig


def load_prompt(name: str, **kw: str) -> str:
    text = (PROMPTS / f"{name}.md").read_text()
    for k, v in {**kw, "today": date.today().isoformat()}.items():
        text = text.replace("{{" + k + "}}", str(v))
    return text


def new_state(question: str, budget: Budget | None = None, mode: str = "debate") -> ResearchState:
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}")
    return ResearchState(question=question.strip(), budget=budget or Budget(), mode=mode)


def _nonce() -> str:
    return secrets.token_hex(4)  # unguessable per call, so page text cannot close our delimiters


# ---------------- steps ----------------
def plan_step(state: ResearchState, ctx: Ctx) -> None:
    plan = ctx.llm.generate_json(load_prompt("planner", question=state.question), PlannerOutput)
    have = {q.purpose for q in plan.queries}
    q = state.question.rstrip("?")
    if QueryPurpose.supporting not in have:  # never search one side only
        plan.queries.append(PlannedQuery(text=f"{q} evidence", purpose=QueryPurpose.supporting))
    if QueryPurpose.opposing not in have:
        plan.queries.append(PlannedQuery(text=f"{q} criticism evidence against", purpose=QueryPurpose.opposing))
    order = {QueryPurpose.supporting: 0, QueryPurpose.opposing: 0, QueryPurpose.base_rate: 1,
             QueryPurpose.background: 2}
    plan.queries = sorted(plan.queries, key=lambda x: order[x.purpose])[:MAX_QUERIES]
    state.plan = plan


def _live_allowed(state: ResearchState, ctx: Ctx) -> tuple[bool, str]:
    b = state.budget
    if b.searches_used >= b.max_searches:
        return False, (f"search budget reached ({b.searches_used}/{b.max_searches}); "
                       "resume with extra searches to continue")
    cap = ctx.cfg.daily_search_cap
    if cap and ctx.store.usage_today("search") >= cap:
        return False, f"daily search cap reached ({cap})"
    return True, ""


def research_step(state: ResearchState, ctx: Ctx) -> None:
    per_query: list[list[dict]] = []
    for pq in state.plan.queries:
        ok, why = _live_allowed(state, ctx)  # only consulted if the cache misses
        results, cached = ctx.searcher.search(pq.text, live_allowed=ok, blocked_reason=why)
        if not cached:
            state.budget.searches_used += 1
            ctx.store.log_usage(state.session_id, "tavily", "search", "research")
        per_query.append(results)
    state.sources = []
    for i, r in enumerate(select_results(per_query, state.budget.max_sources), 1):
        full = (r.get("raw_content") or "").strip()
        text, flags = sanitize_web_text(full or (r.get("content") or ""))
        quality = classify_domain(r["url"])
        has_full = len(full) > 500
        state.sources.append(Source(
            id=f"S{i}", url=r["url"], canonical_url=canonicalize_url(r["url"]),
            title=clean_attr(r.get("title", "")), domain=domain_of(r["url"]), quality=quality,
            published_date=r.get("published_date"), text=text, has_full_text=has_full,
            injection_flags=flags,
            weight=source_weight(quality, r.get("published_date"), has_full, len(flags))))


def excerpts_step(state: ResearchState, ctx: Ctx) -> None:
    terms = query_terms(state.question, state.plan.subquestions, [q.text for q in state.plan.queries])
    for s in state.sources:
        s.excerpts = select_excerpts(s.text, terms, max_chars=ctx.cfg.excerpt_chars)


def _sources_block(state: ResearchState, nonce: str) -> str:
    parts = []
    for s in state.sources:
        body = "\n".join(s.excerpts) or "(no text available)"
        parts.append(f'<source_{nonce} id="{s.id}" url="{clean_attr(s.url)}" quality="{s.quality.value}" '
                     f'title="{clean_attr(s.title)}">\n{body}\n</source_{nonce}>')
    return "\n\n".join(parts)


def extract_step(state: ResearchState, ctx: Ctx) -> None:
    if not state.sources:
        raise RuntimeError("No sources were collected; cannot extract claims.")
    nonce = _nonce()
    prompt = load_prompt("extract", question=state.question, question_type=state.plan.question_type.value,
                         nonce=nonce, max_claims=ctx.cfg.max_claims, sources=_sources_block(state, nonce))
    ingest_extraction(state, ctx.llm.generate_json(prompt, ClaimExtraction), ctx.cfg.max_claims)


def verify_step(state: ResearchState, ctx: Ctx) -> None:
    run_mechanical(state)  # mechanical failures are final; the LLM cannot override them
    pending = pending_claims(state)
    if pending:
        nonce = _nonce()
        prompt = load_prompt("verify", nonce=nonce, items=semantic_items(pending, nonce))
        apply_semantic(state, ctx.llm.generate_json(prompt, SemanticChecks))


def weigh_step(state: ResearchState, ctx: Ctx) -> None:
    cluster_sources(state)
    assign_claim_weights(state)
    state.evidence = summarize(state)


_SIDES = {"pro": ("supporting", "the answer to the question, read literally, is YES / true"),
          "con": ("opposing", "the answer to the question, read literally, is NO / false")}


def advocate_step(state: ResearchState, ctx: Ctx, side: str) -> None:
    if not state.evidence or not state.evidence.evidence_sufficient:
        state.notes.append(f"advocate_{side} skipped: evidence insufficient")
        return
    name, goal = _SIDES[side]
    nonce = _nonce()
    prompt = load_prompt("advocate", side_name=name, side_goal=goal, question=state.question,
                         question_type=state.plan.question_type.value, nonce=nonce,
                         evidence=evidence_block(state, nonce))
    case = ctx.llm.generate_json(prompt, AdvocateCase)
    case.side = side
    valid = {c.id for c in state.claims if c.verification_status.value == "supported"}
    bad = [i for i in case.cited_claim_ids if i not in valid]
    if bad:
        state.notes.append(f"advocate_{side} cited invalid claim IDs: {', '.join(bad)}")
    case.cited_claim_ids = [i for i in case.cited_claim_ids if i in valid]
    setattr(state, f"{side}_case", case)


def _advocates_text(state: ResearchState) -> str:
    if state.mode != "debate":
        return "(none: single-pass mode)"
    if not (state.pro_case or state.con_case):
        return "(none: advocates skipped due to insufficient evidence)"
    parts = []
    for label, case in (("FOR (answer yes)", state.pro_case), ("AGAINST (answer no)", state.con_case)):
        if case:
            weak = "; ".join(case.admitted_weaknesses) or "none stated"
            parts.append(f"{label}:\n{case.argument.strip()}\nAdmitted weaknesses: {weak}")
    return "\n\n".join(parts)


def report_step(state: ResearchState, ctx: Ctx) -> None:
    if not state.sources:
        raise RuntimeError("No sources were collected; cannot write a report.")
    ev = state.evidence
    if not ev or ev.supported_claims == 0:  # nothing verified: do not ask a model to write conclusions
        state.report_md = insufficient_report(state)
        return
    nonce = _nonce()
    prompt = load_prompt(
        "report", question=state.question, question_type=state.plan.question_type.value, nonce=nonce,
        summary=summary_text(ev), evidence=evidence_block(state, nonce), advocates=_advocates_text(state))
    state.report_md = build_report(state, ctx.llm.generate_text(prompt))


def steps_for(mode: str):
    steps = [("plan", plan_step), ("research", research_step), ("excerpts", excerpts_step),
             ("extract", extract_step), ("verify", verify_step), ("weigh", weigh_step)]
    if mode == "debate":
        steps += [("advocate_pro", lambda s, c: advocate_step(s, c, "pro")),
                  ("advocate_con", lambda s, c: advocate_step(s, c, "con"))]
    return steps + [("report", report_step)]


# ---------------- runner ----------------
def run_pipeline(state: ResearchState, llm: LLM, searcher, store: Store, cfg: RunConfig | None = None) -> ResearchState:
    cfg = cfg or RunConfig()
    budgeted = BudgetedLLM(llm, state.budget, store, state.session_id, cfg.daily_llm_cap)
    ctx = Ctx(budgeted, searcher, store, cfg)
    state.status = RunStatus.running
    store.save_state(state)
    current = "-"
    try:
        for name, fn in steps_for(state.mode):
            current = name
            if name in state.completed_steps:
                continue
            budgeted.step = name
            fn(state, ctx)
            state.completed_steps.append(name)
            store.save_state(state)
        state.status = RunStatus.done
    except (BudgetExceeded, QuotaExceeded, ProviderUnavailable) as e:
        state.status = RunStatus.paused
        state.errors.append(f"paused at '{current}': {e}")
    except Exception as e:  # noqa: BLE001 - record and surface any other failure
        state.status = RunStatus.failed
        state.errors.append(f"failed at '{current}': {type(e).__name__}: {e}")
    store.save_state(state)
    return state


def resume(state: ResearchState, llm, searcher, store, cfg: RunConfig | None = None,
           extra_llm_calls: int = 0, extra_searches: int = 0) -> ResearchState:
    """Continue remaining steps. Budgets are CUMULATIVE: usage is not reset. To continue past a
    budget pause, raise the caps explicitly; the extension is recorded in state.notes."""
    if extra_llm_calls or extra_searches:
        state.budget.max_llm_calls += extra_llm_calls
        state.budget.max_searches += extra_searches
        state.notes.append(f"budget raised on resume: +{extra_llm_calls} LLM calls, +{extra_searches} searches")
    return run_pipeline(state, llm, searcher, store, cfg)


def debate_from_verified(state: ResearchState) -> ResearchState:
    """Build the debate-mode follow-up using exactly the verified run's evidence.

    This is used for a fair mode comparison: planner/search/extraction/verification work is
    shared, then the debate run adds only its advocates and report. The clone has its own ID.
    """
    if state.mode != "verified" or state.status != RunStatus.done or "weigh" not in state.completed_steps:
        raise ValueError("a completed verified run is required for a paired debate comparison")
    paired = state.model_copy(deep=True)
    paired.session_id = new_state(state.question, mode="debate").session_id
    paired.mode = "debate"
    paired.status = RunStatus.queued
    paired.pro_case = None
    paired.con_case = None
    paired.report_md = ""
    paired.errors = []
    paired.completed_steps = [step for step in paired.completed_steps if step != "report"]
    paired.notes.append(f"paired comparison reused verified evidence from session {state.session_id}")
    return paired
