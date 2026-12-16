import time

import pytest
from fastapi.testclient import TestClient

from agent_forge.agent import Forge
from agent_forge.registry import Registry
from agent_forge.web import create_app
from conftest import FakeLLM, ToolUse

AUTH = ("maszok", "tajne-haslo")


def make(cfg, script):
    reg = Registry(cfg.db_path)
    app = create_app(cfg, lambda: Forge(cfg, FakeLLM(script), reg), reg, *AUTH)
    return TestClient(app), reg


def wait_for(pred, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


def test_requires_password(cfg):
    client, _ = make(cfg, lambda *a: [])
    assert client.get("/").status_code == 401
    assert client.get("/api/state", auth=("maszok", "zle")).status_code == 401
    assert client.get("/", auth=AUTH).status_code == 200


def test_refuses_to_start_without_credentials(cfg, monkeypatch):
    monkeypatch.delenv("FORGE_PANEL_USER", raising=False)
    monkeypatch.delenv("FORGE_PANEL_PASSWORD", raising=False)
    monkeypatch.delenv("FORGE_PANEL_INSECURE", raising=False)
    with pytest.raises(RuntimeError):
        create_app(cfg, lambda: None)


def test_submit_task_and_answer_question(cfg):
    def script(model, system, messages):
        if len(messages) == 1:
            return [ToolUse("ask_user", {"question": "Jaki rynek?"})]
        return [ToolUse("finish", {"report": "rynek: " + messages[-1]["content"][0]["content"]})]

    client, reg = make(cfg, script)
    r = client.post("/api/tasks", json={"task": "zbadaj rynek", "budget_usd": 1}, auth=AUTH)
    assert r.status_code == 202
    assert wait_for(lambda: client.get("/api/state", auth=AUTH).json()["questions"])
    q = client.get("/api/state", auth=AUTH).json()["questions"][0]
    assert q["question"] == "Jaki rynek?"
    client.post(f"/api/questions/{q['id']}", json={"answer": "Polska"}, auth=AUTH)
    assert wait_for(lambda: reg.tree()[0]["status"] == "done")
    state = client.get("/api/state", auth=AUTH).json()
    assert state["agents"][0]["report"] == "rynek: Polska"
    assert state["spent_today"] > 0


def test_kill_blocks_new_tasks(cfg):
    client, _ = make(cfg, lambda *a: [])
    client.post("/api/kill", json={}, auth=AUTH)
    assert client.get("/api/state", auth=AUTH).json()["killed"] is True
    assert client.post("/api/tasks", json={"task": "cokolwiek"}, auth=AUTH).status_code == 409
    client.post("/api/unkill", json={}, auth=AUTH)
    assert client.get("/api/state", auth=AUTH).json()["killed"] is False
