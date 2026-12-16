import re

from agent_forge.agent import Forge
from agent_forge.guard import Guard, GuardError
from agent_forge.genome import mother_genome
from conftest import FakeLLM, Text, ToolUse

import pytest


def spawn_input(name, budget=0.5, tools=("write_file", "finish"), model="claude-haiku-5-5"):
    return {"name": name, "purpose": f"{name} test", "system_prompt": "Jesteś agentem testowym.",
            "task": f"zadanie {name}", "model": model, "tools": list(tools),
            "budget_usd": budget, "effort": "low"}


def test_mother_finishes_simple_task(cfg):
    def script(model, system, messages):
        if len(messages) == 1:
            return [ToolUse("write_file", {"path": "wynik.txt", "content": "ok"})]
        return [ToolUse("finish", {"report": "Gotowe, plik wynik.txt"})]

    forge = Forge(cfg, FakeLLM(script))
    assert forge.submit("zrób plik") == "Gotowe, plik wynik.txt"
    root = forge.reg.tree()[0]
    assert root["status"] == "done"
    assert (cfg.workspaces / root["id"] / "wynik.txt").read_text() == "ok"
    assert root["spent_usd"] > 0


def test_mother_spawns_child_and_gets_report(cfg):
    def script(model, system, messages):
        if "agentem testowym" in system:
            return [ToolUse("finish", {"report": "raport dziecka"})]
        if len(messages) == 1:
            return [ToolUse("spawn_agent", spawn_input("badacz"))]
        assert "raport dziecka" in messages[-1]["content"][0]["content"]
        return [ToolUse("finish", {"report": "matka: zrobione"})]

    forge = Forge(cfg, FakeLLM(script))
    assert forge.submit("research", budget_usd=2) == "matka: zrobione"
    rows = forge.reg.tree()
    assert len(rows) == 2
    child = rows[1]
    assert child["parent_id"] == rows[0]["id"] and child["depth"] == 1


def test_depth_limit_stops_runaway_replication(cfg):
    """Każdy agent próbuje stworzyć dziecko. Strażnik zatrzymuje to na max_depth."""
    def script(model, system, messages):
        last = messages[-1]["content"]
        if isinstance(last, list) and last and last[0].get("is_error"):
            return [ToolUse("finish", {"report": "limit: " + last[0]["content"]})]
        if len(messages) == 1:
            my_budget = float(re.search(r"Budżet: ([0-9.]+) USD", system).group(1))
            return [ToolUse("spawn_agent", spawn_input("klon", budget=my_budget / 2,
                                                       tools=("spawn_agent", "finish")))]
        return [ToolUse("finish", {"report": "ok"})]

    forge = Forge(cfg, FakeLLM(script))
    forge.submit("replikuj się")
    depths = [r["depth"] for r in forge.reg.tree()]
    assert max(depths) == cfg.limits.max_depth
    errors = [e for e in forge.reg.events(limit=500) if e["kind"] == "tool_error"]
    assert any("głębokości" in e["data"] for e in errors)


def test_child_budget_cannot_exceed_parent(cfg):
    def script(model, system, messages):
        if len(messages) == 1:
            return [ToolUse("spawn_agent", spawn_input("drogi", budget=2.5))]
        return [ToolUse("finish", {"report": messages[-1]["content"][0]["content"]})]

    forge = Forge(cfg, FakeLLM(script))
    report = forge.submit("x", budget_usd=1.0)
    assert "puli rodzica" in report
    assert len(forge.reg.tree()) == 1


def test_child_cannot_get_tools_parent_lacks(cfg):
    forge = Forge(cfg, FakeLLM(lambda *a: []))
    g = mother_genome(cfg.mother_model, 1.0)
    g.tools = ["spawn_agent", "finish", "ask_user"]
    calls = iter([
        [ToolUse("spawn_agent", spawn_input("koder", tools=("run_claude_code", "finish")))],
        None,
    ])

    def script(model, system, messages):
        step = next(calls)
        if step is None:
            return [ToolUse("finish", {"report": messages[-1]["content"][0]["content"]})]
        return step

    forge.llm = FakeLLM(script)
    report = forge.run_agent(g, "x", parent_id=None)
    assert "nie ma rodzic" in report


