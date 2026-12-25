# Multi-Agent Research System

Evidence-first research pipeline that plans balanced queries, retrieves and sanitizes web sources, extracts atomic claims with verbatim quotes, verifies them mechanically before an LLM entailment check, weights independent evidence clusters, and writes a cited Markdown report.

Every factual statement in the final report maps to a verified claim ID, a source URL, and a matched quote.

**Sample output:** [`examples/sample-report.md`](examples/sample-report.md) — a real verified replay report showing the weak-source banner, `Evidence for` / `Evidence against` / `Context` sections, verbatim quote citations, excluded claims, and source clustering.

## Architecture

```mermaid
flowchart LR
    subgraph Entry["1 · Start and control"]
        CLI["CLI / FastAPI"] --> RUN["Pipeline runner"]
        RUN --> PLAN["Planner · LLM\nBuild balanced search queries"]
    end

    subgraph Research["2 · Gather source material"]
        PLAN --> SEARCH["Search adapter · Tavily"]
        CACHE[("SQLite\nsearch cache + session state")]
        SEARCH <--> CACHE
        SEARCH --> SELECT["Canonicalize, deduplicate\nand balance results"]
        SELECT --> CLEAN["Sanitize source text\nand flag injection attempts"]
        CLEAN --> EXCERPT["Select relevant excerpts\nremove boilerplate and noise"]
    end

    subgraph Claims["3 · Extract and verify claims"]
        EXCERPT --> EXTRACT["Claim extractor · LLM\nClaim + continuous source quote"]
        EXTRACT --> MECH{"Mechanical checks\nquote · numbers · units · negation"}
        MECH -->|"fail: excluded"| EXCLUDED["Excluded claims\nwith reason"]
        MECH -->|"pass"| ENTAIL["Entailment verifier · LLM\nJudge only from matched quote"]
        ENTAIL --> VERIFIED["Verified / insufficient claims"]
    end

    subgraph Synthesis["4 · Synthesize and deliver"]
        VERIFIED --> WEIGHT["Weight evidence\nsource quality + recency"]
        WEIGHT --> CLUSTER["Cluster related sources\navoid duplicate evidence"]
        CLUSTER --> REPORT["Report writer · LLM"]
        EXCLUDED --> ASSEMBLE["Code assembles report\nsections · citations · warnings"]
        REPORT --> ASSEMBLE
        ASSEMBLE --> OUT["Markdown report\nsummary · evidence · uncertainty\nsource quotes · excluded claims"]
    end

    subgraph Runtime["Shared runtime safeguards"]
        BUDGET["Call/search budgets"]
        PAUSE["Provider failure or budget stop\nsave progress; explicit resume"]
    end
    RUN -. "checks" .-> BUDGET
    PLAN -.-> BUDGET
    SEARCH -.-> BUDGET
    EXTRACT -.-> BUDGET
    ENTAIL -.-> BUDGET
    REPORT -.-> BUDGET
    BUDGET -. "stop safely" .-> PAUSE
    PAUSE -. "resume saved session" .-> RUN
```

The stages run in sequence as one verified workflow; “planner,” “extractor,” “verifier,” and “report writer” are distinct LLM roles, not independent agents searching in parallel. Mechanical quote and number failures are final. Only claims that pass those checks reach entailment review. The report is assembled with code checks so citations, exclusions, and weak-source warnings stay visible.

For the full interactive architecture diagram, see [`docs/diagrams/verified-pipeline.html`](docs/diagrams/verified-pipeline.html) (open locally in a browser).

## Setup

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env     # fill GEMINI_API_KEY, GEMINI_MODEL, TAVILY_API_KEY
pytest                   # 150 offline tests, no API keys needed
```

## Usage

```bash
python -m backend.cli ask "Will AI replace data analysts by 2030?" --mode verified
python -m backend.cli resume <id> --extra-calls 2        # budgets are cumulative; raise them explicitly
python -m backend.cli replay <id> --db path/to/copy.db   # re-run excerpts/extract/verify/report; 0 Tavily calls
python -m backend.cli usage                              # today's ledger vs. optional daily caps
python -m backend.cli eval --limit 5 --mode verified     # score manually via eval/CHECKLIST.md
python -m backend.cli compare eval/runs/<A> eval/runs/<B>
uvicorn backend.main:app --reload
```

`replay` copies a stored session to a new session ID, re-sanitizes `source.text`, re-selects excerpts, and runs `extract`, `verify`, `weigh`, and `report` with a `_NoSearch` guard so Tavily is never called.

## How Claims Are Checked

1. **Continuous quote:** the extractor must copy one continuous passage from the source containing every number, date, name, and attribution used in the claim.
2. **Mechanical verification (final):** fuzzy quote match against sanitized `source.text`, exact normalized `(value, unit)` number matching (including Unicode minus `U+2212`, leading `-`, and `%` vs. `pp`), contraction-aware negation flags, and claim-to-quote number checks. Failures cannot be overridden by the LLM.
3. **Intra-source entailment:** only mechanically passing claims enter one batched LLM call instructed to judge strictly from the quote text without outside knowledge. `quote_not_found` is never reported as `contradicted`.
4. **Code-assembled report checks:** reports group verified claims into `Evidence for`, `Evidence against`, and `Context`, flag unknown/unverified citations or misplaced `neutral` claims under `## Citation problems`, and prepend a weak-source banner whenever `high_quality_share == 0.0` or no verified claim has `weight >= 0.5`.

