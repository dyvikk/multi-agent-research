"""FastAPI app. Run: uvicorn backend.main:app --reload

POST /research returns immediately; the run happens in the background (runs take minutes).
Poll GET /sessions/{id}. Budgets are cumulative: POST /sessions/{id}/resume?extra_llm_calls=N
is how you continue past a budget pause.
"""
from typing import Literal, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from backend.pipeline import resume, run_pipeline
from backend.runtime import get_runtime

app = FastAPI(title="Multi-Agent Research")


class AskBody(BaseModel):
    question: str = Field(min_length=10, max_length=500)
    mode: Optional[Literal["verified", "debate"]] = None

    @field_validator("question")
    @classmethod
    def normalize_question(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 10:
            raise ValueError("question must contain at least 10 non-whitespace characters")
        return value


@app.post("/research")
def create(body: AskBody, bg: BackgroundTasks):
    rt = get_runtime()
    state = rt.new_state(body.question, body.mode)
    rt.store.save_state(state)
    bg.add_task(run_pipeline, state, rt.llm, rt.searcher, rt.store, rt.cfg)
    return {"session_id": state.session_id, "status": state.status, "mode": state.mode}


@app.post("/sessions/{session_id}/resume")
def resume_session(session_id: str, bg: BackgroundTasks,
                   extra_llm_calls: int = Query(default=0, ge=0),
                   extra_searches: int = Query(default=0, ge=0)):
    rt = get_runtime()
    state = rt.store.load_state(session_id)
    if not state:
        raise HTTPException(404, "unknown session")
    bg.add_task(resume, state, rt.llm, rt.searcher, rt.store, rt.cfg, extra_llm_calls, extra_searches)
    return {"session_id": session_id, "status": "resuming"}


@app.get("/sessions/{session_id}")
def get_session(session_id: str):
    rt = get_runtime()
    state = rt.store.load_state(session_id)
    if not state:
        raise HTTPException(404, "unknown session")
    return {"session_id": state.session_id, "status": state.status, "mode": state.mode,
            "completed_steps": state.completed_steps, "errors": state.errors, "notes": state.notes,
            "budget": state.budget, "usage_ledger": rt.store.usage_by_session(session_id),
            "evidence": state.evidence, "report_md": state.report_md,
            "claims": state.claims,
            "sources": [s.model_dump(exclude={"text", "excerpts"}) for s in state.sources]}
