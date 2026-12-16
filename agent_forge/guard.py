"""Strażnik: twarde limity replikacji i budżetu oraz kill switch.

Wszystkie kontrole są w kodzie harnessu, poza zasięgiem promptu agenta.
"""
from __future__ import annotations

from .config import Config
from .registry import Registry
from .sandbox import Sandbox


class GuardError(Exception):
    """Naruszenie limitu. Komunikat trafia do agenta jako błąd narzędzia."""


class Killed(GuardError):
    pass


class BudgetExceeded(GuardError):
    pass


class Guard:
    def __init__(self, cfg: Config, registry: Registry, sandbox: Sandbox | None = None):
        self.cfg = cfg
        self.reg = registry
        self.sandbox = sandbox or Sandbox(cfg.sandbox, cfg.workspaces)

    # --- kill switch -------------------------------------------------------
    def killed(self) -> bool:
        return self.cfg.kill_file.exists()

    def check_kill(self) -> None:
        if self.killed():
            raise Killed("Kill switch aktywny: wszystkie agenty mają się zatrzymać.")

    def kill(self, reason: str = "manual") -> None:
        self.cfg.kill_file.write_text(reason, encoding="utf-8")
        killed = self.sandbox.kill_all()
        self.reg.log(None, "kill", {"reason": reason, "containers_killed": killed})

    def unkill(self) -> None:
        self.cfg.kill_file.unlink(missing_ok=True)
        self.reg.log(None, "unkill", {})

    # --- budżet -----------------------------------------------------------
    def available(self, agent_id: str) -> float:
        """Ile agent może jeszcze wydać sam (bez budżetów oddanych dzieciom)."""
        a = self.reg.get(agent_id)
        return a["budget_usd"] - a["spent_usd"] - self.reg.children_budget(agent_id)

    def check_budget(self, agent_id: str) -> None:
        self.check_kill()
        if self.reg.spent_today() >= self.cfg.limits.daily_budget_usd:
            raise BudgetExceeded(
                f"Dzienny budżet systemu ({self.cfg.limits.daily_budget_usd} USD) wyczerpany."
            )
        if self.available(agent_id) <= 0:
            raise BudgetExceeded(f"Budżet agenta {agent_id} wyczerpany.")

    # --- replikacja -------------------------------------------------------
    def check_spawn(self, parent_id: str, child_budget: float) -> int:
        """Sprawdza, czy rodzic może stworzyć dziecko. Zwraca głębokość dziecka."""
        self.check_kill()
        lim = self.cfg.limits
        parent = self.reg.get(parent_id)
        depth = parent["depth"] + 1
        if depth > lim.max_depth:
            raise GuardError(f"Limit głębokości ({lim.max_depth}) osiągnięty: nie można tworzyć dalszych agentów.")
        if self.reg.count_active() >= lim.max_active_agents:
            raise GuardError(f"Limit aktywnych agentów ({lim.max_active_agents}) osiągnięty.")
        if self.reg.count_children(parent_id) >= lim.max_children_per_agent:
            raise GuardError(f"Limit dzieci na agenta ({lim.max_children_per_agent}) osiągnięty.")
        if child_budget <= 0:
            raise GuardError("Budżet dziecka musi być dodatni.")
        if child_budget > lim.max_task_budget_usd:
            raise GuardError(f"Budżet dziecka przekracza maksimum {lim.max_task_budget_usd} USD.")
        if child_budget > self.available(parent_id):
            raise GuardError(
                f"Budżet dziecka ({child_budget:.2f} USD) większy niż wolne środki rodzica "
                f"({self.available(parent_id):.2f} USD). Dziecko dostaje budżet tylko z puli rodzica."
            )
        return depth
