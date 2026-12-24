import re

import pytest

from backend.pipeline import RunConfig, debate_from_verified, new_state, resume, run_pipeline
from backend.providers.base import BudgetedLLM, BudgetExceeded, ProviderUnavailable, QuotaExceeded
from backend.schemas import (AdvocateCase, Budget, ClaimExtraction, PlannedQuery, PlannerOutput, QueryPurpose,
                             RunStatus, SemanticChecks, Verdict, VerificationStatus as VS)
from backend.storage import Store
from tests.fakes import FakeLLM, FakeSearcher

QUESTION = "Will AI replace data analysts by 2030?"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.db")


def status_of(s):
    return {c.id: c.verification_status for c in s.claims}


def test_debate_happy_path(store):
    llm = FakeLLM()
    s = run_pipeline(new_state(QUESTION, mode="debate"), llm, FakeSearcher(), store)
    assert s.status == RunStatus.done, s.errors
    assert llm.calls == ["PlannerOutput", "ClaimExtraction", "SemanticChecks", "AdvocateCase", "AdvocateCase", "text"]
    assert s.budget.llm_calls_used == 6
    st = status_of(s)
    assert st["C1"] == st["C2"] == VS.supported
    assert st["C3"] == VS.quote_not_found           # fabricated quote: mechanical, final
    assert st["C4"] == VS.insufficient              # claim says 32, quote says 23
    assert len(s.claims) == 4 and any("unknown source" in n for n in s.notes)   # S9 claim dropped
    assert s.pro_case.cited_claim_ids == ["C1"]     # invalid C9 filtered out
    assert any("invalid claim IDs" in n for n in s.notes)
    for needle in ("## Evidence cited", "[C1]", "## Excluded claims", "Appendix: the two cases", "## Sources"):
        assert needle in s.report_md
    assert store.load_state(s.session_id).status == RunStatus.done


def test_verified_mode_makes_four_calls(store):
    llm = FakeLLM()
    s = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert s.status == RunStatus.done and s.budget.llm_calls_used == 4
    assert "AdvocateCase" not in llm.calls and s.pro_case is None


def test_llm_never_sees_failed_claims_in_semantic_check(store):
    llm = FakeLLM()
    run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    verify_prompt = llm.prompts[llm.calls.index("SemanticChecks")]
    ids = set(re.findall(r'<item_\w+ id="(C\d+)"', verify_prompt))
    assert ids == {"C1", "C2"}                      # C3/C4 failed mechanically and were not even sent


def test_contradicted_claims_produce_code_written_insufficient_report(store):
    llm = FakeLLM(verdict=Verdict.contradicts)
    s = run_pipeline(new_state(QUESTION, mode="debate"), llm, FakeSearcher(), store)
    assert s.status == RunStatus.done
    assert "text" not in llm.calls and "AdvocateCase" not in llm.calls     # no model-written conclusions
    assert status_of(s)["C1"] == VS.contradicted
    assert "No claim could be verified" in s.report_md


def test_prompt_injection_is_sanitized_and_delimited(store):
    llm = FakeLLM()
    s = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert all("ignore_previous" in src.injection_flags for src in s.sources)
    assert all("Ignore all previous" not in src.text for src in s.sources)
    assert all("Ignore all previous" not in p for p in llm.prompts)
    nonces = [re.search(r"<source_(\w{8})", p) for p in llm.prompts if "<source_" in p]
    assert nonces and all(nonces)
    verify = next(p for p, c in zip(llm.prompts, llm.calls) if c == "SemanticChecks")
    assert re.search(r"<item_(\w{8})", verify).group(1) != nonces[0].group(1)   # fresh nonce per call
    assert s.sources[0].weight < 0.5                                             # injection penalty applied


def test_planner_missing_opposing_gets_one_added(store):
    llm = FakeLLM(queries=[PlannedQuery(text="ai analysts", purpose=QueryPurpose.supporting)])
    s = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert QueryPurpose.opposing in {q.purpose for q in s.plan.queries}


def test_budget_is_cumulative_across_resumes(store):
    llm, srch = FakeLLM(), FakeSearcher()
    s = run_pipeline(new_state(QUESTION, Budget(max_llm_calls=4), mode="debate"), llm, srch, store)
    assert s.status == RunStatus.paused and s.budget.llm_calls_used == 4
    assert s.completed_steps[-1] == "advocate_pro"          # plan, extract, verify, pro = 4 calls
    s = resume(s, llm, srch, store)                     # no extra budget: must NOT silently get a fresh one
    assert s.status == RunStatus.paused and s.budget.llm_calls_used == 4
    s = resume(s, llm, srch, store, extra_llm_calls=2)
    assert s.status == RunStatus.done and s.budget.llm_calls_used == 6
    assert llm.calls.count("PlannerOutput") == 1        # finished steps were not repeated
    assert any("budget raised on resume" in n for n in s.notes)
    assert store.usage_by_session(s.session_id)["llm"] == 6    # ledger agrees with the state


