from pathlib import Path

from agent_forge import sandbox as sb
from agent_forge.sandbox import Sandbox, SandboxConfig


def test_local_runs_in_workspace(tmp_path):
    s = Sandbox(SandboxConfig(), tmp_path)
    cmd, cwd = s.build("a1", tmp_path / "a1", ["claude", "-p", "x"])
    assert cmd == ["claude", "-p", "x"] and cwd == tmp_path / "a1"


def test_docker_command_is_isolated(tmp_path):
    cfg = SandboxConfig(mode="docker", memory="512m", cpus="0.5", network="none",
                        mounts=("/h/.claude:/home/worker/.claude",), env=("ANTHROPIC_API_KEY",))
    ws = tmp_path / "matka-abc"
    cmd, cwd = Sandbox(cfg, tmp_path).build("matka-abc", ws, ["codex", "exec", "zrób test"])
    joined = " ".join(cmd)
    assert cwd is None
    assert cmd[:3] == ["docker", "run", "--rm"]
    for part in ("--memory 512m", "--cpus 0.5", "--network none", "--cap-drop ALL",
                 "no-new-privileges", "--label agent-forge=1", "--label agent-forge.agent=matka-abc",
                 f"{ws.resolve()}:/work", "-w /work", "-e ANTHROPIC_API_KEY"):
        assert part in joined, part
    assert cmd[-4:] == ["agent-forge-worker:latest", "codex", "exec", "zrób test"]


def test_host_workspaces_mapping(tmp_path):
    cfg = SandboxConfig(mode="docker", host_workspaces="/srv/forge/data/workspaces")
    cmd, _ = Sandbox(cfg, tmp_path).build("x-1", tmp_path / "x-1", ["true"])
    assert "/srv/forge/data/workspaces/x-1:/work" in cmd


def test_kill_all_kills_labelled_containers(tmp_path, monkeypatch):
    calls = []

    class R:
        def __init__(self, out=""):
            self.stdout = out

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return R("c1\nc2\n") if cmd[1] == "ps" else R()

    monkeypatch.setattr(sb.shutil, "which", lambda name: "/usr/bin/docker")
    monkeypatch.setattr(sb.subprocess, "run", fake_run)
    n = Sandbox(SandboxConfig(mode="docker"), tmp_path).kill_all()
    assert n == 2
    assert calls[0][-1] == "label=agent-forge=1"
    assert calls[1] == ["docker", "kill", "c1", "c2"]


def test_config_loads_sandbox(cfg):
    assert cfg.sandbox.mode == "local"
