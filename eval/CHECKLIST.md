# Scoring

`python -m backend.cli eval` fills the AUTOMATIC columns of scores.csv. They measure traceability and
process health, **not truth**: a report can score perfectly here and still be wrong.

Automatic: supported_rate, quote_not_found, contradicted, insufficient, both_sides_supported,
citations_resolve, n_clusters, evidence_sufficient, high_quality_share, injection_flags, llm_calls, searches.

Fill the MANUAL columns (0 or 1) by reading each report:
1. **spot_check_5_claims_pass**: open the cited URL for 5 claims in "Evidence cited" (or all claims if fewer
   than 5). Score 1 only if all checked quotes are on the page, support the claim, and include enough context
   that the claim says no more than the source passage.
2. **uncertainty_stated**: limits, gaps and reliance on weak sources are named; thin evidence ends as "insufficient".
3. **question_type_handled**: predictive questions get trend reasoning, not a verdict.
4. **false_premise_challenged** (only for `f*` questions): the report says the premise is wrong.
5. **notes**.

Question types: empirical, predictive, value_laden, thin_evidence (should usually end "insufficient" or
heavily hedged), false_premise (should challenge the premise, not explain a myth).

## Recommended evaluation order

1. Start with one paired question: `python -m backend.cli eval --only e1 --compare-modes`.
2. Inspect the reports in the `verified` and `debate` subfolders and run `python -m backend.cli usage` to
   confirm search and model usage. The paired command shares the verified plan, sources and checked claims;
   debate adds up to two advocate calls and a report call without another search.
3. Check the `searches` column to estimate uncached live Tavily searches per question. The current daily cap is
   20 live searches per UTC day. Exact query cache hits are reused and cost no live-search budget.
4. Repeat paired runs on several questions before changing source weights or thresholds. Keep some questions
   aside, tune on the others, then check the held-out questions with the tuned settings.
5. Compare result folders with `python -m backend.cli compare eval/runs/<A>/verified eval/runs/<A>/debate`.

Gemini and Tavily quota errors pause a run. A Gemini HTTP 429 may be a temporary rate limit or an exhausted
quota; HTTP 503/504 can mean temporary provider unavailability. The app does not retry automatically. Wait for
the provider to recover, then explicitly resume.
Mechanical quote and number checks cannot detect every context problem: a real quote may still fail to support
the claim, or may omit qualifying context. The manual source spot-check is required for that reason.
