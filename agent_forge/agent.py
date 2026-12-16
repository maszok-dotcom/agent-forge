"""Harness: wspólna pętla agenta, spawner i obsługa pytań do użytkownika."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .config import Config
from .genome import Genome, mother_genome
from .guard import BudgetExceeded, Guard, GuardError, Killed
from .llm import LLM, cost_usd
from .registry import Registry
from .sandbox import Sandbox
from .tools import ToolBox, ToolError, tool_defs

NUDGE = "Jeśli zadanie jest skończone, wywołaj finish z raportem. Jeśli nie, kontynuuj pracę."


class Forge:
    def __init__(self, cfg: Config, llm: LLM, registry: Registry | None = None,
                 ask_callback: Callable[[str, str], str] | None = None,
                 on_event: Callable[[str, str], None] | None = None):
        self.cfg = cfg
        self.llm = llm
        self.reg = registry or Registry(cfg.db_path)
        self.sandbox = Sandbox(cfg.sandbox, cfg.workspaces)
        self.guard = Guard(cfg, self.reg, self.sandbox)
        self.ask_callback = ask_callback
        self.on_event = on_event or (lambda agent_id, text: None)
        self._spawn_lock = threading.Lock()  # sprawdzenie limitów i zapis dziecka atomowo

    # --- wejście od użytkownika -------------------------------------------
    def submit(self, task: str, budget_usd: float | None = None) -> str:
        budget = budget_usd or self.cfg.limits.default_task_budget_usd
        budget = min(budget, self.cfg.limits.max_task_budget_usd)
        return self.run_agent(mother_genome(self.cfg.mother_model, budget), task, parent_id=None)

    def ask_user(self, agent_id: str, question: str) -> str:
        qid = self.reg.ask(agent_id, question)
        self.reg.set_status(agent_id, "waiting")
        self.on_event(agent_id, f"PYTANIE #{qid}: {question}")
        try:
            if self.ask_callback:
                answer = self.ask_callback(agent_id, question)
                self.reg.answer(qid, answer)
                return answer
            while True:  # odpowiedź przyjdzie z panelu / CLI / WhatsApp
                self.guard.check_kill()
                answer = self.reg.get_answer(qid)
                if answer is not None:
                    return answer
                time.sleep(2)
        finally:
            self.reg.set_status(agent_id, "running")

    # --- pętla agenta -------------------------------------------------------
    def run_agent(self, genome: Genome, task: str, parent_id: str | None) -> str:
        genome.validate(self.cfg.allowed_models)
        with self._spawn_lock:
            if parent_id is None:
                self.guard.check_kill()
                depth = 0
            else:
                depth = self.guard.check_spawn(parent_id, genome.budget_usd)
            agent_id = self.reg.create_agent(parent_id=parent_id, depth=depth, name=genome.name,
                                             genome_yaml=genome.to_yaml(), task=task,
                                             budget_usd=genome.budget_usd)
        ws = self.cfg.workspaces / agent_id
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "GENOME.yaml").write_text(genome.to_yaml(), encoding="utf-8")
        self.on_event(agent_id, f"start (głębokość {depth}, budżet {genome.budget_usd:.2f} USD): {task[:120]}")
        try:
            report = self._loop(agent_id, genome, task, ws, depth)
            self.reg.set_status(agent_id, "done", report)
            self.on_event(agent_id, "zakończony")
            return report
        except (Killed, BudgetExceeded) as e:
            self.reg.set_status(agent_id, "stopped", str(e))
            self.on_event(agent_id, f"zatrzymany: {e}")
            return f"Agent zatrzymany przez strażnika: {e}"
        except Exception as e:  # noqa: BLE001 - każdy błąd zamyka agenta w rejestrze
            self.reg.set_status(agent_id, "failed", repr(e))
            self.on_event(agent_id, f"błąd: {e!r}")
            raise

    def _context(self, genome: Genome, depth: int, ws: Path) -> str:
        lim = self.cfg.limits
        return (f"{genome.system_prompt}\n\n---\nTwoja rola: {genome.purpose}\n"
                f"Głębokość w drzewie agentów: {depth} (maks. {lim.max_depth}). "
                f"Budżet: {genome.budget_usd:.2f} USD. Katalog roboczy: {ws.name}.")

    def _loop(self, agent_id: str, genome: Genome, task: str, ws: Path, depth: int) -> str:
        tools = ToolBox(self, agent_id, genome, ws)
        system = self._context(genome, depth, ws)
        defs = tool_defs(genome.tools)
        messages: list = [{"role": "user", "content": task}]
        nudged = False
        for step in range(self.cfg.limits.max_steps_per_agent):
            self.guard.check_budget(agent_id)
            res = self.llm.create(model=genome.model, system=system, messages=messages,
                                  tools=defs, effort=genome.effort)
            usd = cost_usd(self.cfg.pricing, genome.model, res)
            self.reg.add_cost(agent_id, genome.model, usd, res.input_tokens, res.output_tokens)
            messages.append({"role": "assistant", "content": res.content})

            for b in res.content:
                if getattr(b, "type", None) == "text" and b.text.strip():
                    self.reg.log(agent_id, "text", {"text": b.text[:2000]})

            if res.stop_reason == "refusal":
                raise RuntimeError("Model odmówił wykonania zadania.")
            if res.stop_reason == "pause_turn":
                continue
            calls = [b for b in res.content if getattr(b, "type", None) == "tool_use"]
            if not calls:
                if nudged:
                    return _last_text(res.content) or "(agent zakończył bez raportu)"
                nudged = True
                messages.append({"role": "user", "content": NUDGE})
                continue

            for call in calls:
                if call.name == "finish":
                    self.reg.log(agent_id, "finish", {"report": call.input.get("report", "")[:4000]})
                    return call.input.get("report", "")
            parallel = len(calls) > 1 and all(c.name == "spawn_agent" for c in calls)
            if parallel:  # niezależne dzieci pracują równolegle
                with ThreadPoolExecutor(max_workers=self.cfg.limits.max_children_per_agent) as pool:
                    results = list(pool.map(lambda c: self._run_tool(agent_id, tools, c), calls))
            else:
                results = [self._run_tool(agent_id, tools, c) for c in calls]
            messages.append({"role": "user", "content": results})
            self.reg.touch(agent_id)
        raise BudgetExceeded(f"Limit kroków ({self.cfg.limits.max_steps_per_agent}) wyczerpany.")

    def _run_tool(self, agent_id: str, tools: ToolBox, call) -> dict:
        self.reg.log(agent_id, "tool_call", {"tool": call.name, "input": call.input})
        try:
            out = tools.call(call.name, call.input)
            return {"type": "tool_result", "tool_use_id": call.id, "content": out}
        except (Killed, BudgetExceeded):
            raise
        except (ToolError, GuardError, OSError, ValueError, TimeoutError) as e:
            self.reg.log(agent_id, "tool_error", {"tool": call.name, "error": str(e)})
            return {"type": "tool_result", "tool_use_id": call.id,
                    "content": f"Błąd: {e}", "is_error": True}


def _last_text(content) -> str:
    texts = [b.text for b in content if getattr(b, "type", None) == "text"]
    return texts[-1] if texts else ""
