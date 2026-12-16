"""Panel web: zlecanie zadań, drzewo agentów na żywo, koszty, pytania, kill switch."""
from __future__ import annotations

import json
import os
import secrets
import threading
from pathlib import Path
from typing import Callable

from fastapi import Depends, FastAPI, HTTPException, status
from fastapi.responses import HTMLResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

from .config import Config
from .registry import Registry

security = HTTPBasic(auto_error=False)
PAGE = (Path(__file__).parent / "panel.html").read_text(encoding="utf-8")


class TaskIn(BaseModel):
    task: str = Field(min_length=3, max_length=20_000)
    budget_usd: float | None = Field(default=None, gt=0)


class AnswerIn(BaseModel):
    answer: str = Field(min_length=1, max_length=5_000)


def create_app(cfg: Config, forge_factory: Callable[[], object], registry: Registry | None = None,
               user: str | None = None, password: str | None = None) -> FastAPI:
    user = user if user is not None else os.environ.get("FORGE_PANEL_USER")
    password = password if password is not None else os.environ.get("FORGE_PANEL_PASSWORD")
    insecure = os.environ.get("FORGE_PANEL_INSECURE") == "1"
    if not (user and password) and not insecure:
        raise RuntimeError("Ustaw FORGE_PANEL_USER i FORGE_PANEL_PASSWORD "
                           "(albo FORGE_PANEL_INSECURE=1 tylko do testów lokalnych).")

    reg = registry or Registry(cfg.db_path)
    app = FastAPI(title="agent-forge", docs_url=None, redoc_url=None)

    def auth(creds: HTTPBasicCredentials | None = Depends(security)) -> None:
        if insecure and not (user and password):
            return
        ok = creds is not None and secrets.compare_digest(creds.username.encode(), user.encode()) \
            and secrets.compare_digest(creds.password.encode(), password.encode())
        if not ok:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Brak dostępu",
                                headers={"WWW-Authenticate": 'Basic realm="agent-forge"'})

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(auth)])
    def index() -> str:
        return PAGE

    @app.get("/api/state", dependencies=[Depends(auth)])
    def state() -> dict:
        agents = [
            {k: row[k] for k in ("id", "parent_id", "depth", "name", "task", "status",
                                 "budget_usd", "spent_usd", "report", "created_at", "updated_at")}
            for row in reg.tree()[-200:]
        ]
        events = [
            {"ts": e["ts"], "agent_id": e["agent_id"], "kind": e["kind"], "data": json.loads(e["data"])}
            for e in reg.events(limit=40)
        ]
        questions = [{"id": q["id"], "agent_id": q["agent_id"], "question": q["question"]}
                     for q in reg.open_questions()]
        return {
            "agents": agents,
            "events": events,
            "questions": questions,
            "spent_today": round(reg.spent_today(), 4),
            "daily_budget": cfg.limits.daily_budget_usd,
            "killed": cfg.kill_file.exists(),
        }

    @app.post("/api/tasks", dependencies=[Depends(auth)], status_code=202)
    def submit(body: TaskIn) -> dict:
        if cfg.kill_file.exists():
            raise HTTPException(409, "Kill switch jest aktywny.")
        forge = forge_factory()

        def work():
            try:
                forge.submit(body.task, body.budget_usd)
            except Exception as e:  # noqa: BLE001 - błąd trafia do logu, panel działa dalej
                reg.log(None, "task_error", {"task": body.task[:200], "error": repr(e)})

        threading.Thread(target=work, daemon=True, name="forge-task").start()
        return {"status": "accepted"}

    @app.post("/api/questions/{qid}", dependencies=[Depends(auth)])
    def answer(qid: int, body: AnswerIn) -> dict:
        reg.answer(qid, body.answer)
        reg.log(None, "answer", {"question_id": qid})
        return {"status": "ok"}

    @app.post("/api/kill", dependencies=[Depends(auth)])
    def kill() -> dict:
        from .guard import Guard
        Guard(cfg, reg).kill("panel")
        return {"killed": True}

    @app.post("/api/unkill", dependencies=[Depends(auth)])
    def unkill() -> dict:
        from .guard import Guard
        Guard(cfg, reg).unkill()
        return {"killed": False}

    return app
