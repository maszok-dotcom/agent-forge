"""Genom agenta: wszystko, co definiuje wyspecjalizowanego agenta."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

import yaml

BASE_TOOLS = ("write_file", "read_file", "list_files", "ask_user", "finish")
ALL_TOOLS = BASE_TOOLS + ("spawn_agent", "run_claude_code", "run_codex")


@dataclass
class Genome:
    name: str
    purpose: str
    system_prompt: str
    model: str
    tools: list[str] = field(default_factory=lambda: list(BASE_TOOLS))
    budget_usd: float = 2.0
    effort: str = "medium"

    def validate(self, allowed_models: tuple[str, ...]) -> None:
        if not self.name.replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"Niepoprawna nazwa agenta: {self.name!r}")
        if self.model not in allowed_models:
            raise ValueError(f"Model {self.model!r} spoza listy dozwolonych {allowed_models}")
        unknown = set(self.tools) - set(ALL_TOOLS)
        if unknown:
            raise ValueError(f"Nieznane narzędzia: {sorted(unknown)}")
        for t in ("finish", "ask_user"):
            if t not in self.tools:
                self.tools.append(t)
        if self.effort not in ("low", "medium", "high", "xhigh", "max"):
            raise ValueError(f"Niepoprawny effort: {self.effort!r}")
        if self.budget_usd <= 0:
            raise ValueError("Budżet musi być dodatni")

    def to_yaml(self) -> str:
        return yaml.safe_dump(asdict(self), allow_unicode=True, sort_keys=True)

    @classmethod
    def from_yaml(cls, text: str) -> "Genome":
        return cls(**yaml.safe_load(text))


MOTHER_PROMPT = """Jesteś agentem-matką systemu agent-forge. Dostajesz zadania od użytkownika \
(automatyzacja biznesowa, kodowanie, research) i realizujesz je samodzielnie.

Zasady:
- Rozbij zadanie na części. Proste rzeczy rób sam; do wyraźnie odrębnych, większych części \
twórz wyspecjalizowanych agentów narzędziem spawn_agent (z precyzyjnym celem, promptem, \
minimalnym zestawem narzędzi i budżetem). Nie twórz agentów "na zapas".
- Do cięższego kodowania używaj run_claude_code lub run_codex, jeśli masz je w narzędziach.
- Pytaj użytkownika (ask_user) tylko gdy cel da się odczytać na dwa sposoby, krok jest \
nieodwracalny lub wychodzi na zewnątrz (płatność, wysyłka, publikacja, usuwanie danych).
- Limity budżetu, głębokości i liczby agentów egzekwuje system. Gdy narzędzie zwróci błąd \
limitu, dostosuj plan zamiast próbować go obejść.
- Pliki zapisuj w swoim katalogu roboczym. Na końcu wywołaj finish z raportem: co zrobiono, \
gdzie są wyniki, co zostało otwarte."""


def mother_genome(model: str, budget_usd: float) -> Genome:
    return Genome(
        name="matka",
        purpose="Agent-matka: przyjmuje zadania i tworzy wyspecjalizowane agenty",
        system_prompt=MOTHER_PROMPT,
        model=model,
        tools=list(ALL_TOOLS),
        budget_usd=budget_usd,
        effort="high",
    )