## Verification & Evaluation Results

| Evaluation | Metric | Before | After |
|---|---|---:|---:|
| **Controlled `e1` replay** (3 runs, `searches=0`, `2059e87` → `de6780a`) | Mean claim support rate | `0.530` | **`0.972`** (`37/38`) |
| **Controlled `e1` replay** (`2059e87` → `de6780a`) | Parity/comparable claims labeled `opposes` | `58.8%` (`10/17`) | **`100%`** (`24/24`) |
| **Controlled `e1` replay** (`de6780a`) | Non-continuous quotes | — | **`0/38`** |
| **5-question offline replay** (`1ce69dc`, `searches=0`) | Supported claims | — | **`50/55`** (`90.9%`) |
| **5-question offline replay** (`e008055` → `1ce69dc`) | `0`-hit excerpt tail fillers (50 sources) | `23` | **`0`** |
| **5-question offline replay** (`e008055` → `2732716`) | Neutral-stance citation violations | `1` | **`0/5`** |
| **5-question offline replay** (`e008055` → `2732716`) | Weak-source banner when `high_quality_share == 0.0` | `0/3` | **`4/4`** (`100%`) |
| **Automated test suite** | Offline `pytest` unit & regression tests | — | **`150 passed`** |

**Why `debate` mode was removed:** paired evaluation across 5 runs (local `eval/runs/paired-20261224/`, git-ignored) showed `verified` mode averaged `4.2` LLM calls vs. `8.0` for `debate` while avoiding forced "both sides" framing distortions on one-sided and thin-evidence questions.

## Live Source Reachability Audit

A read-only HTTP check (`HEAD` with `GET` fallback on `403`/`405`, standard browser `User-Agent`, 8s timeout) was run against the **50 unique cached baseline URLs**:

- **`34/50` (68%)** `2xx OK`
- **`5/50` (10%)** `403` bot-blocked (including legitimate hosts such as `pmc.ncbi.nlm.nih.gov` and `medium.com`)
- **`3/50` (6%)** `404`/`410` dead
- **`2/50` (4%)** `502`
- **`6/50` (12%)** timeouts / connection errors (clustered on low-authority domains)

Because `403` responses hit legitimate academic and publishing hosts, live HTTP status is **not** used as a blind runtime filter. The audit also caught a malformed Tavily `userinfo@` URL (`https://medium.com@medium.com/...`), which `clean_url()` now strips while preserving path `@handles`.

## Known Limitations & Trade-Offs

- **Small-model batched verification bleed:** `gemini-3.5-flash-lite` can occasionally exhibit cross-item digit bleed in batched verification prompts (e.g., misreading `700` as `70` when an adjacent item cites `70`, even when deterministic `claim_tokens` and `quote_tokens` both match).
- **Same-model extraction and entailment:** extractor and verifier share a model family, so semantic errors can be correlated.
- **Search source quality on free-tier web search:** general web queries can return blog/e-commerce noise; mitigated via domain source-quality classification (`backend/research/source_quality.py`), boilerplate/non-Latin/0-hit excerpt filtering (`backend/research/excerpts.py`), and automatic weak-source report banners.
- **Cross-source study discrepancies:** handled via synthesis-stage reporting rules in `prompts/report.md` rather than a separate entity-linking pass to keep LLM call count and latency low.
- **Heuristic weights and quota pauses:** source weights and thresholds are hand-set heuristics, not calibrated probabilities. Provider quota/rate limits (HTTP `429`/`402`/`432`/`433`) and transient `5xx`/network errors pause with progress saved; resuming is always explicit (`resume`). For zero-charge use, keep Gemini on a no-billing free tier.
