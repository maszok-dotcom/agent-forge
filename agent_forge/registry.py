"""Rejestr agentów, drzewo pochodzenia, koszty, zdarzenia i kolejka pytań (SQLite)."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    parent_id TEXT REFERENCES agents(id),
    depth INTEGER NOT NULL,
    name TEXT NOT NULL,
    genome TEXT NOT NULL,
    task TEXT NOT NULL,
    status TEXT NOT NULL,          -- running | waiting | done | failed | stopped
    budget_usd REAL NOT NULL,
    spent_usd REAL NOT NULL DEFAULT 0,
    report TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS costs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    ts REAL NOT NULL,
    day TEXT NOT NULL,
    model TEXT NOT NULL,
    usd REAL NOT NULL,
    input_tokens INTEGER,
    output_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS questions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT NOT NULL,
    ts REAL NOT NULL,
    question TEXT NOT NULL,
    answer TEXT,
    answered_at REAL
);
"""

ACTIVE = ("running", "waiting")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


class Registry:
    def __init__(self, db_path: str | Path):
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)

    # --- agenci -----------------------------------------------------------
    def create_agent(self, *, parent_id, depth, name, genome_yaml, task, budget_usd) -> str:
        agent_id = f"{name}-{uuid.uuid4().hex[:6]}"
        now = time.time()
        with self._lock:
            self.db.execute(
                "INSERT INTO agents VALUES (?,?,?,?,?,?,?,?,0,NULL,?,?)",
                (agent_id, parent_id, depth, name, genome_yaml, task, "running", budget_usd, now, now),
            )
        self.log(agent_id, "spawn", {"parent": parent_id, "depth": depth, "budget_usd": budget_usd})
        return agent_id

    def get(self, agent_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM agents WHERE id=?", (agent_id,)).fetchone()
        if row is None:
            raise KeyError(agent_id)
        return row

    def set_status(self, agent_id: str, status: str, report: str | None = None) -> None:
        with self._lock:
            self.db.execute(
                "UPDATE agents SET status=?, report=COALESCE(?, report), updated_at=? WHERE id=?",
                (status, report, time.time(), agent_id),
            )
        self.log(agent_id, "status", {"status": status})

    def touch(self, agent_id: str) -> None:
        self.db.execute("UPDATE agents SET updated_at=? WHERE id=?", (time.time(), agent_id))

    def count_active(self) -> int:
        return self.db.execute(
            f"SELECT COUNT(*) FROM agents WHERE status IN {ACTIVE}"
        ).fetchone()[0]

    def count_children(self, agent_id: str) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM agents WHERE parent_id=?", (agent_id,)
        ).fetchone()[0]

    def children_budget(self, agent_id: str) -> float:
        """Budżet zarezerwowany dla dzieci (przyznany, nie wydany)."""
        return self.db.execute(
            "SELECT COALESCE(SUM(budget_usd),0) FROM agents WHERE parent_id=?", (agent_id,)
        ).fetchone()[0]

    def tree(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM agents ORDER BY created_at").fetchall()

    # --- koszty -----------------------------------------------------------
    def add_cost(self, agent_id, model, usd, input_tokens, output_tokens) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO costs (agent_id, ts, day, model, usd, input_tokens, output_tokens)"
                " VALUES (?,?,?,?,?,?,?)",
                (agent_id, time.time(), today(), model, usd, input_tokens, output_tokens),
            )
            self.db.execute(
                "UPDATE agents SET spent_usd = spent_usd + ?, updated_at=? WHERE id=?",
                (usd, time.time(), agent_id),
            )

    def spent_today(self) -> float:
        return self.db.execute(
            "SELECT COALESCE(SUM(usd),0) FROM costs WHERE day=?", (today(),)
        ).fetchone()[0]

    # --- zdarzenia --------------------------------------------------------
    def log(self, agent_id: str | None, kind: str, data: dict) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO events (agent_id, ts, kind, data) VALUES (?,?,?,?)",
                (agent_id, time.time(), kind, json.dumps(data, ensure_ascii=False, default=str)),
            )

    def events(self, agent_id: str | None = None, limit: int = 100) -> list[sqlite3.Row]:
        if agent_id:
            q = "SELECT * FROM events WHERE agent_id=? ORDER BY id DESC LIMIT ?"
            return self.db.execute(q, (agent_id, limit)).fetchall()
        return self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # --- pytania do użytkownika -------------------------------------------
    def ask(self, agent_id: str, question: str) -> int:
        with self._lock:
            cur = self.db.execute(
                "INSERT INTO questions (agent_id, ts, question) VALUES (?,?,?)",
                (agent_id, time.time(), question),
            )
        self.log(agent_id, "question", {"id": cur.lastrowid, "question": question})
        return cur.lastrowid

    def answer(self, question_id: int, answer: str) -> None:
        with self._lock:
            self.db.execute(
                "UPDATE questions SET answer=?, answered_at=? WHERE id=?",
                (answer, time.time(), question_id),
            )

    def get_answer(self, question_id: int) -> str | None:
        row = self.db.execute("SELECT answer FROM questions WHERE id=?", (question_id,)).fetchone()
        return row["answer"] if row else None

    def open_questions(self) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM questions WHERE answer IS NULL ORDER BY id").fetchall()
