from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

from agent_forge.config import load_config
from agent_forge.llm import LLMResult

ROOT = Path(__file__).resolve().parents[1]


@dataclass
class Text:
    text: str
    type: str = "text"


@dataclass
class ToolUse:
    name: str
    input: dict
    id: str = field(default_factory=lambda: f"tu_{ToolUse._n()}")
    type: str = "tool_use"
    _c = [0]

    @staticmethod
    def _n():
        ToolUse._c[0] += 1
        return ToolUse._c[0]


class FakeLLM:
    """Odtwarza scenariusz: funkcja (model, messages) -> lista bloków."""

    def __init__(self, script, tokens=(1000, 200)):
        self.script = script
        self.calls = []
        self.tokens = tokens

    def create(self, *, model, system, messages, tools, effort):
        self.calls.append({"model": model, "system": system, "tools": [t["name"] for t in tools]})
        blocks = self.script(model, system, messages)
        stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
        return LLMResult(content=blocks, stop_reason=stop,
                         input_tokens=self.tokens[0], output_tokens=self.tokens[1])


@pytest.fixture
def cfg(tmp_path):
    text = (ROOT / "config.yaml").read_text().replace("data_dir: ./data", f"data_dir: {tmp_path / 'data'}")
    p = tmp_path / "config.yaml"
    p.write_text(text)
    return load_config(p)
