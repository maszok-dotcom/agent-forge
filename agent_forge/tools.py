"""Narzędzia agentów. Każde wywołanie przechodzi przez harness (limity, workspace, log)."""
from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .genome import ALL_TOOLS, Genome
from .guard import GuardError
from .sandbox import SandboxError

if TYPE_CHECKING:
    from .agent import Forge

TOOL_SPECS: dict[str, dict] = {
    "write_file": {
        "description": "Zapisuje plik tekstowy w katalogu roboczym agenta (nadpisuje istniejący).",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"],
            "additionalProperties": False,
        },
    },
    "read_file": {
        "description": "Czyta plik tekstowy z katalogu roboczego agenta.",
        "input_schema": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
            "required": ["path"],
            "additionalProperties": False,
        },
    },
    "list_files": {
        "description": "Listuje pliki w katalogu roboczym agenta.",
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    "ask_user": {
        "description": "Zadaje pytanie użytkownikowi i czeka na odpowiedź. Używaj tylko przy "
                       "niejasnym celu lub kroku nieodwracalnym/zewnętrznym.",
        "input_schema": {
            "type": "object",
            "properties": {"question": {"type": "string"}},
            "required": ["question"],
            "additionalProperties": False,
        },
    },
    "finish": {
        "description": "Kończy pracę agenta i zwraca raport rodzicowi lub użytkownikowi.",
        "input_schema": {
            "type": "object",
            "properties": {"report": {"type": "string"}},
            "required": ["report"],
            "additionalProperties": False,
        },
    },
    "spawn_agent": {
        "description": "Tworzy wyspecjalizowanego agenta-dziecko z genomu i czeka na jego raport. "
                       "Budżet dziecka pochodzi z Twojego budżetu.",
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "krótka nazwa, np. researcher-rynku"},
                "purpose": {"type": "string"},
                "system_prompt": {"type": "string"},
                "task": {"type": "string", "description": "konkretne zadanie z kryterium ukończenia"},
                "model": {"type": "string", "enum": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]},
                "tools": {"type": "array", "items": {"type": "string", "enum": list(ALL_TOOLS)}},
                "budget_usd": {"type": "number"},
                "effort": {"type": "string", "enum": ["low", "medium", "high"]},
            },
            "required": ["name", "purpose", "system_prompt", "task", "model", "tools", "budget_usd", "effort"],
            "additionalProperties": False,
        },
    },
    "run_claude_code": {
        "description": "Zleca zadanie programistyczne Claude Code (claude -p) w katalogu roboczym "
                       "agenta. Zwraca wynik tekstowy.",
        "input_schema": {
            "type": "object",
            "properties": {"prompt": {"type": "string"}},
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
    "run_codex": {
        "description": "Zleca zadanie programistyczne Codex (codex exec) w katalogu roboczym agenta.",
        "input_schema": {
            "type": "object",
            "properties": {"prompt": {"type": "string"}},
            "required": ["prompt"],
            "additionalProperties": False,
        },
    },
}


class ToolError(Exception):
    pass


class Finished(Exception):
    def __init__(self, report: str):
        self.report = report


def tool_defs(names: list[str]) -> list[dict]:
    return [{"name": n, "strict": True, **TOOL_SPECS[n]} for n in names]


def _safe_path(workspace: Path, rel: str) -> Path:
    p = (workspace / rel).resolve()
    if workspace.resolve() not in p.parents and p != workspace.resolve():
        raise ToolError(f"Ścieżka poza katalogiem roboczym: {rel}")
    return p


class ToolBox:
    def __init__(self, forge: "Forge", agent_id: str, genome: Genome, workspace: Path):
        self.forge = forge
        self.agent_id = agent_id
        self.genome = genome
        self.ws = workspace

    def call(self, name: str, args: dict[str, Any]) -> str:
        if name not in self.genome.tools:
            raise ToolError(f"Agent nie ma narzędzia {name}.")
        return getattr(self, f"t_{name}")(**args)

    # --- pliki --------------------------------------------------------------
    def t_write_file(self, path: str, content: str) -> str:
        p = _safe_path(self.ws, path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"Zapisano {path} ({len(content)} znaków)."

    def t_read_file(self, path: str) -> str:
        p = _safe_path(self.ws, path)
        if not p.is_file():
            raise ToolError(f"Brak pliku {path}")
        return p.read_text(encoding="utf-8")[:100_000]

    def t_list_files(self) -> str:
        files = [str(p.relative_to(self.ws)) for p in sorted(self.ws.rglob("*")) if p.is_file()]
        return "\n".join(files) or "(pusto)"

    # --- komunikacja ----------------------------------------------------------
    def t_ask_user(self, question: str) -> str:
        return self.forge.ask_user(self.agent_id, question)

    def t_finish(self, report: str) -> str:
        raise Finished(report)

    # --- replikacja -----------------------------------------------------------
    def t_spawn_agent(self, *, name, purpose, system_prompt, task, model, tools, budget_usd, effort) -> str:
        child = Genome(name=name, purpose=purpose, system_prompt=system_prompt, model=model,
                       tools=list(tools), budget_usd=float(budget_usd), effort=effort)
        try:
            child.validate(self.forge.cfg.allowed_models)
        except ValueError as e:
            raise ToolError(str(e))
        new_sensitive = [t for t in child.tools
                         if t in self.forge.cfg.sensitive_tools and t not in self.genome.tools]
        if new_sensitive:
            raise ToolError(f"Dziecko nie może dostać narzędzi, których nie ma rodzic: {new_sensitive}")
        report = self.forge.run_agent(child, task, parent_id=self.agent_id)
        return f"Raport agenta {name}:\n{report}"

    # --- podwykonawcy (subskrypcje) -----------------------------------------
    def _external(self, key: str, prompt: str) -> str:
        cmd_tpl = self.forge.cfg.external.get(key)
        if not cmd_tpl:
            raise ToolError(f"Brak konfiguracji dla {key}.")
        cmd = [part.replace("{prompt}", prompt) for part in cmd_tpl]
        self.forge.guard.check_kill()
        timeout = int(self.forge.cfg.external.get("timeout_seconds", 1800))
        started = time.time()
        try:
            proc = self.forge.sandbox.run(self.agent_id, self.ws, cmd, timeout)
        except SandboxError as e:
            raise ToolError(str(e))
        except subprocess.TimeoutExpired:
            raise ToolError(f"{cmd[0]} przekroczył limit czasu {timeout} s.")
        self.forge.guard.check_kill()
        self.forge.reg.log(self.agent_id, key, {"seconds": round(time.time() - started),
                                                "returncode": proc.returncode})
        out = (proc.stdout or "")[-20_000:]
        if proc.returncode != 0:
            raise ToolError(f"{cmd[0]} zakończył się kodem {proc.returncode}:\n{(proc.stderr or '')[-4000:]}\n{out}")
        return out or "(brak wyjścia)"

    def t_run_claude_code(self, prompt: str) -> str:
        return self._external("claude_code", prompt)

    def t_run_codex(self, prompt: str) -> str:
        return self._external("codex", prompt)
