# Project Progress Report

**Project:** Multi-Agent Research System
**Assessment date:** 24 December 2026
**Scope:** Local repository, documentation, evaluation outputs, and working-tree changes

## Executive summary

The project has a functional research-to-report application. Its current path plans a question, searches and caches web results, sanitizes source text, selects excerpts, extracts claims, checks quotes and numbers mechanically, applies an LLM entailment check, weights and clusters evidence, and writes a cited report. A command line interface, FastAPI entry point, SQLite-backed state and usage tracking, and an evaluation harness are present.

The most consequential recent product decision is to keep only the `verified` mode. A paired evaluation on five questions found that the former `debate` mode did not add verified evidence, used substantially more model calls, and introduced framing and citation problems. The working tree contains changes implementing that direction, but those changes are uncommitted. The repository has one commit, `25fd77e` (“Initial project upload”), and no additional commit history to establish when each feature was completed.

The system is suitable for continued prototype evaluation, but the evidence pipeline is not yet dependable enough for unattended factual use. The paired runs found weak-source omissions and factual errors copied from low-quality pages. Their citation-resolution checks passed, but the manual source spot-check fields are blank and the notes explicitly say the cited URLs were not fetched during review. Automated traceability therefore should not be read as confirmation of truth.

## Current project state

| Area | Status | Evidence in project |
| --- | --- | --- |
| Research pipeline | Implemented | Planner, web research, excerpts, claim extraction, verification, evidence weighting, report generation in `backend/` |
| Web search | Implemented | Tavily integration, cache-first lookup, URL canonicalization, deduplication, balanced result selection, budgets and provider error handling |
| Claim checking | Implemented | Exact/fuzzy quote matching, number/unit checks, then batched LLM entailment for mechanically eligible claims |
| State and usage | Implemented | SQLite database at `data/research.db`; cumulative session budgets and usage ledger described in README |
| CLI and API | Implemented | `ask`, `resume`, `show`, `list`, `usage`, `eval`, `compare`; FastAPI application in `backend/main.py` |
| Evaluation assets | Implemented, partial use | 30-question set spanning empirical, predictive, value-laden, thin-evidence and false-premise categories; automated metrics and manual checklist |
| Evaluation coverage | Partial | Paired run covers 5 questions; other runs are smaller/partial. No completed broad sweep is shown |
| Manual source validation | Incomplete | Five-question paired CSV has empty `spot_check_5_claims_pass` values; notes say no live URL fetch |
| Working-tree integration | In progress | 14 tracked paths modified/deleted; all changes remain uncommitted |

## Recent implementation work visible in the working tree

The current changes remove debate mode and its advocate prompt, adjust the pipeline and CLI accordingly, extend provider and search handling, update schemas/configuration and revise related tests and README guidance. The README now records the rationale for dropping debate mode and the system’s known limitations. The diff reports 153 insertions and 184 deletions across 14 paths. These are local changes only; no test run was performed for this report.

## Evaluation results

The strongest available comparison is `eval/runs/paired-20261224/`, containing matched `verified` and `debate` runs for five questions. Both modes used the same five questions and four searches per question (20 total each).

| Measure across five paired questions | Verified | Debate |
| --- | ---: | ---: |
| Total LLM calls | 21 (4.2/question) | 40 (8/question) |
| Total searches | 20 | 20 |
| Total extracted claims | 66 | 66 |
| Supported claims | 62 | 62 |
| Aggregate supported rate | 93.9% | 93.9% |
| Citation URLs resolve (automatic check) | Yes on all five | Yes on four; one paused run failed this check |
| Manual source spot checks | Not completed | Not completed |

The equal supported-claim counts do not show a quality improvement from debate. The run notes point to specific regressions in debate reports: neutral adoption/productivity facts were framed as evidence that AI will replace analysts, an anecdote was stretched into a policy case, and one report had no inline citations in its “case against” section. Debate also incurred three 503 pauses/retries in one question. The verified mode used about 47.5% fewer model calls across the paired set.

The verified runs also expose important problems:

- On the thin-evidence copper-bracelet question, one report repeated a source’s apparent “700 vs 70 patients” error and leaked Chinese text from a source. A repeated run showed the same source problems and did not consistently state that all verified claims came from weak sources.
- The predictive question was judged to have good trend framing, but neutral adoption/productivity statistics appeared under “Evidence against”; source URL formatting also had a trailing bracket issue.
- On the empirical fasting question, the run notes describe a generally balanced conclusion, but one repeated claim/source example carries a quote-negation mismatch warning.
- Every paired run records `high_quality_share=0.0`, so evidence sufficiency can be marked true while all retained claims still come from sources below the quality threshold. The report generator and metric semantics need to make that distinction hard to miss.

The CSV’s manual fields are not sufficient to certify report quality. Checklist guidance requires opening cited pages and checking claim/context support; that work is not recorded as complete.

## Strengths established so far

- The pipeline preserves progress between steps and supports explicit resume after provider failures.
- Search caching and budgets help control costs; cache hits are reused before live-search budget checks.
- Support and opposing searches are deliberately balanced, and citations are tied to source URLs and quote text.
- Mechanical quote and number checks prevent the LLM entailment stage from overriding those failures.
- The evaluation set and paired-run workflow provide a foundation for regression checks across question types.
- The project documents correlated-model errors, heuristic evidence weights, injection limits, paraphrase rejection, and provider quota behavior rather than presenting verification as certainty.

