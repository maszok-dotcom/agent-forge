"""Sandbox: gdzie i jak uruchamiane są polecenia agentów (np. claude -p, codex exec).

- local:  proces na tej samej maszynie, w katalogu roboczym agenta (do testów),
- docker: osobny, jednorazowy kontener na każde wywołanie, z limitem pamięci/CPU,
          bez uprawnień roota i z zamontowanym tylko katalogiem roboczym agenta.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path

LABEL = "agent-forge"


class SandboxError(Exception):
    pass


@dataclass(frozen=True)
class SandboxConfig:
    mode: str = "local"                     # local | docker
    image: str = "agent-forge-worker:latest"
    memory: str = "1g"
    cpus: str = "1"
    pids_limit: int = 256
    network: str = "bridge"                 # "none" odcina internet
    mounts: tuple[str, ...] = field(default_factory=tuple)  # "host:kontener[:ro]"
    env: tuple[str, ...] = field(default_factory=tuple)     # nazwy zmiennych przekazywanych do kontenera
    host_workspaces: str | None = None      # gdy forge sam działa w Dockerze: ścieżka workspaces na hoście

    @classmethod
    def from_dict(cls, raw: dict | None) -> "SandboxConfig":
        raw = dict(raw or {})
        raw["mounts"] = tuple(raw.get("mounts") or ())
        raw["env"] = tuple(raw.get("env") or ())
        if raw.get("mode", "local") not in ("local", "docker"):
            raise ValueError(f"Nieznany tryb sandboxa: {raw.get('mode')}")
        return cls(**raw)


class Sandbox:
    def __init__(self, cfg: SandboxConfig, workspaces_root: Path):
        self.cfg = cfg
        self.root = workspaces_root

    # --- budowa polecenia -------------------------------------------------
    def _host_path(self, workspace: Path) -> str:
        if self.cfg.host_workspaces:
            return str(Path(self.cfg.host_workspaces) / workspace.relative_to(self.root))
        return str(workspace.resolve())

    def build(self, agent_id: str, workspace: Path, argv: list[str]) -> tuple[list[str], Path | None]:
        """Zwraca (polecenie, cwd)."""
        if self.cfg.mode == "local":
            return list(argv), workspace
        name = f"forge-{agent_id}-{uuid.uuid4().hex[:6]}"
        cmd = [
            "docker", "run", "--rm", "-i",
            "--name", name,
            "--label", f"{LABEL}=1",
            "--label", f"{LABEL}.agent={agent_id}",
            "--memory", self.cfg.memory,
            "--cpus", str(self.cfg.cpus),
            "--pids-limit", str(self.cfg.pids_limit),
            "--network", self.cfg.network,
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "-v", f"{self._host_path(workspace)}:/work",
            "-w", "/work",
        ]
        for m in self.cfg.mounts:
            cmd += ["-v", os.path.expanduser(m)]
        for var in self.cfg.env:
            cmd += ["-e", var]          # wartość brana ze środowiska forge, nie trafia do logów
        cmd += [self.cfg.image, *argv]
        return cmd, None

    # --- uruchomienie -------------------------------------------------------
    def run(self, agent_id: str, workspace: Path, argv: list[str], timeout: int) -> subprocess.CompletedProcess:
        if self.cfg.mode == "docker":
            if shutil.which("docker") is None:
                raise SandboxError("Tryb docker, ale polecenie docker nie jest dostępne.")
        elif shutil.which(argv[0]) is None:
            raise SandboxError(f"Program {argv[0]} nie jest zainstalowany na tej maszynie.")
        cmd, cwd = self.build(agent_id, workspace, argv)
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                              stdin=subprocess.DEVNULL)

    # --- kill switch ----------------------------------------------------------
    def kill_all(self) -> int:
        """Zabija wszystkie kontenery agentów. Zwraca ich liczbę."""
        if self.cfg.mode != "docker" or shutil.which("docker") is None:
            return 0
        ids = subprocess.run(["docker", "ps", "-q", "--filter", f"label={LABEL}=1"],
                             capture_output=True, text=True).stdout.split()
        if ids:
            subprocess.run(["docker", "kill", *ids], capture_output=True, text=True)
        return len(ids)
