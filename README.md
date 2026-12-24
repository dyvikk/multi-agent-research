# Multi-Agent Research & Debate System

Question -> planner -> Tavily search (cached, deduped, capped) -> sanitize -> excerpts -> **claim extraction**
-> **verification** (quote matching + LLM entailment) -> **evidence weighting** -> [supporting / opposing
advocates] -> Judge report. Every cited claim maps to a source URL and an exact quote.

## Setup
```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env     # fill GEMINI_API_KEY, GEMINI_MODEL, TAVILY_API_KEY
pytest                   # offline tests, no keys needed
```

## Run
```bash
python -m backend.cli ask "Will AI replace data analysts by 2030?" --mode debate   # or verified
python -m backend.cli resume <id> --extra-calls 2        # budgets are cumulative; raise them explicitly
python -m backend.cli usage                               # today's ledger vs. optional daily caps
python -m backend.cli eval --limit 5 --mode verified      # then score manually (eval/CHECKLIST.md)
python -m backend.cli eval --limit 5 --mode debate
python -m backend.cli eval --only e1 --compare-modes      # paired: same plan, sources and verified claims
python -m backend.cli compare eval/runs/<A> eval/runs/<B>
uvicorn backend.main:app --reload
```

## Modes
- `verified` (4 LLM calls): plan, extract, verify, report.
- `debate` (6 LLM calls): adds one supporting and one opposing advocate. **Not proven to help.** Run both modes
  on the same questions and keep debate only if it wins on the manual columns.

## How claims are checked
1. Extractor must copy an exact quote from the source text. 2. Quote must be found (fuzzy, normalized) AND its
numbers/units must match the source exactly. 3. The claim's numbers must appear in the quote. 4. Only claims that
pass 1-3 are sent to one batched LLM entailment call. Mechanical failures are final; the LLM cannot override them.
`quote_not_found` is never reported as "contradicted".

## Known limits
- The entailment check and extractor are the same model family: correlated errors. Use a different provider later.
- Weights, thresholds and the source table are hand-set heuristics (`source_quality.py`, `evidence.py`). Tune them.
- Sanitizing reduces prompt-injection risk; it does not eliminate it (see `research/sanitize.py`).
- Paraphrased quotes are rejected by design; unit words outside the known list are not compared.
- Free-tier quotas change; check current Gemini and Tavily limits. Gemini SDK retries are disabled, so the first
  429 quota/rate-limit response pauses the run, including temporary rate limits. An HTTP 402 for a depleted
  Gemini prepay balance also pauses it. Temporary Gemini HTTP 503/504 service errors also pause with progress
  saved. It never auto-resumes; resuming is an explicit user action.
- The app can stop when a provider reports a quota limit, but it cannot force a billing-enabled Google project
  to stay free. For zero-charge use, keep the Gemini project on a no-billing free tier; configure any billing
  spend limit in Google Cloud as a second safeguard.
- Not yet tested against live Gemini/Tavily.