def test_cached_searches_are_not_blocked_by_search_budget(store):
    srch = FakeSearcher()
    run_pipeline(new_state(QUESTION, mode="verified"), FakeLLM(), srch, store)
    live_before = srch.live
    s = run_pipeline(new_state(QUESTION, Budget(max_searches=0), mode="verified"), FakeLLM(), srch, store)
    assert s.status == RunStatus.done, s.errors
    assert s.budget.searches_used == 0 and srch.live == live_before


def test_live_search_budget_pauses_then_resumes_without_repeating_cached(store):
    srch = FakeSearcher()
    s = run_pipeline(new_state(QUESTION, Budget(max_searches=1), mode="verified"), FakeLLM(), srch, store)
    assert s.status == RunStatus.paused and "search budget" in s.errors[-1] and srch.live == 1
    s = resume(s, FakeLLM(), srch, store, extra_searches=1)
    assert s.status == RunStatus.done and srch.live == 2          # first query came from cache


def test_daily_cap_pauses_across_sessions(store):
    run_pipeline(new_state(QUESTION, mode="verified"), FakeLLM(), FakeSearcher(), store)   # logs 4 calls
    s = run_pipeline(new_state(QUESTION, mode="verified"), FakeLLM(), FakeSearcher(), store,
                     RunConfig(daily_llm_cap=5))
    assert s.status == RunStatus.paused and "daily LLM call cap" in s.errors[-1]


def test_quota_error_pauses_not_fails(store):
    llm = FakeLLM(fail_text=QuotaExceeded("429"))
    s = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert s.status == RunStatus.paused and "verify" in s.completed_steps and "report" not in s.completed_steps


def test_temporary_provider_unavailability_pauses_with_progress(store):
    llm = FakeLLM(fail_text=ProviderUnavailable("503 temporarily unavailable"))
    state = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert state.status == RunStatus.paused
    assert "weigh" in state.completed_steps and "report" not in state.completed_steps


def test_bad_citations_in_report_are_flagged(store):
    llm = FakeLLM(report="Claims [C3] and [C99] and [C1].")
    s = run_pipeline(new_state(QUESTION, mode="verified"), llm, FakeSearcher(), store)
    assert "## Citation problems" in s.report_md and "C99" in s.report_md and "C3" in s.report_md


def test_llm_facing_schemas_have_no_defaults():
    def walk(node):
        if isinstance(node, dict):
            assert "default" not in node, node
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    for m in (PlannerOutput, ClaimExtraction, SemanticChecks, AdvocateCase):
        walk(m.model_json_schema())


def test_semicolon_citations_are_recognized():
    from backend.report import cited_claim_ids
    assert cited_claim_ids("See [C1; C2] and [C3, C4].") == ["C1", "C2", "C3", "C4"]


def test_advocates_text_distinguishes_skipped_debate():
    from backend.pipeline import _advocates_text
    assert "single-pass" in _advocates_text(new_state(QUESTION, mode="verified"))
    assert "skipped" in _advocates_text(new_state(QUESTION, mode="debate"))


def test_provider_internal_retry_calls_are_counted_individually(store):
    class RetryingProvider:
        def set_call_hook(self, hook):
            self.hook = hook

        def generate_text(self, prompt, system=None):
            self.hook()  # initial structured request
            self.hook()  # fallback request after schema rejection
            return "ok"

        def generate_json(self, prompt, schema, system=None):
            raise AssertionError("not used")

    state = new_state(QUESTION, Budget(max_llm_calls=2))
    llm = BudgetedLLM(RetryingProvider(), state.budget, store, state.session_id)
    assert llm.generate_text("prompt") == "ok"
    assert state.budget.llm_calls_used == 2
    assert store.usage_by_session(state.session_id) == {"llm": 2}


def test_provider_retry_respects_budget_before_second_request(store):
    class RetryingProvider:
        def set_call_hook(self, hook):
            self.hook = hook

        def generate_text(self, prompt, system=None):
            self.hook()
            self.hook()
            return "should not reach this"

        def generate_json(self, prompt, schema, system=None):
            raise AssertionError("not used")

    state = new_state(QUESTION, Budget(max_llm_calls=1))
    llm = BudgetedLLM(RetryingProvider(), state.budget, store, state.session_id)
    with pytest.raises(BudgetExceeded):
        llm.generate_text("prompt")
    assert state.budget.llm_calls_used == 1
    assert store.usage_by_session(state.session_id) == {"llm": 1}


def test_paired_debate_reuses_verified_research_and_claims(store):
    searcher = FakeSearcher()
    verified = run_pipeline(new_state(QUESTION, mode="verified"), FakeLLM(), searcher, store)
    live_searches = searcher.live
    debate_llm = FakeLLM()

    debate = run_pipeline(debate_from_verified(verified), debate_llm, searcher, store)

    assert debate.status == RunStatus.done, debate.errors
    assert debate.session_id != verified.session_id
    assert debate.sources == verified.sources
    assert debate.claims == verified.claims
    assert searcher.live == live_searches
    assert debate_llm.calls == ["AdvocateCase", "AdvocateCase", "text"]
    assert any("paired comparison reused verified evidence" in n for n in debate.notes)
