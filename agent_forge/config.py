from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .sandbox import SandboxConfig


@dataclass(frozen=True)
class Limits:
    max_depth: int = 3
    max_active_agents: int = 10
    max_children_per_agent: int = 4
    default_task_budget_usd: float = 2.0
    max_task_budget_usd: float = 10.0
    daily_budget_usd: float = 5.0
    max_steps_per_agent: int = 40
    idle_timeout_minutes: int = 120


@dataclass(frozen=True)
class Config:
    limits: Limits
    mother_model: str
    allowed_models: tuple[str, ...]
    default_child_model: str
    pricing: dict[str, tuple[float, float]]
    sensitive_tools: tuple[str, ...]
    external: dict = field(default_factory=dict)
    sandbox: SandboxConfig = field(default_factory=SandboxConfig)
    data_dir: Path = Path("./data")

    @property
    def kill_file(self) -> Path:
        return self.data_dir / "KILL"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "forge.db"

    @property
    def workspaces(self) -> Path:
        return self.data_dir / "workspaces"


def load_config(path: str | Path = "config.yaml") -> Config:
    path = Path(path)
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    models = raw["models"]
    data_dir = Path(raw.get("data_dir", "./data"))
    if not data_dir.is_absolute():
        data_dir = (path.parent / data_dir).resolve()
    cfg = Config(
        limits=Limits(**raw.get("limits", {})),
        mother_model=models["mother"],
        allowed_models=tuple(models["allowed"]),
        default_child_model=models["default_child"],
        pricing={k: (float(v[0]), float(v[1])) for k, v in raw["pricing"].items()},
        sensitive_tools=tuple(raw.get("sensitive_tools", [])),
        external=raw.get("external", {}),
        sandbox=SandboxConfig.from_dict(raw.get("sandbox")),
        data_dir=data_dir,
    )
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    cfg.workspaces.mkdir(parents=True, exist_ok=True)
    return cfg
