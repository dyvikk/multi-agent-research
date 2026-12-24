"""Single typed, JSON-serializable run state. Every step reads from it and appends to it.

LLM-facing models (PlannerOutput, ClaimExtraction, SemanticChecks, AdvocateCase) have NO
default values on purpose: the Gemini response_schema path can reject 'default' keys.
"""
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class QuestionType(str, Enum):
    empirical = "empirical"
    predictive = "predictive"
    value_laden = "value_laden"


class QueryPurpose(str, Enum):
    supporting = "supporting"
    opposing = "opposing"
    base_rate = "base_rate"
    background = "background"


class SourceQuality(str, Enum):
    primary_data = "primary_data"
    peer_reviewed = "peer_reviewed"
    institutional = "institutional"  # universities and similar; not individually vetted
    preprint = "preprint"
    news = "news"
    vendor = "vendor"  # commercial interest: vendors, consultancies, marketing pages
    blog = "blog"
    unknown = "unknown"


class Stance(str, Enum):
    supports = "supports"  # evidence the question's literal answer is YES / true
    opposes = "opposes"
    neutral = "neutral"


class ClaimType(str, Enum):
    fact = "fact"
    opinion = "opinion"
    assumption = "assumption"


class Verdict(str, Enum):
    supports = "supports"
    contradicts = "contradicts"
    insufficient = "insufficient"


class VerificationStatus(str, Enum):
    unchecked = "unchecked"  # passed mechanical checks, awaiting semantic check
    supported = "supported"
    contradicted = "contradicted"  # semantic judgment only, never from string matching
    insufficient = "insufficient"
    quote_not_found = "quote_not_found"  # mechanical result


class RunStatus(str, Enum):
    queued = "queued"
    running = "running"
    paused = "paused"
    failed = "failed"
    done = "done"


# ---------------- LLM-facing outputs (no defaults) ----------------
class PlannedQuery(BaseModel):
    text: str
    purpose: QueryPurpose


class PlannerOutput(BaseModel):
    question_type: QuestionType
    subquestions: list[str]
    queries: list[PlannedQuery]


class ExtractedClaim(BaseModel):
    source_id: str
    claim: str
    quote: str
    stance: Stance
    claim_type: ClaimType
    origin_name: str  # "" when the passage does not attribute the finding elsewhere


class ClaimExtraction(BaseModel):
    claims: list[ExtractedClaim]


class SemanticVerdict(BaseModel):
    claim_id: str
    verdict: Verdict
    reason: str


class SemanticChecks(BaseModel):
    verdicts: list[SemanticVerdict]


class AdvocateCase(BaseModel):
    side: str
    argument: str
    cited_claim_ids: list[str]
    admitted_weaknesses: list[str]


# ---------------- state ----------------
class Source(BaseModel):
    id: str  # "S1", "S2", ...
    url: str
    canonical_url: str
    title: str = ""
    domain: str = ""
    quality: SourceQuality = SourceQuality.unknown
    published_date: Optional[str] = None
    text: str = ""  # sanitized page text; quotes are verified against exactly this
    has_full_text: bool = False
    excerpts: list[str] = Field(default_factory=list)
    injection_flags: list[str] = Field(default_factory=list)
    weight: float = 0.0
    cluster_id: Optional[str] = None


class Claim(BaseModel):
    id: str  # "C1", ...
    text: str
    claim_type: ClaimType = ClaimType.fact
    stance: Stance = Stance.neutral
    source_id: Optional[str] = None
    origin_name: str = ""
    is_secondhand: bool = False
    quote: Optional[str] = None
    match_score: Optional[float] = None
    matched_snippet: Optional[str] = None
    claim_tokens: list[str] = Field(default_factory=list)
    quote_tokens: list[str] = Field(default_factory=list)
    check_flags: list[str] = Field(default_factory=list)
    verification_status: VerificationStatus = VerificationStatus.unchecked
    semantic_reason: str = ""
    weight: float = 0.0
    cluster_id: Optional[str] = None


class EvidenceSummary(BaseModel):
    supported_claims: int = 0
    unverified_claims: int = 0
    pro_weight: float = 0.0
    con_weight: float = 0.0
    pro_clusters: int = 0
    con_clusters: int = 0
    total_clusters: int = 0
    evidence_sufficient: bool = False
    notes: list[str] = Field(default_factory=list)


class Budget(BaseModel):
    """Cumulative for the whole session, across resumes. Raise the cap explicitly to continue."""
    max_llm_calls: int = 10
    llm_calls_used: int = 0
    max_searches: int = 6
    searches_used: int = 0  # live Tavily calls only; cache hits are free
    max_sources: int = 10


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ResearchState(BaseModel):
    session_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:12])
    question: str
    mode: str = "verified"  # historical DB rows may have "debate"
    status: RunStatus = RunStatus.queued
    completed_steps: list[str] = Field(default_factory=list)
    plan: Optional[PlannerOutput] = None
    sources: list[Source] = Field(default_factory=list)
    claims: list[Claim] = Field(default_factory=list)
    evidence: Optional[EvidenceSummary] = None
    pro_case: Optional[AdvocateCase] = None
    con_case: Optional[AdvocateCase] = None
    report_md: Optional[str] = None
    budget: Budget = Field(default_factory=Budget)
    errors: list[str] = Field(default_factory=list)  # run failures / pauses
    notes: list[str] = Field(default_factory=list)  # quality notes, budget extensions
    created_at: str = Field(default_factory=_now)
