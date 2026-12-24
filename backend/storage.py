"""SQLite persistence for Phase 1 (sessions + search cache). Neon/SQLAlchemy comes in Phase 4."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from backend.schemas import ResearchState


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS sessions(
                id TEXT PRIMARY KEY, question TEXT, status TEXT, state_json TEXT,
                created_at TEXT, updated_at TEXT)""")
            c.execute("""CREATE TABLE IF NOT EXISTS search_cache(
                key TEXT PRIMARY KEY, response_json TEXT, created_at TEXT)""")
            c.execute("""CREATE TABLE IF NOT EXISTS api_usage(
                id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, day TEXT, session_id TEXT,
                provider TEXT, kind TEXT, step TEXT)""")

    @contextmanager
    def _conn(self):
        c = sqlite3.connect(self.path)
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---- sessions ----
    def save_state(self, s: ResearchState) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as c:
            c.execute(
                """INSERT INTO sessions(id,question,status,state_json,created_at,updated_at)
                   VALUES(?,?,?,?,?,?)
                   ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                   state_json=excluded.state_json, updated_at=excluded.updated_at""",
                (s.session_id, s.question, s.status.value, s.model_dump_json(), s.created_at, now))

    def load_state(self, session_id: str) -> Optional[ResearchState]:
        with self._conn() as c:
            row = c.execute("SELECT state_json FROM sessions WHERE id=?", (session_id,)).fetchone()
        return ResearchState.model_validate_json(row[0]) if row else None

    def list_sessions(self, limit: int = 20) -> list[tuple]:
        with self._conn() as c:
            return c.execute("SELECT id,status,question,created_at FROM sessions "
                             "ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()

    # ---- search cache ----
    @staticmethod
    def cache_key(query: str, max_results: int) -> str:
        return hashlib.sha256(f"v1|{query.strip().lower()}|{max_results}".encode()).hexdigest()

    def cache_get(self, key: str, max_age_days: int = 7) -> Optional[list]:
        with self._conn() as c:
            row = c.execute("SELECT response_json, created_at FROM search_cache WHERE key=?",
                            (key,)).fetchone()
        if not row:
            return None
        age = datetime.now(timezone.utc) - datetime.fromisoformat(row[1])
        return json.loads(row[0]) if age <= timedelta(days=max_age_days) else None

    def cache_put(self, key: str, results: list) -> None:
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO search_cache VALUES(?,?,?)",
                      (key, json.dumps(results), datetime.now(timezone.utc).isoformat()))

    # ---- usage ledger (ground truth for quota tracking; survives crashes and resumes) ----
    def log_usage(self, session_id: str, provider: str, kind: str, step: str = "") -> None:
        now = datetime.now(timezone.utc)
        with self._conn() as c:
            c.execute("INSERT INTO api_usage(ts,day,session_id,provider,kind,step) VALUES(?,?,?,?,?,?)",
                      (now.isoformat(), now.date().isoformat(), session_id, provider, kind, step))

    def usage_today(self, kind: str) -> int:
        day = datetime.now(timezone.utc).date().isoformat()
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM api_usage WHERE day=? AND kind=?", (day, kind)).fetchone()[0]

    def usage_by_session(self, session_id: str) -> dict[str, int]:
        with self._conn() as c:
            rows = c.execute("SELECT kind, COUNT(*) FROM api_usage WHERE session_id=? GROUP BY kind",
                             (session_id,)).fetchall()
        return dict(rows)