## Main gaps and risks

1. **Source reliability:** Search results include unknown-quality pages, blogs, and derivative summaries. Source classification and evidence weights are explicitly hand-set heuristics; low-quality material can dominate a report.
2. **Context and truth checking:** A quote can match while the claim overstates or misstates its context. The extractor and entailment verifier use the same model family, so their errors may be correlated.
3. **Evaluation completeness:** Only five paired questions are manually annotated, and the URL spot-check requirement remains outstanding. The 30-question benchmark has not been shown as fully run and scored.
4. **False-premise behavior:** The benchmark includes three false-premise questions, but the paired run does not cover them. Current performance on that important category is unknown.
5. **Operational verification:** The repository includes tests, but this assessment did not execute them. No current passing test result is asserted here.
6. **Uncommitted changes:** The main implementation changes are in the working tree and have not been recorded in a follow-up commit.
7. **Configuration and provider limits:** Gemini/Tavily limits and billing behavior can stop work. Provider errors pause rather than automatically resume, which is safe for cost control but requires an operator to continue.

## Recommended next steps

1. Run the offline test suite and resolve any failures introduced by the current uncommitted changes.
2. Complete manual source spot checks for the paired five-question run, recording pass/fail and concise notes in its score files.
3. Inspect the false-premise and remaining question categories with verified mode; prioritize a representative held-out set before broadening use.
4. Improve source-quality safeguards and make weak-source limitations prominent whenever `high_quality_share` is zero, even if the mechanical evidence threshold is met.
5. Add regression coverage for the observed thin-evidence source misstatement, leaked non-English text, predictive evidence categorization, URL formatting, and citation placement.
6. After review, commit the verified-mode implementation and evaluation artifacts so the project has a clear baseline for subsequent progress tracking.

## Overall assessment

**Progress: solid prototype, evaluation-in-progress.** The core application and cost-aware research workflow exist, and paired evidence supports removing debate mode. The main remaining work is not basic pipeline construction; it is validating source fidelity, raising evidence quality, completing manual and category-level evaluation, and establishing a tested, committed baseline.

## Source files reviewed

- `README.md`
- `backend/` pipeline, provider, search, schema and CLI modules
- `eval/CHECKLIST.md` and `eval/questions.json`
- `eval/runs/paired-20261224/{verified,debate}/scores.csv`
- Other recent evaluation score files and generated reports
- Git status, diff summary and commit log

## Progress update — 24 December 2026, 18:20 UTC

This update supersedes the earlier working-tree and evaluation-status statements above where they differ.

### New repository progress

Two commits now follow the initial upload:

- `f78d630` — WIP snapshot of the verified-only pipeline, removal of debate mode, provider handling, and related tests/docs.
- `e008055` — source-quality label fixes, excerpt boilerplate filtering, URL cleanup, checklist/planner updates, and research tests.

The recent work addresses several issues identified in the earlier review: classifying more source domains and vendor content, filtering URL-heavy/navigation excerpts, canonicalizing URLs, and improving evaluation guidance. The `e008055` commit includes test changes for the research behavior, but no test execution result was found in the reviewed artifacts.

### Baseline run status

The new baseline sequence has not completed. Its evaluation outputs show:

| Question | Current status | Run details |
| --- | --- | --- |
| `f1` false premise | Paused | Session `b6635eeb8c18`; 2 LLM calls, 4 searches; paused at extraction after plan, research, and excerpts. The reported HTTP 503 is a temporary Gemini provider error. No claims were extracted. |
| `e1` empirical | Done | Session `3383200126d1`; 4 LLM calls, 4 searches; 14/17 supported (82.4%); 2 quote-not-found and 1 insufficient claim; high-quality share 7.1%. |
| `p1` predictive | Done | Session `be4e3084092f`; 4 LLM calls, 4 searches; 11/16 supported (68.8%); 1 quote-not-found and 4 insufficient; high-quality share 0%. |
| `v1` value-laden | Paused | Session `8395d826cb75`; 3 LLM calls, 5 searches; no supported claims recorded; 1 quote-not-found and 1 insufficient. The score file does not include a pause reason. |
| `t1` thin evidence | Not present | No `t1` output appears in the new run folders reviewed. |

Manual source checks are still blank for these records. Automatic citation resolution is also false for the paused `f1` and `v1` outputs; this is consistent with incomplete runs and does not establish a citation defect in a finished report.

The expected replay copy `data/replay_copy_20261224.db` is not present in `data/`. The database present is `data/research.db`, last modified at 18:20. The reviewed files do not establish whether the copy was intentionally deferred or skipped.

### Current assessment

The implementation has advanced: the verified-only design is committed, and source/excerpt/URL handling has received another committed improvement pass. Operational evaluation is currently blocked or incomplete. The false-premise run stopped on the documented transient 503; the sequence later produced completed `e1` and `p1` results, then a paused `v1`; no completed `t1` result or replay database copy is visible. Because there are multiple run folders and `v1` lacks an error field in its score row, the evidence does not establish that the sequence stopped immediately on the first provider error as originally described.

Next useful project steps are to reconcile the `v1` pause cause and run ordering from session state/logs, decide explicitly whether to resume `f1`, finish the required `t1` baseline, verify the database replay copy when the sequence is actually ready for handoff, and complete manual source checks. Keep `f1` paused unless an explicit resume action is intended; this report did not resume or restart any session.