def test_kill_switch_stops_agent(cfg):
    forge = Forge(cfg, FakeLLM(lambda *a: [ToolUse("list_files", {})]))

    def script(model, system, messages):
        if len(messages) >= 3:
            forge.guard.kill("test")
        return [ToolUse("list_files", {})]

    forge.llm = FakeLLM(script)
    report = forge.submit("pętla")
    assert "Kill switch" in report
    assert forge.reg.tree()[0]["status"] == "stopped"
    with pytest.raises(GuardError):
        forge.submit("kolejne")
    forge.guard.unkill()


def test_daily_budget_stops_work(cfg):
    # 1 mln tokenów wyjścia na Opusie = 20 USD > dzienny limit 5 USD
    forge = Forge(cfg, FakeLLM(lambda *a: [ToolUse("list_files", {})], tokens=(0, 1_000_000)))
    report = forge.submit("drogie", budget_usd=10)
    assert "Dzienny budżet" in report


def test_agent_budget_stops_work(cfg):
    forge = Forge(cfg, FakeLLM(lambda *a: [ToolUse("list_files", {})], tokens=(100_000, 10_000)))
    report = forge.submit("x", budget_usd=1.0)  # ok. 0.6 USD na krok
    assert "wyczerpany" in report


def test_ask_user_uses_callback(cfg):
    def script(model, system, messages):
        if len(messages) == 1:
            return [ToolUse("ask_user", {"question": "Który rynek?"})]
        return [ToolUse("finish", {"report": "odp: " + messages[-1]["content"][0]["content"]})]

    forge = Forge(cfg, FakeLLM(script), ask_callback=lambda a, q: "Polska")
    assert forge.submit("research rynku") == "odp: Polska"


def test_path_escape_blocked(cfg):
    def script(model, system, messages):
        if len(messages) == 1:
            return [ToolUse("write_file", {"path": "../../zle.txt", "content": "x"})]
        return [ToolUse("finish", {"report": messages[-1]["content"][0]["content"]})]

    forge = Forge(cfg, FakeLLM(script))
    assert "poza katalogiem" in forge.submit("x")


def test_sibling_children_run_in_parallel(cfg):
    import threading
    barrier = threading.Barrier(2, timeout=5)  # zablokuje się, jeśli dzieci idą po kolei

    def script(model, system, messages):
        if "agentem testowym" in system:
            barrier.wait()
            return [ToolUse("finish", {"report": "dziecko ok"})]
        if len(messages) == 1:
            return [ToolUse("spawn_agent", spawn_input("a")), ToolUse("spawn_agent", spawn_input("b"))]
        results = messages[-1]["content"]
        assert len(results) == 2 and all("dziecko ok" in r["content"] for r in results)
        return [ToolUse("finish", {"report": "oba gotowe"})]

    forge = Forge(cfg, FakeLLM(script))
    assert forge.submit("dwa niezależne zadania", budget_usd=2) == "oba gotowe"
    assert len(forge.reg.tree()) == 3


def test_parallel_spawn_respects_children_limit(cfg):
    n = cfg.limits.max_children_per_agent + 2

    def script(model, system, messages):
        if "agentem testowym" in system:
            return [ToolUse("finish", {"report": "ok"})]
        if len(messages) == 1:
            return [ToolUse("spawn_agent", spawn_input(f"d{i}", budget=0.1)) for i in range(n)]
        errors = [r for r in messages[-1]["content"] if r.get("is_error")]
        return [ToolUse("finish", {"report": f"błędów: {len(errors)}"})]

    forge = Forge(cfg, FakeLLM(script))
    assert forge.submit("dużo dzieci") == "błędów: 2"
    assert len(forge.reg.tree()) == 1 + cfg.limits.max_children_per_agent
